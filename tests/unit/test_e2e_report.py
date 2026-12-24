"""The local e2e runner reports only what it really ran (Issue #851)."""

import subprocess
from pathlib import Path
from typing import List

import pytest

from scripts import e2e_report
from scripts.e2e_report import Counts

SHA = "a" * 40


@pytest.fixture
def opted_in(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in e2e_report.OPT_IN:
        monkeypatch.setenv(name, "1")


def _fake_run(
    monkeypatch: pytest.MonkeyPatch, tests: int, failed: int, skipped: int
) -> List[Counts]:
    posted: List[Counts] = []

    def suite(report: Path) -> None:
        report.write_text(
            f'<testsuites><testsuite tests="{tests}" failures="{failed}" errors="0" '
            f'skipped="{skipped}"/></testsuites>',
            encoding="utf-8",
        )

    monkeypatch.setattr(e2e_report, "commit_to_report", lambda: SHA)
    monkeypatch.setattr(e2e_report, "run_suite", suite)
    monkeypatch.setattr(e2e_report, "post_status", lambda sha, counts: posted.append(counts))
    return posted


@pytest.mark.parametrize(
    ("failed", "skipped", "state", "code"),
    [(0, 0, "success", 0), (1, 0, "failure", 1), (0, 1, "failure", 1)],
)
def test_success_needs_every_test_to_run_and_pass(
    monkeypatch: pytest.MonkeyPatch,
    opted_in: None,
    failed: int,
    skipped: int,
    state: str,
    code: int,
) -> None:
    posted = _fake_run(monkeypatch, 5, failed, skipped)

    assert e2e_report.main([]) == code
    assert [c.state for c in posted] == [state]


def test_nothing_is_posted_when_no_test_ran(
    monkeypatch: pytest.MonkeyPatch, opted_in: None
) -> None:
    posted = _fake_run(monkeypatch, 5, 0, 5)

    assert e2e_report.main([]) == 1
    assert posted == []


def test_a_dry_run_posts_nothing(monkeypatch: pytest.MonkeyPatch, opted_in: None) -> None:
    posted = _fake_run(monkeypatch, 5, 0, 0)

    assert e2e_report.main(["--dry-run"]) == 0
    assert posted == []


def test_without_the_opt_in_nothing_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in e2e_report.OPT_IN:
        monkeypatch.delenv(name, raising=False)
    posted = _fake_run(monkeypatch, 5, 0, 0)

    assert e2e_report.main([]) == 2
    assert posted == []


def test_a_changed_tree_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(e2e_report, "_output", lambda *command: " M file")

    with pytest.raises(SystemExit, match="working tree"):
        e2e_report.commit_to_report()


def test_an_unpushed_commit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    def output(*command: str) -> str:
        if command[0] == "gh":
            raise subprocess.CalledProcessError(1, command)
        return "" if command[1] == "status" else SHA

    monkeypatch.setattr(e2e_report, "_output", output)

    with pytest.raises(SystemExit, match="push it first"):
        e2e_report.commit_to_report()
