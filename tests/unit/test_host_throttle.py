"""The process-wide per-host throttle (Issue #715, from #611)."""

import threading
from typing import List

import pytest

from zotero_cli.core.utils.host_throttle import HostThrottle, host_of


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0
        self.slept: List[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def _throttle() -> "tuple[HostThrottle, _Clock]":
    clock = _Clock()
    return HostThrottle(clock=clock, sleep=clock.sleep), clock


def test_the_first_request_to_a_host_goes_at_once() -> None:
    throttle, clock = _throttle()

    assert throttle.wait("a.test", 1.1) == 0.0
    assert clock.slept == []


def test_the_next_one_waits_for_the_interval() -> None:
    throttle, clock = _throttle()

    throttle.wait("a.test", 1.1)
    waited = throttle.wait("a.test", 1.1)

    assert waited == pytest.approx(1.1)
    assert clock.slept == [pytest.approx(1.1)]


def test_a_request_after_the_interval_does_not_wait() -> None:
    throttle, clock = _throttle()
    throttle.wait("a.test", 1.0)
    clock.now += 5

    assert throttle.wait("a.test", 1.0) == 0.0


def test_hosts_are_independent() -> None:
    throttle, clock = _throttle()
    throttle.wait("a.test", 1.0)

    assert throttle.wait("b.test", 1.0) == 0.0
    assert clock.slept == []


def test_no_interval_means_no_pacing_and_no_slot() -> None:
    throttle, clock = _throttle()

    assert throttle.wait("a.test", 0) == 0.0
    assert throttle.wait("a.test", 0) == 0.0
    assert clock.slept == []


def test_reset_forgets_the_hosts() -> None:
    throttle, _ = _throttle()
    throttle.wait("a.test", 1.0)

    throttle.reset()

    assert throttle.wait("a.test", 1.0) == 0.0


def test_threads_get_distinct_slots_so_requests_never_leave_together() -> None:
    """The read-sleep-write race: two threads read the same last time and both fired. A slot is
    now reserved under the lock, so each of eight callers gets its own, `interval` apart."""
    clock = _Clock()
    throttle = HostThrottle(clock=clock, sleep=lambda _seconds: None)
    waits: List[float] = []
    lock = threading.Lock()

    def go() -> None:
        waited = throttle.wait("a.test", 1.0)
        with lock:
            waits.append(waited)

    threads = [threading.Thread(target=go) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(waits) == [float(n) for n in range(8)]


def test_the_host_is_the_netloc_in_lower_case() -> None:
    assert host_of("https://API.Example.org/graph/v1/paper") == "api.example.org"


# --- a shared backend (Issue #756) ---


def test_the_docs_say_it_is_shared_by_default_and_how_to_turn_that_off() -> None:
    doc = host_throttle_module().__doc__ or ""

    assert "Shared by default" in doc
    assert "ZOTERO_CLI_SHARED_THROTTLE=0" in doc


def host_throttle_module():
    import zotero_cli.core.utils.host_throttle as module

    return module


def test_a_caller_can_supply_a_backend() -> None:
    from zotero_cli.core.utils.host_throttle import ThrottleBackend

    class Recording:
        def __init__(self) -> None:
            self.asked: List[tuple] = []

        def reserve(self, host: str, interval: float) -> float:
            self.asked.append((host, interval))
            return 0.25

    backend: ThrottleBackend = Recording()
    slept: List[float] = []
    throttle = HostThrottle(sleep=slept.append, backend=backend)

    assert throttle.wait("a.test", 3.0) == 0.25
    assert slept == [0.25]
    assert backend.asked == [("a.test", 3.0)]  # type: ignore[attr-defined]


def test_use_backend_switches_a_running_throttle() -> None:
    from zotero_cli.core.utils.host_throttle import MemoryBackend

    throttle, _ = _throttle()
    throttle.wait("a.test", 5.0)
    throttle.use_backend(MemoryBackend())

    assert throttle.wait("a.test", 5.0) == 0.0  # the old slot is not known to the new backend


def test_a_zero_interval_never_touches_the_backend() -> None:
    class Failing:
        def reserve(self, host: str, interval: float) -> float:
            raise AssertionError("not asked")

    assert HostThrottle(backend=Failing()).wait("a.test", 0) == 0.0


# the file backend


def _file_backend(tmp_path, clock):
    from zotero_cli.core.utils.host_throttle import FileBackend

    return FileBackend(tmp_path / "throttle", clock=clock)


def test_the_file_backend_spaces_reservations_by_the_interval(tmp_path) -> None:
    now = [1000.0]
    backend = _file_backend(tmp_path, lambda: now[0])

    delays = [backend.reserve("export.arxiv.org", 3.0) for _ in range(3)]

    assert delays == [0.0, 3.0, 6.0]


def test_the_file_backend_forgets_a_slot_in_the_past(tmp_path) -> None:
    now = [1000.0]
    backend = _file_backend(tmp_path, lambda: now[0])
    backend.reserve("a.test", 3.0)
    now[0] += 10

    assert backend.reserve("a.test", 3.0) == 0.0


def test_the_file_backend_keeps_hosts_apart(tmp_path) -> None:
    backend = _file_backend(tmp_path, lambda: 1000.0)
    backend.reserve("a.test", 3.0)

    assert backend.reserve("b.test", 3.0) == 0.0


def test_a_damaged_slot_file_is_no_reservation(tmp_path) -> None:
    backend = _file_backend(tmp_path, lambda: 1000.0)
    directory = tmp_path / "throttle"
    directory.mkdir()
    (directory / "a.test.slot").write_text("not a number")

    assert backend.reserve("a.test", 3.0) == 0.0


def test_the_slot_file_is_private_and_the_host_name_is_safe(tmp_path) -> None:
    import os
    import stat

    backend = _file_backend(tmp_path, lambda: 1000.0)
    backend.reserve("../evil/host:80", 3.0)

    [created] = list((tmp_path / "throttle").iterdir())
    assert created.parent == tmp_path / "throttle"
    assert "/" not in created.name
    if os.name != "nt":
        assert stat.S_IMODE(created.stat().st_mode) == 0o600


def test_threads_of_one_process_share_the_file_backend(tmp_path) -> None:
    backend = _file_backend(tmp_path, lambda: 1000.0)
    delays: List[float] = []

    def reserve() -> None:
        delays.append(backend.reserve("a.test", 1.0))

    threads = [threading.Thread(target=reserve) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(delays) == [float(i) for i in range(8)]


@pytest.mark.skipif(__import__("os").name == "nt", reason="uses POSIX file locks in the test")
def test_two_processes_do_not_share_a_slot(tmp_path) -> None:
    """Issue #756: separate processes reserve through the same files, so no two slots overlap."""
    import subprocess
    import sys

    program = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from zotero_cli.core.utils.host_throttle import FileBackend\n"
        "seen = []\n"
        "def clock():\n"
        "    seen.append(time.time())\n"
        "    return seen[-1]\n"
        "backend = FileBackend(Path(sys.argv[1]), clock=clock)\n"
        "for _ in range(15):\n"
        "    delay = backend.reserve('export.arxiv.org', 0.5)\n"
        "    print(seen[-1] + delay, flush=True)\n"
    )
    processes = [
        subprocess.Popen(
            [sys.executable, "-I", "-c", program, str(tmp_path / "throttle")],
            stdout=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    slots = sorted(float(line) for p in processes for line in p.communicate()[0].split())

    assert len(slots) == 30
    gaps = [b - a for a, b in zip(slots, slots[1:])]
    # each slot is the very `now` its reservation used, plus its delay: no clock skew to allow for
    assert min(gaps) >= 0.5 - 1e-6


# choosing it


def test_the_file_backend_is_the_default_and_the_environment_can_turn_it_off(
    tmp_path, monkeypatch
) -> None:
    from zotero_cli.core.utils.host_throttle import (
        SHARED_THROTTLE_ENV,
        FileBackend,
        shared_backend_from_environment,
    )

    monkeypatch.delenv(SHARED_THROTTLE_ENV, raising=False)
    assert isinstance(shared_backend_from_environment(tmp_path / "t"), FileBackend)

    monkeypatch.setenv(SHARED_THROTTLE_ENV, "1")
    assert isinstance(shared_backend_from_environment(tmp_path / "t"), FileBackend)
    for off in ("0", "false", "no", "off"):
        monkeypatch.setenv(SHARED_THROTTLE_ENV, off)
        assert shared_backend_from_environment(tmp_path / "t") is None


def test_an_unusable_directory_keeps_the_default_and_says_so(tmp_path, monkeypatch, caplog) -> None:
    from zotero_cli.core.utils.host_throttle import (
        SHARED_THROTTLE_ENV,
        shared_backend_from_environment,
    )

    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setenv(SHARED_THROTTLE_ENV, "1")

    assert shared_backend_from_environment(blocker / "throttle") is None
    assert "pacing stays per process" in caplog.text


def test_an_unusable_directory_is_quiet_unless_sharing_was_asked_for(
    tmp_path, monkeypatch, caplog
) -> None:
    import logging

    from zotero_cli.core.utils.host_throttle import (
        SHARED_THROTTLE_ENV,
        shared_backend_from_environment,
    )

    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.delenv(SHARED_THROTTLE_ENV, raising=False)

    with caplog.at_level(logging.WARNING):
        assert shared_backend_from_environment(blocker / "throttle") is None

    assert "pacing stays per process" not in caplog.text
