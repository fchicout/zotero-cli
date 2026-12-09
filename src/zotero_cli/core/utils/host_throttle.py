"""Per-host request pacing (Issue #715, from #611; shared backend: Issue #756).

Each client used to pace itself: read when its last request was, sleep, write the time back,
without a lock, so two threads could both read the same value and fire together, and two
clients of one provider did not know about each other. Here the caller reserves its slot under
a lock (the previous request's slot plus the interval) and sleeps outside it, so requests to a
host leave at least `interval` apart however many callers there are.

**The default is process-wide, not machine-wide.** Two processes of one program (two worker
replicas, two shell commands run at once, a server and a worker) each think they are alone, so
together they can break a provider's rule (arXiv: one request every three seconds across
everything under your control). Where that matters, a shared backend keeps the slots outside
the process: `FileBackend` (one machine; chosen with `ZOTERO_CLI_SHARED_THROTTLE=1`) or any
object with the `ThrottleBackend` shape that a caller supplies (a database row, Redis)."""

import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, Iterator, Optional, Protocol, TextIO
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
    import msvcrt
else:
    import fcntl

SHARED_THROTTLE_ENV = "ZOTERO_CLI_SHARED_THROTTLE"


class ThrottleBackend(Protocol):
    """Where the next free slot of each host is kept."""

    def reserve(self, host: str, interval: float) -> float:
        """Reserves the next slot for `host`, `interval` seconds after the previous one, and
        returns how many seconds from now it starts (0 when it is free). Must be atomic for
        every caller that shares the backend."""


class MemoryBackend:
    """The default: slots in this process, under a lock."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._next_slot: Dict[str, float] = {}

    def reserve(self, host: str, interval: float) -> float:
        with self._lock:
            now = self._clock()
            slot = max(now, self._next_slot.get(host, now))
            self._next_slot[host] = slot + interval
        return slot - now

    def reset(self) -> None:
        with self._lock:
            self._next_slot.clear()


class FileBackend:
    """Slots shared by every process of this user on this machine: one small file per host
    holds the wall-clock time its next slot is free, updated under an OS file lock."""

    def __init__(self, directory: Path, clock: Callable[[], float] = time.time) -> None:
        self._directory = Path(directory)
        self._clock = clock
        self._thread_lock = threading.Lock()  # a file lock does not exclude threads of a process

    def reserve(self, host: str, interval: float) -> float:
        safe = "".join(c if c.isalnum() or c in ".-" else "_" for c in host)
        path = self._directory / f"{safe}.slot"
        with self._thread_lock, _locked(path) as handle:
            now = self._clock()
            handle.seek(0)
            text = handle.read().strip()
            try:
                next_free = float(text)
            except ValueError:  # empty or damaged: no earlier reservation is known
                next_free = now
            slot = max(now, next_free)
            handle.seek(0)
            handle.truncate()
            handle.write(repr(slot + interval))
            handle.flush()
        return slot - now


@contextmanager
def _locked(path: Path) -> Iterator[TextIO]:
    """`path` opened for reading and writing, exclusively locked, created private (0600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    handle = os.fdopen(fd, "r+")
    try:
        if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield handle
    finally:
        handle.close()  # closing releases the lock


class HostThrottle:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
        backend: Optional[ThrottleBackend] = None,
    ) -> None:
        self._sleep = sleep
        self._backend: ThrottleBackend = backend or MemoryBackend(clock)

    def use_backend(self, backend: ThrottleBackend) -> None:
        """Keeps the slots in `backend` from now on, for every client of this process."""
        self._backend = backend

    def wait(self, host: str, interval: float) -> float:
        """Blocks until a request to `host` may go out, keeping `interval` seconds between
        requests to it. The first one goes at once. Returns the seconds it waited."""
        if interval <= 0:
            return 0.0
        delay = self._backend.reserve(host, interval)
        if delay > 0:
            (self._sleep or time.sleep)(delay)
        return max(delay, 0.0)

    def reset(self) -> None:
        """Forgets every host (tests, so one test's requests do not pace the next)."""
        reset = getattr(self._backend, "reset", None)
        if reset is not None:
            reset()


def host_of(url: str) -> str:
    return urlparse(url).netloc.lower() or url


def shared_backend_from_environment(
    directory: Optional[Path] = None,
) -> Optional[ThrottleBackend]:
    """A `FileBackend` under the per-user state directory when `ZOTERO_CLI_SHARED_THROTTLE` is
    set to 1/true/yes, else None. A directory that cannot be used keeps the default and says so."""
    if os.environ.get(SHARED_THROTTLE_ENV, "").strip().lower() not in ("1", "true", "yes"):
        return None
    try:
        if directory is None:
            from zotero_cli.core.config import default_storage_dir

            directory = default_storage_dir().expanduser() / "throttle"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return FileBackend(directory)
    except OSError as error:
        logger.warning(
            "%s is set but %s cannot be used (%s); pacing stays per process.",
            SHARED_THROTTLE_ENV,
            directory,
            error,
        )
        return None


HOST_THROTTLE = HostThrottle(backend=shared_backend_from_environment())
