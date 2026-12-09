import logging
import time
from abc import ABC
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

import requests
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from zotero_cli.core.exceptions import QuotaExhausted, RateLimited, Unavailable
from zotero_cli.core.models import ProviderUsage, ResearchPaper
from zotero_cli.core.utils.host_throttle import HOST_THROTTLE, host_of
from zotero_cli.core.utils.rate_policies import policy_for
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
MAX_RATE_LIMIT_WAIT = 30.0
_DEFAULT_RATE_LIMIT_WAIT = 5.0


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
        if status is not None:
            return Unavailable(f"{name} answered HTTP {status} while {doing}; try again later.")
        if isinstance(error, requests.exceptions.Timeout):
            return Unavailable(f"{name} did not answer in time while {doing}; try again later.")
        if isinstance(error, requests.exceptions.ConnectionError):
            return Unavailable(f"{name} could not be reached while {doing}.")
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

    def _apply_rate_limit(self) -> None:
        """Waits for this host's turn (process-wide, Issue #715)."""
        HOST_THROTTLE.wait(host_of(self.base_url), self.min_request_interval)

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
        return self._get_url(url, params)

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_exception_type(
            (
                requests.exceptions.ConnectionError,
                requests.exceptions.Timeout,
                requests.exceptions.ChunkedEncodingError,
            )
        ),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _get_url(self, url: str, params: Optional[Dict[str, Any]] = None) -> requests.Response:
        """`_get` for a full URL: a provider's second service on another path or host gets the
        same pacing, connection retries and 429 handling (Issue #713)."""
        provider = type(self).__name__
        for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
            self._apply_rate_limit()
            response = self.session.get(url, params=params, timeout=self.policy.timeout)
            self._note_usage(response)
            if response.status_code != 429:
                break
            requested = retry_after_seconds(response)
            wait = _DEFAULT_RATE_LIMIT_WAIT * (attempt + 1) if requested is None else requested
            if wait > MAX_RATE_LIMIT_WAIT or attempt == MAX_RATE_LIMIT_RETRIES:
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
            time.sleep(wait)
        response.raise_for_status()
        return response
