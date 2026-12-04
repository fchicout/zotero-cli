"""Issue #729: `item pdf fetch` reports what happened, and its retries wait."""

import argparse
import asyncio

import pytest

from zotero_cli.cli.commands.pdf_fetch_report import report_pdf_fetch
from zotero_cli.core.exceptions import PartialFailure, ZoteroCliError
from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.core.utils.terminal_safety import SafeConsole
from zotero_cli.infra.sqlite_job_repo import SqliteJobRepository


@pytest.fixture
def queue(tmp_path):
    return JobQueueService(SqliteJobRepository(str(tmp_path / "jobs.sqlite")))


def _run(queue, outcomes):
    """Enqueues one job per item and finishes it: a resolver name attaches, else the error."""
    jobs = {}
    for key, (ok, text) in outcomes.items():
        jobs[key] = queue.enqueue(key, "fetch_pdf", {})
        if ok:
            queue.complete_job(jobs[key], {"method": text})
        else:
            queue.fail_job(jobs[key], f"Errors: {text}")
    return jobs


def test_all_attached(queue, capsys):
    jobs = _run(queue, {"AAAA": (True, "ArXivResolver"), "BBBB": (True, "UnpaywallResolver")})

    report_pdf_fetch(SafeConsole(), queue, jobs)

    out = capsys.readouterr().out
    assert "AAAA  ATTACHED  via ArXivResolver" in out
    assert "Attached 2 of 2." in out
    assert "stay queued" not in out


def test_some_attached_is_a_partial_failure(queue, capsys):
    jobs = _run(
        queue, {"AAAA": (True, "ArXivResolver"), "BBBB": (False, "UnpaywallResolver: 403\nmore")}
    )

    console = SafeConsole()
    with pytest.raises(PartialFailure, match="1 of 2 item.*system jobs list") as raised:
        report_pdf_fetch(console, queue, jobs)

    assert raised.value.exit_code == 7
    out = capsys.readouterr().out
    assert "BBBB  FAILED  UnpaywallResolver: 403 more" in out
    assert "Attached 1 of 2." in out
    assert "system jobs run --type fetch_pdf" in out


def test_none_attached_exits_1(queue, capsys):
    jobs = _run(queue, {"AAAA": (False, "x" * 500)})

    console = SafeConsole()
    with pytest.raises(ZoteroCliError) as raised:
        report_pdf_fetch(console, queue, jobs)

    assert raised.value.exit_code == 1
    assert "x" * 197 + "..." in capsys.readouterr().out


def test_unprocessed_and_missing_jobs_are_not_successes(queue, capsys):
    jobs = {"AAAA": queue.enqueue("AAAA", "fetch_pdf", {}), "BBBB": 999}

    console = SafeConsole()
    with pytest.raises(ZoteroCliError):
        report_pdf_fetch(console, queue, jobs)

    out = capsys.readouterr().out
    assert "AAAA  PENDING" in out
    assert "BBBB  FAILED  the job is gone" in out


@pytest.mark.parametrize("zone", ["Etc/GMT+3", "Etc/GMT-3", "UTC"])
def test_a_failed_job_is_not_due_at_once_in_any_timezone(queue, monkeypatch, zone):
    import time

    if not hasattr(time, "tzset"):
        pytest.skip("the local timezone can't be changed on this platform")
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        job_id = queue.enqueue("AAAA", "fetch_pdf", {})
        assert queue.pop_next_job("fetch_pdf") is not None
        queue.fail_job(job_id, "403")

        assert queue.pop_next_job("fetch_pdf") is None
    finally:
        monkeypatch.undo()
        time.tzset()


def test_a_collection_queues_references_only(monkeypatch, capsys):
    from zotero_cli.cli.commands import item_cmd
    from zotero_cli.core.zotero_item import ZoteroItem

    items = [
        ZoteroItem.from_raw_zotero_item({"key": key, "data": {"itemType": kind}})
        for key, kind in (("PAPER", "journalArticle"), ("FILE", "attachment"), ("NOTE", "note"))
    ]
    queued = []

    class Gateway:
        def get_collection_id_by_name(self, name):
            return "COL"

        def get_items_in_collection(self, collection_id, top_only=False):
            assert top_only
            return iter(items)

    class Finder:
        job_queue = None

        def enqueue_find_pdf(self, key):
            queued.append(key)
            return 1

        async def process_jobs(self):
            await asyncio.sleep(0)

    factory = item_cmd.GatewayFactory
    monkeypatch.setattr(factory, "get_zotero_gateway", lambda **kwargs: Gateway())
    monkeypatch.setattr(factory, "get_pdf_finder_service", lambda **kwargs: Finder())
    monkeypatch.setattr(item_cmd, "report_pdf_fetch", lambda *args: None)

    item_cmd.ItemCommand()._handle_pdf_ops(
        argparse.Namespace(
            pdf_verb="fetch", key=None, collection="c", file=None, details=False, user=False
        )
    )

    assert queued == ["PAPER"]
