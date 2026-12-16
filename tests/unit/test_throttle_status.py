"""Issue #830: where each host stands with the throttle, as data, as a command and as a tool."""

import json
from datetime import datetime, timezone

import pytest

from zotero_cli.core.utils.host_throttle import FileBackend, HostThrottle
from zotero_cli.core.utils.rate_policies import WINDOW_MONTH, Allowance
from zotero_cli.core.utils.throttle_status import (
    FLAT_COLUMNS,
    flatten,
    is_active,
    throttle_status,
)

CORE = "api.core.ac.uk"
ARXIV = "export.arxiv.org"


def _throttle(**kwargs) -> HostThrottle:
    return HostThrottle(sleep=lambda seconds: None, **kwargs)


def _row(rows, host):
    return next(r for r in rows if r["host"] == host)


def test_every_documented_source_has_a_row_and_a_quiet_one_is_idle() -> None:
    rows = throttle_status(_throttle())

    assert CORE in [r["host"] for r in rows]
    assert [r["host"] for r in rows] == sorted(r["host"] for r in rows)
    assert not any(is_active(r) for r in rows)
    assert throttle_status(_throttle(), only_active=True) == []


def test_a_cooling_host_says_for_how_long() -> None:
    throttle = _throttle()
    throttle.cool(ARXIV, 120)

    row = _row(throttle_status(throttle), ARXIV)

    assert 118 <= row["cooling_down_for"] <= 120
    assert is_active(row)
    assert [r["host"] for r in throttle_status(throttle, only_active=True)] == [ARXIV]


def test_a_request_in_flight_is_counted_and_its_cap_shown() -> None:
    throttle = _throttle()
    permit = throttle.acquire(ARXIV, 0, max_concurrent=1)

    row = _row(throttle_status(throttle), ARXIV)
    permit.release()

    assert row["in_flight"] == 1
    assert row["max_in_flight"] == 1
    assert _row(throttle_status(throttle), ARXIV)["in_flight"] == 0


def test_a_counted_allowance_shows_what_is_used_and_when_it_comes_back() -> None:
    throttle = _throttle()
    for _ in range(3):
        throttle.acquire(CORE, 0, allowance=Allowance(3000, WINDOW_MONTH))

    row = _row(throttle_status(throttle), CORE)

    assert row["allowance"]["used"] == 3
    assert row["allowance"]["limit"] == 3000
    assert row["allowance"]["window"] == "month"
    assert datetime.fromisoformat(row["allowance"]["resets_at"]) > datetime.now(timezone.utc)
    assert is_active(row)


def test_reading_the_status_creates_no_state(tmp_path) -> None:
    throttle = _throttle(backend=FileBackend(tmp_path))

    throttle_status(throttle)

    assert list(tmp_path.iterdir()) == []


def test_a_host_the_state_knows_but_the_table_does_not_is_listed(tmp_path) -> None:
    throttle = _throttle(backend=FileBackend(tmp_path))
    throttle.cool("other.example.org", 60)

    rows = throttle_status(throttle, only_active=True)

    assert [r["host"] for r in rows] == ["other.example.org"]


def test_two_throttles_sharing_a_directory_see_the_same_state(tmp_path) -> None:
    writer = _throttle(backend=FileBackend(tmp_path))
    reader = _throttle(backend=FileBackend(tmp_path))
    writer.cool(ARXIV, 90)

    assert _row(throttle_status(reader), ARXIV)["cooling_down_for"] > 80


def test_a_flat_row_has_the_documented_columns() -> None:
    rows = throttle_status(_throttle())

    assert set(flatten(_row(rows, CORE))) == set(FLAT_COLUMNS)
    assert flatten(_row(rows, CORE))["allowance_limit"] == 3000
    assert flatten(_row(rows, ARXIV))["allowance_limit"] == ""


def test_only_the_hosts_asked_for_are_read() -> None:
    rows = throttle_status(_throttle(), hosts=[ARXIV])

    assert [r["host"] for r in rows] == [ARXIV]


def test_the_command_prints_json_and_the_quiet_message(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from zotero_cli.cli.commands.system_cmd import SystemCommand

    command = SystemCommand()
    command._handle_throttle(argparse.Namespace(all=False, format="table"))
    assert "Nothing is being held back" in capsys.readouterr().out

    command._handle_throttle(argparse.Namespace(all=True, format="json"))
    assert CORE in [r["host"] for r in json.loads(capsys.readouterr().out)]

    command._handle_throttle(argparse.Namespace(all=False, format="ndjson"))
    assert capsys.readouterr().out == ""


def test_the_command_shows_a_cooling_host_in_the_table(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    from zotero_cli.cli.commands.system_cmd import SystemCommand
    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE

    HOST_THROTTLE.cool(ARXIV, 100)
    HOST_THROTTLE.acquire(CORE, 0, allowance=Allowance(3000, WINDOW_MONTH))

    SystemCommand()._handle_throttle(argparse.Namespace(all=False, format="table"))

    out = capsys.readouterr().out
    assert ARXIV in out
    assert "1 / 3,000 a month" in out
