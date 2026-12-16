"""Issue #829: an allowance that runs out over a day or month is counted, and a run is stopped
before it is spent."""

import warnings
from datetime import datetime, timezone
from typing import List

import pytest

from zotero_cli.core.exceptions import QuotaExhausted
from zotero_cli.core.utils.host_throttle import (
    NOTICE_AFTER,
    FileBackend,
    HostThrottle,
    ThrottleWarning,
)
from zotero_cli.core.utils.rate_policies import (
    WINDOW_DAY,
    WINDOW_MONTH,
    Allowance,
    policy_for,
)

HOST = "api.core.ac.uk"
MONTHLY = Allowance(10, WINDOW_MONTH)
DAILY = Allowance(10, WINDOW_DAY)


class _Wall:
    def __init__(self, when: datetime) -> None:
        self.when = when

    def __call__(self) -> datetime:
        return self.when


def _utc(year: int, month: int, day: int, hour: int = 0, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def _throttle(when=_utc(2026, 12, 15, 10, 0), **kwargs):
    wall = _Wall(when)
    return HostThrottle(sleep=lambda seconds: None, wall=wall, **kwargs), wall


# --- the window -----------------------------------------------------------------------------------


def test_a_day_is_named_by_its_date_and_ends_at_midnight_utc() -> None:
    now = _utc(2026, 12, 15, 23, 59)

    assert DAILY.window_id(now) == "2026-12-15"
    assert DAILY.resets_at(now) == _utc(2026, 12, 16, 0, 0)


def test_a_month_is_named_by_year_and_month_and_ends_on_the_first() -> None:
    assert MONTHLY.window_id(_utc(2026, 12, 15)) == "2026-12"
    assert MONTHLY.resets_at(_utc(2026, 12, 15)) == _utc(2027, 1, 1)
    assert MONTHLY.resets_at(_utc(2026, 2, 28, 23)) == _utc(2026, 3, 1)
    assert MONTHLY.resets_at(_utc(2026, 1, 31)) == _utc(2026, 2, 1)


def test_the_allowance_says_what_it_is_in_words() -> None:
    assert MONTHLY.describe() == "10 requests a month"
    assert Allowance(100_000, WINDOW_DAY).describe() == "100,000 requests a day"


# --- counting and stopping ------------------------------------------------------------------------


def test_each_request_is_counted_and_the_one_past_the_limit_is_refused() -> None:
    throttle, _ = _throttle()
    for _ in range(10):
        throttle.acquire(HOST, 0, allowance=MONTHLY)

    assert throttle.usage(HOST, MONTHLY).used == 10
    with pytest.raises(QuotaExhausted) as refused:
        throttle.acquire(HOST, 0, allowance=MONTHLY)

    assert refused.value.resets_at == _utc(2027, 1, 1)
    assert refused.value.retry_after == pytest.approx(16 * 86400 + 14 * 3600)
    assert "10 requests a month" in str(refused.value)
    assert throttle.usage(HOST, MONTHLY).used == 10  # the refused one was not counted


def test_the_count_starts_again_in_the_next_window() -> None:
    throttle, wall = _throttle()
    for _ in range(10):
        throttle.acquire(HOST, 0, allowance=DAILY)
    wall.when = _utc(2026, 12, 16, 0, 1)

    throttle.acquire(HOST, 0, allowance=DAILY)

    assert throttle.usage(HOST, DAILY).used == 1


def test_a_request_that_is_not_sent_is_not_counted() -> None:
    from zotero_cli.core.exceptions import RateLimited

    throttle, _ = _throttle()
    throttle.cool(HOST, 3600)

    with pytest.raises(RateLimited):
        throttle.acquire(HOST, 0, allowance=MONTHLY)

    assert throttle.usage(HOST, MONTHLY).used == 0


def test_without_an_allowance_nothing_is_counted() -> None:
    throttle, _ = _throttle()
    throttle.acquire(HOST, 0)

    assert throttle.usage(HOST, MONTHLY).used == 0


def test_a_host_the_provider_says_is_spent_stops_every_caller() -> None:
    throttle, _ = _throttle()
    throttle.acquire(HOST, 0, allowance=MONTHLY)

    throttle.exhaust(HOST, MONTHLY)

    with pytest.raises(QuotaExhausted):
        throttle.acquire(HOST, 0, allowance=MONTHLY)
    assert throttle.usage(HOST, MONTHLY).used == 10


# --- saying so ------------------------------------------------------------------------------------


def test_eighty_percent_is_announced_once_for_the_window() -> None:
    lines: List[str] = []
    from zotero_cli.core.utils.notify import set_default_notify

    set_default_notify(lines.append)  # what main() installs; the conftest clears it after
    throttle, _ = _throttle()

    for _ in range(10):
        throttle.acquire(HOST, 0, allowance=MONTHLY)

    assert lines == [
        "8 of the 10 requests a month that api.core.ac.uk allows have been used (80%); "
        "the count starts again at 2027-01-01 00:00 UTC."
    ]


def test_in_a_library_it_is_a_warning_that_can_be_made_an_exception() -> None:
    throttle, _ = _throttle()
    for _ in range(7):
        throttle.acquire(HOST, 0, allowance=MONTHLY)

    with warnings.catch_warnings():
        warnings.simplefilter("error", ThrottleWarning)
        with pytest.raises(ThrottleWarning, match="requests a month that"):
            throttle.acquire(HOST, 0, allowance=MONTHLY)  # the 8th


def test_below_eighty_percent_nothing_is_said() -> None:
    throttle, _ = _throttle()

    with warnings.catch_warnings():
        warnings.simplefilter("error", ThrottleWarning)
        for _ in range(7):
            throttle.acquire(HOST, 0, allowance=MONTHLY)


# --- sharing --------------------------------------------------------------------------------------


def test_two_throttles_sharing_a_directory_share_the_count(tmp_path) -> None:
    a, _ = _throttle(backend=FileBackend(tmp_path))
    b, _ = _throttle(backend=FileBackend(tmp_path))
    for _ in range(6):
        a.acquire(HOST, 0, allowance=MONTHLY)
    for _ in range(4):
        b.acquire(HOST, 0, allowance=MONTHLY)

    with pytest.raises(QuotaExhausted):
        a.acquire(HOST, 0, allowance=MONTHLY)
    assert b.usage(HOST, MONTHLY).used == 10


def test_a_backend_that_only_reserves_counts_per_process() -> None:
    class Reserving:
        def reserve(self, host: str, interval: float) -> float:
            return 0.0

    throttle, _ = _throttle(backend=Reserving())
    for _ in range(10):
        throttle.acquire(HOST, 0, allowance=MONTHLY)

    with pytest.raises(QuotaExhausted):
        throttle.acquire(HOST, 0, allowance=MONTHLY)


# --- the clients ----------------------------------------------------------------------------------


def test_core_and_unpaywall_count_what_they_publish() -> None:
    assert policy_for("api.core.ac.uk").allowance == Allowance(3000, WINDOW_MONTH)
    assert policy_for("api.unpaywall.org").allowance == Allowance(100_000, WINDOW_DAY)
    assert policy_for("api.crossref.org").allowance is None


def test_a_client_counts_every_request_it_sends() -> None:
    from unittest.mock import MagicMock

    import requests

    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE
    from zotero_cli.core.utils.rate_policies import POLICIES, RatePolicy
    from zotero_cli.infra.base_api_client import BaseAPIClient

    class Client(BaseAPIClient):
        pass

    POLICIES["counted.test"] = RatePolicy("counted.test", allowance=Allowance(2, WINDOW_DAY))
    try:
        client = Client(base_url="https://counted.test", min_request_interval=0)
        client.session = MagicMock(spec=["get"])
        ok = requests.Response()
        ok.status_code = 200
        client.session.get.return_value = ok

        client._get("a")
        client._get("b")
        with pytest.raises(QuotaExhausted):
            client._get("c")

        assert client.session.get.call_count == 2  # the third was never sent
        assert HOST_THROTTLE.usage("counted.test", Allowance(2, WINDOW_DAY)).used == 2
    finally:
        del POLICIES["counted.test"]


def test_a_429_that_means_a_spent_allowance_stops_the_count_for_everyone() -> None:
    import requests

    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE
    from zotero_cli.core.utils.rate_policies import POLICIES, RatePolicy
    from zotero_cli.infra.base_api_client import BaseAPIClient

    class Client(BaseAPIClient):
        pass

    allowance = Allowance(1000, WINDOW_DAY)
    POLICIES["spent.test"] = RatePolicy("spent.test", allowance=allowance)
    try:
        client = Client(base_url="https://spent.test", min_request_interval=0)
        response = requests.Response()
        response.status_code = 429
        response.headers["Retry-After"] = "7200"
        error = requests.exceptions.HTTPError("429", response=response)

        assert isinstance(client._failure(error, "searching"), QuotaExhausted)

        assert HOST_THROTTLE.usage("spent.test", allowance).used == 1000
    finally:
        del POLICIES["spent.test"]


def test_a_notice_threshold_is_not_a_wait() -> None:
    assert NOTICE_AFTER > 0  # the 80% notice does not delay the request it comes with
