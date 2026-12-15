"""Where each host stands with the request throttle, as data (Issue #830): is it being left
alone, how many requests are in flight, how much of its allowance is used.

This is what `zotero-cli system throttle` prints, what the `throttle_status` MCP tool returns, and
what a program that uses the library calls to decide whether to start a job now. It reads the
shared state and changes nothing."""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from zotero_cli.core.utils.host_throttle import (
    COOLDOWN_KEY,
    HOST_THROTTLE,
    LEASES_KEY,
    HostThrottle,
    State,
    used_in_window,
)
from zotero_cli.core.utils.rate_policies import POLICIES, RatePolicy, policy_for

Record = Dict[str, Any]


def _view(policy: RatePolicy, wall: datetime) -> Any:
    def view(state: State, now: float) -> Record:
        left = max(float(state.get(COOLDOWN_KEY, 0.0)) - now, 0.0)
        leases = dict(state.get(LEASES_KEY) or {})
        row: Record = {
            "host": policy.host,
            "seconds_between_requests": policy.interval,
            "cooling_down_for": round(left, 1),
            "in_flight": sum(1 for until in leases.values() if until > now),
            "max_in_flight": policy.max_concurrent,
            "allowance": None,
        }
        allowance = policy.allowance
        if allowance is not None:
            window = allowance.window_id(wall)
            used = used_in_window(state, window)
            row["allowance"] = {
                "limit": allowance.limit,
                "window": allowance.window,
                "used": used,
                "resets_at": allowance.resets_at(wall).isoformat(),
            }
        return row

    return view


def is_active(row: Record) -> bool:
    """True when something is going on with the host: it is being left alone, a request is in
    flight, or part of its allowance is counted."""
    allowance = row["allowance"]
    return bool(row["cooling_down_for"] or row["in_flight"] or (allowance and allowance["used"]))


def throttle_status(
    throttle: Optional[HostThrottle] = None,
    hosts: Optional[List[str]] = None,
    only_active: bool = False,
) -> List[Record]:
    """One row per host: the documented providers, and any other host the shared state holds a
    record for (or only `hosts`, when given). With `only_active`, only those where something is
    going on. Sorted by host."""
    throttle = throttle or HOST_THROTTLE
    wall = datetime.now(timezone.utc)
    names = sorted(set(hosts) if hosts else set(POLICIES) | set(throttle.hosts()))
    rows = [throttle.read(name, _view(policy_for(name), wall)) for name in names]
    return [row for row in rows if is_active(row)] if only_active else rows


FLAT_COLUMNS = (
    "host",
    "seconds_between_requests",
    "cooling_down_for",
    "in_flight",
    "max_in_flight",
    "allowance_used",
    "allowance_limit",
    "allowance_window",
    "allowance_resets_at",
)


def flatten(row: Record) -> Record:
    """A row as one flat record, for a table or a CSV."""
    allowance = row["allowance"] or {}
    return {
        "host": row["host"],
        "seconds_between_requests": row["seconds_between_requests"],
        "cooling_down_for": row["cooling_down_for"],
        "in_flight": row["in_flight"],
        "max_in_flight": row["max_in_flight"] or "",
        "allowance_used": allowance.get("used", ""),
        "allowance_limit": allowance.get("limit", ""),
        "allowance_window": allowance.get("window", ""),
        "allowance_resets_at": allowance.get("resets_at", ""),
    }
