"""Per-host request pacing and shared back-off (Issue #715, from #611; shared backend: Issue
#756; cooldown and concurrency: Issue #828).

Each client used to pace itself: read when its last request was, sleep, write the time back,
without a lock, so two threads could both read the same value and fire together, and two
clients of one provider did not know about each other. Here the caller reserves its slot under
a lock (the previous request's slot plus the interval) and sleeps outside it, so requests to a
host leave at least `interval` apart however many callers there are.

**What a host remembers.** One small record per host, updated atomically by whoever shares the
backend: `next` (when its next slot is free), `cooldown` (until when it asked to be left alone,
after a 429) and `leases` (the requests in flight, for a host that allows only so many at once).
A refusal recorded by one caller is therefore seen by all the others: they wait it out instead
of each asking the provider again and being refused again. A cooldown longer than a command
would wait (a daily allowance) is not waited out: `acquire` raises `RateLimited` with the time
left, at once.

**Waiting is the default, and it says so.** A wait longer than `NOTICE_AFTER` seconds is
announced once: as a line on stderr in the command line (the notify sink `main()` installs), as
a `ThrottleWarning` for a program that uses the library. An application that would rather fail
promotes the warning with `warnings.simplefilter("error", ThrottleWarning)`, or passes
`max_wait` (a call's deadline does the same).

**Shared by default.** The record lives in one file per host under the per-user state directory
(`FileBackend`, atomic across the processes of this user on this machine), unless
`ZOTERO_CLI_SHARED_THROTTLE=0`. Where that cannot be used the pacing stays per process. Two
processes of one program, a server and a worker, two shell commands run at once, then keep one
clock between them (arXiv: one request every three seconds across everything under your
control). Across machines, any object with the `StateBackend` shape that a caller supplies (a
database row, Redis) does the same; one that only has `reserve` (`ThrottleBackend`) keeps
working, with the cooldown and the leases then kept per process."""

import json
import logging
import os
import sys
import threading
import time
import uuid
import warnings
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Protocol,
    TextIO,
    Tuple,
    TypeVar,
    cast,
)
from urllib.parse import urlparse

from zotero_cli.core.exceptions import QuotaExhausted, RateLimited
from zotero_cli.core.utils.notify import default_notify
from zotero_cli.core.utils.rate_policies import Allowance

logger = logging.getLogger(__name__)

if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
    import msvcrt
else:
    import fcntl

SHARED_THROTTLE_ENV = "ZOTERO_CLI_SHARED_THROTTLE"

# A wait longer than this is announced (once per cooldown) with a ThrottleWarning.
NOTICE_AFTER = 5.0
# A cooldown longer than this is not waited out: the caller gets RateLimited at once.
MAX_COOLDOWN_WAIT = 30.0
# No cooldown is recorded for longer than a day, whatever a provider asks.
MAX_COOLDOWN = 24 * 3600.0
# How often a caller that is waiting for a free place looks again.
LEASE_POLL = 0.2
# The share of an allowance after which its use is announced once (Issue #829).
ALLOWANCE_NOTICE = 0.8

# What a backend keeps for one host: a plain dict that any store can write as JSON.
State = Dict[str, Any]

# Where a host's record keeps its cool-down time and its places in flight.
COOLDOWN_KEY = "cooldown"
LEASES_KEY = "leases"
USAGE_KEY = "usage"  # the requests counted against an allowance, and in which window
T = TypeVar("T")


class ThrottleWarning(UserWarning):
    """A request is waiting for its turn long enough that the person or program using zotero-cli
    should know (a provider asked to be left alone, or its limit is being kept). It does not
    stop anything; `warnings.simplefilter("error", ThrottleWarning)` makes it an exception."""


class ThrottleBackend(Protocol):
    """Where the next free slot of each host is kept (the original, one-method shape)."""

    def reserve(self, host: str, interval: float) -> float:
        """Reserves the next slot for `host`, `interval` seconds after the previous one, and
        returns how many seconds from now it starts (0 when it is free). Must be atomic for
        every caller that shares the backend."""


class StateBackend(ThrottleBackend, Protocol):
    """A backend that keeps the whole record of a host (slot, cooldown, leases), so that a
    refusal or a request in flight is known to every caller that shares it."""

    def transact(self, host: str, change: Callable[[State, float], T]) -> T:
        """Calls `change(state, now)` on the host's record, atomically for every caller that
        shares the backend, stores what it left in `state`, and returns its result. `now` is
        this backend's clock (the times in the record are on it too)."""


@dataclass(frozen=True)
class Turn:
    """What reserving a place in a host's queue came to."""

    delay: float  # seconds until the slot starts
    cooling: bool  # the host asked to be left alone, and that decided the delay
    cooldown_left: float  # seconds the cooldown still has to run (0 when none)
    refused: bool  # the slot was not reserved: it would be further away than may be waited
    used: int = 0  # requests counted in the allowance window, this one included
    spent: bool = False  # refused because the allowance of the window is used up (Issue #829)


@dataclass(frozen=True)
class Usage:
    """How much of a host's allowance this window has used."""

    used: int
    limit: int
    resets_at: datetime


# --- what is done to a host's record (pure: no clock, no storage) ---------------------------------


# The window the allowance is counted in, and its limit: ("2026-12", 3000).
Quota = Tuple[str, int]


def used_in_window(state: State, window: str) -> int:
    usage = state.get(USAGE_KEY) or {}
    return int(usage.get("count", 0)) if usage.get("window") == window else 0


def _book(state: State, window: str, count: int) -> None:
    state[USAGE_KEY] = {"window": window, "count": count}


def _reserve(
    interval: float,
    max_wait: Optional[float],
    max_cooldown_wait: float,
    quota: Optional[Quota] = None,
) -> Callable[[State, float], Turn]:
    def change(state: State, now: float) -> Turn:
        used = 0
        if quota is not None:
            used = used_in_window(state, quota[0])
            if used >= quota[1]:
                return Turn(0.0, False, 0.0, True, used, True)
        cooling_until = float(state.get(COOLDOWN_KEY, 0.0))
        free = float(state.get("next", now))
        slot = max(now, free, cooling_until)
        left = max(cooling_until - now, 0.0)
        cooling = cooling_until > max(now, free)
        too_long = left > max_cooldown_wait or (max_wait is not None and slot - now > max_wait)
        if too_long:
            return Turn(slot - now, cooling, left, True, used)
        if interval > 0:
            state["next"] = slot + interval
        if quota is not None:
            used += 1
            _book(state, quota[0], used)
        return Turn(slot - now, cooling, left, False, used)

    return change


def _cool(seconds: float) -> Callable[[State, float], float]:
    def change(state: State, now: float) -> float:
        until = max(float(state.get(COOLDOWN_KEY, 0.0)), now + min(max(seconds, 0.0), MAX_COOLDOWN))
        state[COOLDOWN_KEY] = until
        return until - now

    return change


def _count(window: str) -> Callable[[State, float], int]:
    def change(state: State, now: float) -> int:
        used = used_in_window(state, window) + 1
        _book(state, window, used)
        return used

    return change


def _used_now(backend: "MemoryBackend", host: str, window: str) -> int:
    return backend.transact(host, lambda state, now: used_in_window(state, window))


def _cooldown_left(state: State, now: float) -> float:
    return max(float(state.get(COOLDOWN_KEY, 0.0)) - now, 0.0)


def _take_lease(token: str, limit: int, ttl: float) -> Callable[[State, float], bool]:
    def change(state: State, now: float) -> bool:
        leases = {t: until for t, until in dict(state.get(LEASES_KEY) or {}).items() if until > now}
        taken = len(leases) < limit
        if taken:
            leases[token] = now + ttl
        state[LEASES_KEY] = leases
        return taken

    return change


def _drop_lease(token: str) -> Callable[[State, float], None]:
    def change(state: State, _now: float) -> None:
        state[LEASES_KEY] = {
            t: until for t, until in dict(state.get(LEASES_KEY) or {}).items() if t != token
        }

    return change


# --- backends -------------------------------------------------------------------------------------


class MemoryBackend:
    """The default where nothing is shared: records in this process, under a lock."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._states: Dict[str, State] = {}

    def transact(self, host: str, change: Callable[[State, float], T]) -> T:
        with self._lock:
            return change(self._states.setdefault(host, {}), self._clock())

    def reserve(self, host: str, interval: float) -> float:
        return self.transact(host, _reserve(interval, None, float("inf"))).delay

    def read(self, host: str, view: Callable[[State, float], T]) -> T:
        """What `view` makes of a host's record, without creating one."""
        with self._lock:
            return view(dict(self._states.get(host, {})), self._clock())

    def hosts(self) -> List[str]:
        with self._lock:
            return sorted(self._states)

    def reset(self) -> None:
        with self._lock:
            self._states.clear()


class FileBackend:
    """Records shared by every process of this user on this machine: one small JSON file per
    host holds the wall-clock times of its next slot, its cooldown and its leases, updated under
    an OS file lock. A file written by an earlier version (the slot alone, as a number) is read
    as a record with that slot."""

    def __init__(self, directory: Path, clock: Callable[[], float] = time.time) -> None:
        self._directory = Path(directory)
        self._clock = clock
        self._thread_lock = threading.Lock()  # a file lock does not exclude threads of a process

    def transact(self, host: str, change: Callable[[State, float], T]) -> T:
        path = self._path(host)
        with self._thread_lock, _locked(path) as handle:
            handle.seek(0)
            state = _read_state(handle.read())
            result = change(state, self._clock())
            handle.seek(0)
            handle.truncate()
            handle.write(json.dumps(state))
            handle.flush()
        return result

    def reserve(self, host: str, interval: float) -> float:
        return self.transact(host, _reserve(interval, None, float("inf"))).delay

    def _path(self, host: str) -> Path:
        safe = "".join(c if c.isalnum() or c in ".-" else "_" for c in host)
        return self._directory / f"{safe}.slot"

    def read(self, host: str, view: Callable[[State, float], T]) -> T:
        """What `view` makes of a host's record. Nothing is written, and no file is made for a
        host that has none."""
        try:
            text = self._path(host).read_text()
        except OSError:
            text = ""
        return view(_read_state(text), self._clock())

    def hosts(self) -> List[str]:
        try:
            return sorted(p.stem for p in self._directory.glob("*.slot"))
        except OSError:
            return []


def _read_state(text: str) -> State:
    """A host's record from its file; an empty or damaged file is no earlier record."""
    text = text.strip()
    try:
        loaded = json.loads(text)
    except ValueError:
        return {}
    if isinstance(loaded, dict):
        return loaded
    if isinstance(loaded, (int, float)) and not isinstance(loaded, bool):
        return {"next": float(loaded)}  # the slot alone, as an earlier version wrote it
    return {}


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


# --- the throttle ---------------------------------------------------------------------------------


class Permit:
    """A turn to send one request to a host. For a host that allows only so many requests at once
    it holds a place until `release()` (or the end of a `with` block); a lease nobody releases
    (a crashed process) expires by itself."""

    def __init__(
        self, throttle: "HostThrottle", host: str, token: Optional[str], waited: float
    ) -> None:
        self._throttle = throttle
        self.host = host
        self.waited = waited  # seconds this caller waited for its turn
        self._token = token

    def release(self) -> None:
        token, self._token = self._token, None
        if token is not None:
            self._throttle._drop(self.host, token)

    def __enter__(self) -> "Permit":
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


class HostThrottle:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
        backend: Optional[ThrottleBackend] = None,
        wall: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._clock = clock
        self._wall = wall  # names the day or month an allowance is counted in
        self._sleep = sleep
        self._backend: ThrottleBackend = backend or MemoryBackend(clock)
        # What a backend that only reserves cannot keep: cooldowns and leases, per process.
        self._local = MemoryBackend(clock)
        self._announced: Dict[str, float] = {}
        self._usage_announced: Dict[str, str] = {}

    def use_backend(self, backend: ThrottleBackend) -> None:
        """Keeps the slots in `backend` from now on, for every client of this process."""
        self._backend = backend

    def _records(self) -> StateBackend:
        """Where cooldowns and leases are kept: the backend, when it keeps whole records."""
        if hasattr(self._backend, "transact"):
            return cast(StateBackend, self._backend)
        return self._local

    def wait(self, host: str, interval: float) -> float:
        """Blocks until a request to `host` may go out, keeping `interval` seconds between
        requests to it and waiting out a cooldown the host asked for. The first one goes at
        once. Returns the seconds it waited. Raises `RateLimited` for a cooldown too long to
        wait out (see `acquire`)."""
        if interval <= 0:
            return 0.0
        return self.acquire(host, interval).waited

    def acquire(
        self,
        host: str,
        interval: float,
        *,
        max_concurrent: Optional[int] = None,
        lease_ttl: float = 60.0,
        max_wait: Optional[float] = None,
        allowance: Optional[Allowance] = None,
    ) -> Permit:
        """Waits for this caller's turn at `host`: after the previous request by `interval`
        seconds, after any cooldown the host asked for, and (with `max_concurrent`) when fewer
        than that many requests are in flight. Returns a `Permit` to release when the request
        is over (it is a context manager).

        A cooldown longer than `MAX_COOLDOWN_WAIT` is not waited out, and neither is a turn
        further away than `max_wait` seconds (a call's deadline): `RateLimited` says how long
        the host needs, so that the caller can try again then. A wait over `NOTICE_AFTER`
        seconds raises a `ThrottleWarning` once.

        With an `allowance` the request is counted in the day or month it falls in; once the
        count has reached the limit `QuotaExhausted` says when it comes back, and nothing is
        sent. One notice says so when 80% of it is used (Issue #829)."""
        now = self._wall()
        quota = None if allowance is None else (allowance.window_id(now), allowance.limit)
        turn = self._turn(host, interval, max_wait, quota)
        if turn.spent and allowance is not None:
            raise self._spent(host, allowance, turn, now)
        if turn.refused:
            raise self._refusal(host, turn, max_wait)
        if allowance is not None:
            self._announce_usage(host, allowance, turn.used, now)
        self._pause(host, turn)
        token = None
        waited = max(turn.delay, 0.0)
        if max_concurrent:
            leasing = self._clock()
            token = self._lease(host, max_concurrent, lease_ttl, max_wait)
            waited += max(self._clock() - leasing, 0.0)
        return Permit(self, host, token, waited)

    def cool(self, host: str, seconds: float) -> None:
        """Records that `host` asked to be left alone for `seconds` (a 429 with `Retry-After`):
        every caller sharing the backend waits it out, or is refused if it is too long."""
        if seconds > 0:
            self._records().transact(host, _cool(seconds))

    def read(self, host: str, view: Callable[[State, float], T]) -> T:
        """What `view` makes of `host`'s record, without changing it (and, with the shared
        backend, without creating a file for a host nobody has asked)."""
        backend = self._backend
        if hasattr(backend, "read"):
            return cast(T, cast(Any, backend).read(host, view))
        return self._records().transact(host, view)

    def hosts(self) -> List[str]:
        """The hosts the backend holds a record for (none, for a backend that cannot say)."""
        backend = self._backend
        return list(cast(Any, backend).hosts()) if hasattr(backend, "hosts") else []

    def cooldown_left(self, host: str) -> float:
        """Seconds `host` still asks to be left alone (0 when it does not)."""
        return self._records().transact(host, _cooldown_left)

    def _turn(
        self, host: str, interval: float, max_wait: Optional[float], quota: Optional[Quota] = None
    ) -> Turn:
        backend = self._backend
        if hasattr(backend, "transact"):
            return cast(StateBackend, backend).transact(
                host, _reserve(interval, max_wait, MAX_COOLDOWN_WAIT, quota)
            )
        # A backend that only reserves: its slots, and what this process knows about the rest.
        if quota is not None and _used_now(self._local, host, quota[0]) >= quota[1]:
            return Turn(0.0, False, 0.0, True, quota[1], True)
        left = self._local.transact(host, _cooldown_left)
        if left > MAX_COOLDOWN_WAIT:
            return Turn(left, True, left, True)
        slot = backend.reserve(host, interval) if interval > 0 else 0.0
        used = 0
        if quota is not None:
            used = self._local.transact(host, _count(quota[0]))
        return Turn(max(slot, left), left > slot, left, False, used)

    def _spent(self, host: str, allowance: Allowance, turn: Turn, now: datetime) -> QuotaExhausted:
        resets_at = allowance.resets_at(now)
        return QuotaExhausted(
            f"{host} allows {allowance.describe()} and this machine has counted {turn.used:,}; "
            f"nothing more is sent until it comes back at {resets_at:%Y-%m-%d %H:%M} UTC.",
            resets_at=resets_at,
            retry_after=(resets_at - now).total_seconds(),
        )

    def _announce_usage(self, host: str, allowance: Allowance, used: int, now: datetime) -> None:
        window = allowance.window_id(now)
        if used < allowance.limit * ALLOWANCE_NOTICE or self._usage_announced.get(host) == window:
            return
        self._usage_announced[host] = window
        self._say(
            f"{used:,} of the {allowance.limit:,} requests a {allowance.window} that {host} "
            f"allows have been used ({used * 100 // allowance.limit}%); the count starts again "
            f"at {allowance.resets_at(now):%Y-%m-%d %H:%M} UTC."
        )

    def exhaust(self, host: str, allowance: Allowance) -> None:
        """Counts `allowance` as used up for the rest of its window: the provider said so (an
        HTTP 429 that means a spent allowance), whatever this machine had counted."""
        window = allowance.window_id(self._wall())
        self._records().transact(host, lambda state, now: _book(state, window, allowance.limit))

    def usage(self, host: str, allowance: Allowance) -> Usage:
        """What this machine has counted against `allowance` in the current window."""
        now = self._wall()
        window = allowance.window_id(now)
        used = self._records().transact(host, lambda state, _: used_in_window(state, window))
        return Usage(used, allowance.limit, allowance.resets_at(now))

    def _refusal(self, host: str, turn: Turn, max_wait: Optional[float]) -> RateLimited:
        if turn.cooldown_left > MAX_COOLDOWN_WAIT:
            return RateLimited(
                f"{host} asked to be left alone and {turn.cooldown_left:.0f} s of that remain; "
                "not waiting that long. Try again later.",
                retry_after=turn.cooldown_left,
            )
        return RateLimited(
            f"The next turn at {host} is {turn.delay:.0f} s away, more than the "
            f"{(max_wait or 0.0):.0f} s this call may wait.",
            retry_after=turn.delay,
        )

    def _pause(self, host: str, turn: Turn) -> None:
        if turn.delay <= 0:
            return
        self._announce(host, turn)
        (self._sleep or time.sleep)(turn.delay)

    def _announce(self, host: str, turn: Turn) -> None:
        now = self._clock()
        if turn.delay <= NOTICE_AFTER or self._announced.get(host, 0.0) > now:
            return
        self._announced[host] = now + turn.delay
        why = "it asked to be left alone" if turn.cooling else "its request limit is being kept"
        self._say(
            f"Waiting {turn.delay:.0f} s before the next request to {host}: {why}. "
            "Other requests to it wait too."
        )

    def _say(self, message: str) -> None:
        sink = default_notify()
        if sink is not None:  # the command line: one plain line on stderr
            sink(message)
        else:  # a library: a warning, which the application may turn into an exception
            warnings.warn(ThrottleWarning(message), stacklevel=5)

    def _lease(self, host: str, limit: int, ttl: float, max_wait: Optional[float]) -> str:
        token = uuid.uuid4().hex
        records = self._records()
        started = self._clock()
        while not records.transact(host, _take_lease(token, limit, ttl)):
            if max_wait is not None and self._clock() - started >= max_wait:
                raise RateLimited(
                    f"{host} already has {limit} request{'s' if limit != 1 else ''} in flight "
                    "and it allows no more at once.",
                    retry_after=None,
                )
            (self._sleep or time.sleep)(LEASE_POLL)
        return token

    def _drop(self, host: str, token: str) -> None:
        self._records().transact(host, _drop_lease(token))

    def reset(self) -> None:
        """Forgets every host (tests, so one test's requests do not pace the next)."""
        for backend in (self._backend, self._local):
            reset = getattr(backend, "reset", None)
            if reset is not None:
                reset()
        self._announced.clear()
        self._usage_announced.clear()


def host_of(url: str) -> str:
    return urlparse(url).netloc.lower() or url


_OFF = ("0", "false", "no", "off")
_ON = ("1", "true", "yes", "on")


def shared_backend_from_environment(
    directory: Optional[Path] = None,
) -> Optional[ThrottleBackend]:
    """A `FileBackend` under the per-user state directory, unless `ZOTERO_CLI_SHARED_THROTTLE` is
    0/false/no/off; None then (pacing stays per process). A directory that cannot be used keeps
    the per-process default, and says so only when the variable asked for sharing."""
    setting = os.environ.get(SHARED_THROTTLE_ENV, "").strip().lower()
    if setting in _OFF:
        return None
    try:
        if directory is None:
            from zotero_cli.core.config import default_storage_dir

            directory = default_storage_dir().expanduser() / "throttle"
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return FileBackend(directory)
    except OSError as error:
        log = logger.warning if setting in _ON else logger.debug
        log(
            "%s cannot be used (%s); pacing stays per process.",
            directory,
            error,
        )
        return None


HOST_THROTTLE = HostThrottle(backend=shared_backend_from_environment())
