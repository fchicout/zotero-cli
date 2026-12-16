"""What is done to one host's throttle record, and what a record is (Issue #834).

A record is a plain dict a backend can store as JSON: `next` (when the host's next slot is free),
`cooldown`, `leases` and `usage`. These are the pure operations on it: no clock, no storage. They
live apart so that every backend (memory, file, SQLite) can use them without importing the
throttle that uses the backends."""

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple, TypeVar

# What a backend keeps for one host: a plain dict that any store can write as JSON.
State = Dict[str, Any]

# Where a host's record keeps its cool-down time and its places in flight.
COOLDOWN_KEY = "cooldown"
LEASES_KEY = "leases"
USAGE_KEY = "usage"  # the requests counted against an allowance, and in which window
T = TypeVar("T")


@dataclass(frozen=True)
class Turn:
    """What reserving a place in a host's queue came to."""

    delay: float  # seconds until the slot starts
    cooling: bool  # the host asked to be left alone, and that decided the delay
    cooldown_left: float  # seconds the cooldown still has to run (0 when none)
    refused: bool  # the slot was not reserved: it would be further away than may be waited
    used: int = 0  # requests counted in the allowance window, this one included
    spent: bool = False  # refused because the allowance of the window is used up (Issue #829)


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
