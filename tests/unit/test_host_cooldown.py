"""Issue #828: a refusal one caller met is known to the others; a host that allows one request
at a time gets one; a long wait is announced and a too-long one refused."""

import subprocess
import sys
import warnings
from typing import List

import pytest

from zotero_cli.core.exceptions import RateLimited
from zotero_cli.core.utils.host_throttle import (
    LEASE_POLL,
    MAX_COOLDOWN,
    MAX_COOLDOWN_WAIT,
    NOTICE_AFTER,
    FileBackend,
    HostThrottle,
    ThrottleWarning,
)

HOST = "export.arxiv.org"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: List[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _throttle(**kwargs):
    clock = _Clock()
    return HostThrottle(clock=clock, sleep=clock.sleep, **kwargs), clock


# --- the cooldown ---------------------------------------------------------------------------------


def test_a_host_that_asked_to_be_left_alone_is_waited_for() -> None:
    throttle, clock = _throttle()
    throttle.cool(HOST, 20)

    waited = throttle.wait(HOST, 1.0)

    assert waited == 20
    assert clock.slept == [20]


def test_the_requests_after_a_cooldown_are_spaced_not_released_together() -> None:
    throttle, clock = _throttle()
    throttle.cool(HOST, 10)

    delays = [throttle.wait(HOST, 2.0) for _ in range(3)]

    assert delays == [10, 2, 2]


def test_a_cooldown_does_not_touch_other_hosts() -> None:
    throttle, _ = _throttle()
    throttle.cool(HOST, 20)

    assert throttle.wait("api.crossref.org", 1.0) == 0


def test_a_cooldown_too_long_to_wait_is_refused_with_the_time_left() -> None:
    throttle, clock = _throttle()
    throttle.cool(HOST, MAX_COOLDOWN_WAIT + 100)

    with pytest.raises(RateLimited) as refused:
        throttle.wait(HOST, 1.0)

    assert refused.value.retry_after == pytest.approx(MAX_COOLDOWN_WAIT + 100)
    assert clock.slept == []  # it did not sleep, and it did not use up a slot


def test_a_cooldown_that_runs_out_by_itself_is_gone() -> None:
    throttle, clock = _throttle()
    throttle.cool(HOST, 50)
    clock.now += 60

    assert throttle.cooldown_left(HOST) == 0
    assert throttle.wait(HOST, 1.0) == 0


def test_no_cooldown_is_kept_longer_than_a_day_and_none_for_zero() -> None:
    throttle, _ = _throttle()
    throttle.cool(HOST, 10 * MAX_COOLDOWN)
    assert throttle.cooldown_left(HOST) == MAX_COOLDOWN

    other, _ = _throttle()
    other.cool(HOST, 0)
    other.cool(HOST, -5)
    assert other.cooldown_left(HOST) == 0


def test_a_second_cooldown_never_shortens_the_first() -> None:
    throttle, _ = _throttle()
    throttle.cool(HOST, 25)
    throttle.cool(HOST, 5)

    assert throttle.cooldown_left(HOST) == 25


# --- a call that may only wait so long ------------------------------------------------------------


def test_a_turn_further_away_than_the_call_may_wait_is_refused_and_keeps_no_slot() -> None:
    throttle, clock = _throttle()
    throttle.wait(HOST, 10.0)  # takes the first slot; the next one is 10 s away

    with pytest.raises(RateLimited, match="may wait"):
        throttle.acquire(HOST, 10.0, max_wait=2.0)

    assert throttle.acquire(HOST, 10.0).waited == 10.0  # the refused call took nothing


# --- saying so ------------------------------------------------------------------------------------


def test_a_long_wait_is_announced_once_with_the_host_and_the_reason() -> None:
    throttle, _ = _throttle()
    throttle.cool(HOST, NOTICE_AFTER + 10)

    with pytest.warns(ThrottleWarning, match="export.arxiv.org.*left alone") as caught:
        throttle.wait(HOST, 1.0)
    assert len(caught) == 1

    with warnings.catch_warnings(record=True) as again:
        warnings.simplefilter("always")
        throttle.wait(HOST, 1.0)  # a second request in the same wait says nothing more
    assert not again


def test_a_short_wait_is_not_announced() -> None:
    throttle, _ = _throttle()
    throttle.cool(HOST, NOTICE_AFTER - 1)

    with warnings.catch_warnings():
        warnings.simplefilter("error", ThrottleWarning)
        throttle.wait(HOST, 1.0)


def test_an_application_can_turn_the_warning_into_an_exception() -> None:
    throttle, clock = _throttle()
    throttle.cool(HOST, NOTICE_AFTER + 10)

    with warnings.catch_warnings():
        warnings.simplefilter("error", ThrottleWarning)
        with pytest.raises(ThrottleWarning):
            throttle.wait(HOST, 1.0)

    assert clock.slept == []  # it failed instead of waiting


# --- requests in flight ---------------------------------------------------------------------------


def test_a_host_that_allows_one_request_at_a_time_gets_one() -> None:
    throttle, _ = _throttle()
    first = throttle.acquire(HOST, 0, max_concurrent=1)

    with pytest.raises(RateLimited, match="in flight"):
        throttle.acquire(HOST, 0, max_concurrent=1, max_wait=1.0)

    first.release()
    assert throttle.acquire(HOST, 0, max_concurrent=1, max_wait=1.0).host == HOST


def test_a_waiting_caller_gets_the_place_when_it_is_released() -> None:
    clock = _Clock()
    holder: List = []

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        if holder:
            holder.pop().release()  # the request in flight finishes while the other waits

    throttle = HostThrottle(clock=clock, sleep=sleep)
    holder.append(throttle.acquire(HOST, 0, max_concurrent=1))

    permit = throttle.acquire(HOST, 0, max_concurrent=1)

    assert permit.waited == pytest.approx(LEASE_POLL)


def test_two_requests_fit_when_the_host_allows_two() -> None:
    throttle, _ = _throttle()
    throttle.acquire(HOST, 0, max_concurrent=2)
    throttle.acquire(HOST, 0, max_concurrent=2)

    with pytest.raises(RateLimited):
        throttle.acquire(HOST, 0, max_concurrent=2, max_wait=0.5)


def test_a_place_nobody_released_expires() -> None:
    throttle, clock = _throttle()
    throttle.acquire(HOST, 0, max_concurrent=1, lease_ttl=30)  # a crashed process
    clock.now += 31

    assert throttle.acquire(HOST, 0, max_concurrent=1, max_wait=1.0).waited == 0


def test_a_permit_releases_at_the_end_of_a_with_block_and_only_once() -> None:
    throttle, _ = _throttle()
    with throttle.acquire(HOST, 0, max_concurrent=1) as permit:
        pass
    permit.release()  # a second release is harmless

    assert throttle.acquire(HOST, 0, max_concurrent=1, max_wait=1.0).waited == 0


def test_without_a_limit_no_place_is_taken() -> None:
    throttle, _ = _throttle()
    for _ in range(5):
        throttle.acquire(HOST, 0)  # never released, never blocks


# --- sharing --------------------------------------------------------------------------------------


def test_two_throttles_sharing_a_directory_share_a_cooldown(tmp_path) -> None:
    clock = _Clock()
    a = HostThrottle(clock=clock, sleep=clock.sleep, backend=FileBackend(tmp_path, clock=clock))
    b = HostThrottle(clock=clock, sleep=clock.sleep, backend=FileBackend(tmp_path, clock=clock))
    a.cool(HOST, 20)

    assert b.cooldown_left(HOST) == 20
    assert b.wait(HOST, 1.0) == 20


def test_two_throttles_sharing_a_directory_share_the_places(tmp_path) -> None:
    clock = _Clock()
    a = HostThrottle(clock=clock, sleep=clock.sleep, backend=FileBackend(tmp_path, clock=clock))
    b = HostThrottle(clock=clock, sleep=clock.sleep, backend=FileBackend(tmp_path, clock=clock))
    a.acquire(HOST, 0, max_concurrent=1)

    with pytest.raises(RateLimited, match="in flight"):
        b.acquire(HOST, 0, max_concurrent=1, max_wait=1.0)


@pytest.mark.skipif(__import__("os").name == "nt", reason="uses POSIX file locks in the test")
def test_a_cooldown_recorded_by_another_process_is_seen(tmp_path) -> None:
    program = (
        "import sys\n"
        "from pathlib import Path\n"
        "from zotero_cli.core.utils.host_throttle import FileBackend, HostThrottle\n"
        "HostThrottle(backend=FileBackend(Path(sys.argv[1]))).cool('export.arxiv.org', 25)\n"
    )
    subprocess.run([sys.executable, "-I", "-c", program, str(tmp_path)], check=True)

    mine = HostThrottle(backend=FileBackend(tmp_path))

    assert 20 < mine.cooldown_left(HOST) <= 25


def test_a_file_an_earlier_version_wrote_is_read_as_the_slot(tmp_path) -> None:
    clock = _Clock()
    (tmp_path / f"{HOST}.slot").write_text(repr(clock.now + 10))

    assert FileBackend(tmp_path, clock=clock).reserve(HOST, 3.0) == 10


def test_a_backend_that_only_reserves_still_works_with_a_cooldown_per_process() -> None:
    class Reserving:
        def reserve(self, host: str, interval: float) -> float:
            return 2.0

    throttle, clock = _throttle(backend=Reserving())
    throttle.cool(HOST, 7)

    assert throttle.wait(HOST, 1.0) == 7  # the cooldown, which is longer than its slot
    assert throttle.acquire(HOST, 0, max_concurrent=1).waited == 0  # it has run out by now

    with pytest.raises(RateLimited, match="in flight"):  # places are kept per process
        throttle.acquire(HOST, 0, max_concurrent=1, max_wait=1.0)


def test_in_the_command_line_the_notice_is_a_plain_line_and_no_warning() -> None:
    from zotero_cli.core.utils.notify import set_default_notify

    lines: List[str] = []
    set_default_notify(lines.append)  # what main() installs; the conftest clears it after
    throttle, _ = _throttle()
    throttle.cool(HOST, NOTICE_AFTER + 10)

    with warnings.catch_warnings():
        warnings.simplefilter("error", ThrottleWarning)
        throttle.wait(HOST, 1.0)

    assert len(lines) == 1
    assert "export.arxiv.org" in lines[0]
