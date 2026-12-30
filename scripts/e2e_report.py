#!/usr/bin/env python3
"""Run tests/e2e on this machine and report the result on the commit in GitHub (Issue #851).

A person runs it, against a sandbox library the suite may modify:

    ZOTERO_CLI_E2E=1 ZOTERO_CLI_E2E_LIBRARY_ID=<sandbox id> uv run python scripts/e2e_report.py

It posts the commit status `e2e/local` with `gh`: success only if every test ran and passed.
The status carries counts only; no library id, names or output leave the machine. Never run it
from a hook, a scheduled job or CI.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

REPO = Path(__file__).resolve().parents[1]
CONTEXT = "e2e/local"
OPT_IN = ("ZOTERO_CLI_E2E", "ZOTERO_CLI_E2E_LIBRARY_ID")


@dataclass(frozen=True)
class Counts:
    tests: int
    failed: int
    skipped: int

    @property
    def passed(self) -> int:
        return self.tests - self.failed - self.skipped

    @property
    def ran(self) -> bool:
        return self.tests > self.skipped

    @property
    def state(self) -> str:
        return "success" if self.ran and not self.failed and not self.skipped else "failure"

    @property
    def description(self) -> str:
        return f"{self.passed} passed, {self.failed} failed, {self.skipped} skipped"


def read_counts(report: Path) -> Counts:
    """Totals of a pytest JUnit XML report."""
    suites = list(ET.parse(report).getroot().iter("testsuite"))  # noqa: S314 - our own file

    def total(name: str) -> int:
        return sum(int(suite.get(name, "0")) for suite in suites)

    return Counts(total("tests"), total("failures") + total("errors"), total("skipped"))


def _output(*command: str) -> str:
    done = subprocess.run(command, cwd=REPO, capture_output=True, text=True, check=True)  # noqa: S603
    return done.stdout.strip()


def commit_to_report() -> str:
    """The commit the result will describe: the tree as committed, and known to GitHub."""
    if _output("git", "status", "--porcelain"):
        raise SystemExit("The working tree has changes: the result would not describe a commit.")
    sha = _output("git", "rev-parse", "HEAD")
    try:
        _output("gh", "api", f"repos/{{owner}}/{{repo}}/commits/{sha}", "--jq", ".sha")
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"GitHub does not have {sha[:9]}: push it first.") from exc
    return sha


def post_status(sha: str, counts: Counts) -> None:
    _output(
        "gh",
        "api",
        "--method",
        "POST",
        f"repos/{{owner}}/{{repo}}/statuses/{sha}",
        "-f",
        f"state={counts.state}",
        "-f",
        f"context={CONTEXT}",
        "-f",
        f"description={counts.description}",
    )


def run_suite(report: Path) -> None:
    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pytest", "tests/e2e", "-rfEs", f"--junitxml={report}"],
        cwd=REPO,
        check=False,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run tests/e2e and report it on the commit.")
    parser.add_argument("--dry-run", action="store_true", help="run, but post nothing")
    args = parser.parse_args(argv)

    if any(not os.environ.get(name) for name in OPT_IN):
        print(f"Set {' and '.join(OPT_IN)} (a sandbox library the suite may modify).")
        return 2
    sha = commit_to_report()
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "e2e.xml"
        run_suite(report)
        if not report.exists():
            print("The test run produced no report; nothing posted.")
            return 1
        counts = read_counts(report)
    if not counts.ran:
        print("No e2e test ran (see the skip reasons above); nothing posted.")
        return 1
    if commit_to_report() != sha:
        print("The checkout moved during the run; nothing posted.")
        return 1
    print(f"{sha[:9]} {CONTEXT}: {counts.state} ({counts.description})")
    if not args.dry_run:
        post_status(sha, counts)
    return 0 if counts.state == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
