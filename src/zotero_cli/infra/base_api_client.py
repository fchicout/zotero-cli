import logging
import time
from abc import ABC
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

import requests

from zotero_cli.core.exceptions import QuotaExhausted, RateLimited, Unavailable
from zotero_cli.core.models import ProviderUsage, ResearchPaper
from zotero_cli.core.utils.host_throttle import (
    HOST_THROTTLE,
    MAX_COOLDOWN_WAIT,
    Permit,
    host_of,
)
from zotero_cli.core.utils.rate_policies import RatePolicy, policy_for
from zotero_cli.core.utils.retry_after import parse_retry_after
from zotero_cli.core.utils.user_agent import user_agent

# Configure logging
logger = logging.getLogger(__name__)

__all__ = ["BaseAPIClient", "REQUEST_ERRORS", "is_not_found", "user_agent"]

# What a request or the reading of its answer can fail with (JSON errors are ValueErrors).
REQUEST_ERRORS = (requests.exceptions.RequestException, ValueError)

# Rate-limit policy (Issue #420): a 429 is retried at most this many times,
# waiting what the provider's Retry-After asks, and never more than this long
# in one go. A provider that wants a longer wait (a daily quota that resets
# at midnight UTC) can't be waited out inside a command, so the request
# fails at once with a warning that says so instead of hanging.
MAX_RATE_LIMIT_RETRIES = 2
MAX_RATE_LIMIT_WAIT = MAX_COOLDOWN_WAIT
_DEFAULT_RATE_LIMIT_WAIT = 5.0

# Seconds a place in a host's queue of requests in flight outlives its request.
_LEASE_MARGIN = 5.0

# Connection errors and timeouts are tried this many times, waiting 2 s and then 4 s between.
MAX_CONNECTION_ATTEMPTS = 3
_CONNECTION_RETRY_WAITS = (2.0, 4.0)


class _ServerBusy(requests.exceptions.HTTPError):
    """A 502, 503 or 504: the server, or a gateway in front of it, is briefly unavailable. It is
    tried again like a connection error, and is an `HTTPError` (with its response) if it stays."""


# Statuses that usually clear within seconds (Europe PMC answered 503 once and then well).
_BUSY_STATUSES = (502, 503, 504)
_CONNECTION_ERRORS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
    _ServerBusy,
)


class _Budget:
    """The time and the requests one call has used, and the deadline it must keep (#757)."""

    def __init__(self, deadline: Optional[float]):
        self.deadline = deadline
        self.started = time.monotonic()
        self.attempts = 0

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def remaining(self) -> Optional[float]:
        return None if self.deadline is None else self.deadline - self.elapsed()

    def allows(self, wait: float) -> bool:
        """Whether waiting `wait` seconds and trying again still fits the deadline."""
        left = self.remaining()
        return left is None or wait < left

    def timeout(self, policy: RatePolicy) -> float:
        """The request timeout: the host's, and never more than the deadline has left."""
        left = self.remaining()
        return policy.timeout if left is None else max(min(policy.timeout, left), 0.1)

    def exceeded(self, provider: str) -> Unavailable:
        return Unavailable(
            f"{provider} did not answer within {self.deadline:g} s{self.effort()}; try again later."
        )

    def check(self, provider: str) -> None:
        left = self.remaining()
        if left is not None and left <= 0:
            raise self.exceeded(provider)

    def effort(self) -> str:
        n = self.attempts
        return f" (after {n} attempt{'s' if n != 1 else ''}, {self.elapsed():.0f} s)"


def _effort(error: Exception) -> str:
    """ " (after 3 attempts, 72 s)" for a failure that took more than one request, else "" """
    attempts = getattr(error, "attempts", 0)
    if attempts < 2:
        return ""
    return f" (after {attempts} attempts, {getattr(error, 'elapsed', 0.0):.0f} s)"


def _note_effort(error: Exception, budget: "_Budget") -> None:
    """Records on a final failure how many requests it took and for how long, so that the
    message a caller builds can say so ("after 3 attempts, 72 s")."""
    error.attempts = budget.attempts  # type: ignore[attr-defined]
    error.elapsed = budget.elapsed()  # type: ignore[attr-defined]


def retry_after_seconds(response: requests.Response) -> Optional[float]:
    """Seconds a `Retry-After` header asks for (delta-seconds or HTTP-date),
    or None when it's absent or unreadable."""
    return parse_retry_after(response.headers.get("Retry-After") if response.headers else None)


def is_not_found(error: requests.exceptions.HTTPError) -> bool:
    """Whether `error` is an HTTP 404. An `HTTPError` raised without a response (by hand, or
    by a wrapper) is not one, so the caller treats it like any other failed request."""
    return error.response is not None and error.response.status_code == 404


class BaseAPIClient(ABC):
    """
    Abstract base class for Metadata Providers.
    Encapsulates HTTP transport, retries, and error handling.
    """

    def __init__(
        self,
        base_url: str,
        headers: Optional[Dict[str, str]] = None,
        min_request_interval: Optional[float] = None,
        contact_email: Optional[str] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update(headers or {})
        if "User-Agent" not in self.session.headers:
            self.session.headers["User-Agent"] = user_agent(contact_email)

        # Proactive pacing (Issue #268): reactive retry/backoff (below)
        # only kicks in *after* a request is already rejected - it does
        # nothing to stop a burst of calls from tripping a provider's rate
        # limit in the first place. Most metadata-provider clients had no
        # pacing at all; ~3 req/s is a conservative default "polite pool"
        # rate shared by several of these APIs' own documented limits.
        # Subclasses that already self-throttle more precisely (e.g. with
        # an API-key-aware rate, like pubmed_api.py/semantic_scholar_api.py)
        # pass min_request_interval=0 to opt out of this redundant layer. Otherwise the
        # interval and the timeout come from the host's entry in the rate-policy table
        # (Issue #754); a client that has an `api_key` set before this runs gets the interval
        # that applies with a key.
        self.policy = policy_for(self.base_url)
        self.min_request_interval = (
            self.policy.interval_for(bool(getattr(self, "api_key", None)))
            if min_request_interval is None
            else min_request_interval
        )

    # What a message calls this provider; the class name without "APIClient" when unset.
    provider_name: str = ""
    # What to do when the provider refuses the configured key (HTTP 401/403).
    refused_key_advice: str = "Check the API key for this provider, or remove it."

    # Seconds one call may take in all, waits and retries included; None is no limit. A client
    # sets `deadline`; `default_deadline` covers every client that sets none (Issue #757).
    default_deadline: Optional[float] = None
    deadline: Optional[float] = None

    def _provider_label(self) -> str:
        return self.provider_name or type(self).__name__.removesuffix("APIClient")

    def _failure(self, error: Exception, doing: str) -> Unavailable:
        """A failed request or unreadable answer as the CLI's own error (exit 5), so that a
        caller can tell "the service failed" from "no results" (Issue #750). `doing` finishes
        the sentence "<provider> could not be asked for ..." with what was attempted."""
        name = self._provider_label()
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        if status == 429:
            return self._rate_limit_error(name, response, doing)
        if status in (401, 403):
            advice = (
                self.refused_key_advice
                if getattr(self, "api_key", None)
                else "Try again later, or configure an API key for this provider."
            )
            return Unavailable(
                f"{name} refused the request (HTTP {status}) while {doing}. {advice}"
            )
        effort = _effort(error)
        if status is not None:
            return Unavailable(
                f"{name} answered HTTP {status} while {doing}{effort}; try again later."
            )
        if isinstance(error, requests.exceptions.Timeout):
            return Unavailable(
                f"{name} did not answer in time while {doing}{effort}; try again later."
            )
        if isinstance(error, requests.exceptions.ConnectionError):
            return Unavailable(f"{name} could not be reached while {doing}{effort}.")
        return Unavailable(f"{name} sent an answer that could not be read while {doing}.")

    def _rate_limit_error(
        self, name: str, response: Optional[requests.Response], doing: str
    ) -> RateLimited:
        """A refusal for the rate limit: RateLimited with the wait the provider asked for, or
        QuotaExhausted with when the allowance comes back (Issue #755)."""
        retry_after = retry_after_seconds(response) if response is not None else None
        if not self._quota_spent(response, retry_after):
            return RateLimited(
                f"{name} is rate limiting requests (HTTP 429) while {doing}. Try again later.",
                retry_after=retry_after,
            )
        resets_at = self._quota_resets_at(retry_after)
        if self.policy.allowance is not None:
            # The provider says it is spent: every caller sharing the count stops (Issue #829).
            HOST_THROTTLE.exhaust(host_of(self.base_url), self.policy.allowance)
        when = f" It comes back at {resets_at:%Y-%m-%d %H:%M} UTC." if resets_at else ""
        return QuotaExhausted(
            f"{name} has used up its allowance (HTTP 429) while {doing}.{when}",
            resets_at=resets_at,
            retry_after=retry_after,
        )

    def _quota_spent(
        self, response: Optional[requests.Response], retry_after: Optional[float]
    ) -> bool:
        """Whether a 429 means an allowance is spent, not a burst: a wait longer than a command
        would wait out. Providers that say so in the answer override this."""
        return retry_after is not None and retry_after > MAX_RATE_LIMIT_WAIT

    def _quota_resets_at(self, retry_after: Optional[float]) -> Optional[datetime]:
        """When a spent allowance comes back: the wait asked for, from now, if one was given."""
        if retry_after is None:
            return None
        return datetime.now(timezone.utc) + timedelta(seconds=retry_after)

    # What the provider's last answer said about its allowance (None until one did).
    last_usage: Optional[ProviderUsage] = None

    def _note_usage(self, response: requests.Response) -> None:
        """Reads the allowance headers of an answer into `last_usage`; none by default."""

    def _apply_rate_limit(self, max_wait: Optional[float] = None) -> Optional[Permit]:
        """Waits for this host's turn: after the last request by the host's interval, after a
        cooldown it asked for (whoever met it), and while the host's limit of requests in flight
        is reached (Issues #715, #828). The permit is released when the request is over.
        Raises `RateLimited` for a turn further away than `max_wait` or a cooldown too long to
        wait out."""
        return HOST_THROTTLE.acquire(
            host_of(self.base_url),
            self.min_request_interval,
            max_concurrent=self.policy.max_concurrent,
            lease_ttl=self.policy.timeout + _LEASE_MARGIN,
            max_wait=max_wait,
            allowance=self.policy.allowance,
        )

    def _cool_host(self, seconds: float) -> None:
        """Every caller that shares the throttle leaves this host alone for `seconds`."""
        HOST_THROTTLE.cool(host_of(self.base_url), seconds)

    def _lookup(
        self, identifier: str, fetch: Callable[[], Optional[ResearchPaper]]
    ) -> Optional[ResearchPaper]:
        """Run `fetch` (the request plus the parsing) and turn its failures into "no result":
        a 404 quietly, any other HTTP error or a response that cannot be read with a logged
        exception."""
        name = type(self).__name__
        try:
            return fetch()
        except requests.exceptions.HTTPError as e:
            if is_not_found(e):
                return None
            logger.exception(f"{name}: Error fetching metadata for {identifier}")
            return None
        except Exception:
            logger.exception(f"{name}: Error parsing response for {identifier}")
            return None

    def _get(
        self,
        endpoint: str = "",
        params: Optional[Dict[str, Any]] = None,
        deadline: Optional[float] = None,
    ) -> requests.Response:
        """
        Execute a GET request with built-in retry logic.

        Args:
            endpoint: The API endpoint (e.g., "works/10.1234/5678").
            params: Query parameters.

        Returns:
            requests.Response object.

        Raises:
            requests.exceptions.HTTPError: If the status code is 4xx/5xx (except 404 which might be handled by caller).
        """
        url = f"{self.base_url}/{endpoint.lstrip('/')}" if endpoint else self.base_url
        return self._get_url(url, params, deadline=deadline)

    def _effective_deadline(self, call_deadline: Optional[float]) -> Optional[float]:
        """The call's deadline, else the client's, else the class default (Issue #757)."""
        for candidate in (call_deadline, self.deadline, self.default_deadline):
            if candidate is not None:
                return candidate
        return None

    def _get_url(
        self, url: str, params: Optional[Dict[str, Any]] = None, deadline: Optional[float] = None
    ) -> requests.Response:
        """`_get` for a full URL: a provider's second service on another path or host gets the
        same pacing, connection retries and 429 handling (Issue #713).

        Connection errors and timeouts are tried up to MAX_CONNECTION_ATTEMPTS times. With a
        `deadline` (seconds; the call's, else the client's, else `default_deadline`) the whole
        call, waits included, gives up with `Unavailable` rather than pass it, and no single
        request may take longer than what is left of it (Issue #757)."""
        budget = _Budget(self._effective_deadline(deadline))
        for attempt in range(1, MAX_CONNECTION_ATTEMPTS + 1):
            try:
                return self._request_with_rate_limit_retries(url, params, budget)
            except _CONNECTION_ERRORS as error:
                wait = _CONNECTION_RETRY_WAITS[min(attempt, len(_CONNECTION_RETRY_WAITS)) - 1]
                if attempt == MAX_CONNECTION_ATTEMPTS:
                    _note_effort(error, budget)
                    raise
                if not budget.allows(wait):
                    raise budget.exceeded(self._provider_label()) from error
                logger.warning(
                    "%s: %s; retrying in %.0fs (attempt %d/%d).",
                    type(self).__name__,
                    type(error).__name__,
                    wait,
                    attempt,
                    MAX_CONNECTION_ATTEMPTS,
                )
                time.sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover

    def _request_with_rate_limit_retries(
        self, url: str, params: Optional[Dict[str, Any]], budget: "_Budget"
    ) -> requests.Response:
        provider = type(self).__name__
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            budget.check(self._provider_label())
            permit = self._apply_rate_limit(max_wait=budget.remaining())
            try:
                budget.check(self._provider_label())
                budget.attempts += 1
                response = self.session.get(url, params=params, timeout=budget.timeout(self.policy))
            finally:
                if isinstance(permit, Permit):
                    permit.release()
            self._note_usage(response)
            if response.status_code in _BUSY_STATUSES:
                busy_for = retry_after_seconds(response)
                if busy_for:
                    self._cool_host(busy_for)
                raise _ServerBusy(f"{response.status_code} Server Error", response=response)
            if response.status_code != 429:
                break
            requested = retry_after_seconds(response)
            wait = _DEFAULT_RATE_LIMIT_WAIT * (attempt + 1) if requested is None else requested
            giving_up = (
                wait > MAX_RATE_LIMIT_WAIT
                or attempt == MAX_RATE_LIMIT_RETRIES
                or not budget.allows(wait)
            )
            # The refusal is recorded for every caller sharing the throttle (Issue #828): a
            # retry waits what was asked; giving up leaves the host alone for at least its
            # cool-down, so that no other caller asks again at once.
            self._cool_host(max(wait, self.policy.cooldown) if giving_up else wait)
            if giving_up:
                logger.warning(
                    "%s: rate limited (HTTP 429), not retrying%s. Its limit or daily quota is "
                    "used up; try again later or configure an API key for this provider.",
                    provider,
                    f" (Retry-After {requested:.0f}s)" if requested is not None else "",
                )
                break
            logger.warning(
                "%s: rate limited (HTTP 429); waiting %.0fs (retry %d/%d).",
                provider,
                wait,
                attempt + 1,
                MAX_RATE_LIMIT_RETRIES,
            )
            # No sleep here: the cooldown recorded above is waited out by the next
            # `_apply_rate_limit`, once, for this caller and every other one sharing it.
        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as error:
            _note_effort(error, budget)
            raise
        return response
