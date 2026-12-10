"""Issue #784: `fetch_pdfs` and the results that `item pdf fetch` reports, as library calls."""

from pathlib import Path
from typing import Optional
from unittest.mock import create_autospec

import pytest

from zotero_cli.core.interfaces import AttachmentRepository, ItemRepository, PDFResolver
from zotero_cli.core.models import Job
from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.core.services.pdf_fetch_result import ATTACHED, FAILED, PENDING, pdf_fetch_result
from zotero_cli.core.services.pdf_finder_service import PDFFinderService
from zotero_cli.core.zotero_item import ZoteroItem
from zotero_cli.infra.sqlite_job_repo import SqliteJobRepository


class _Resolver(PDFResolver):
    """Finds a PDF for the keys in `has_pdf`, nothing for the others."""

    def __init__(self, directory: Path, has_pdf):
        self.directory, self.has_pdf = directory, set(has_pdf)

    async def resolve(self, item: ZoteroItem) -> Optional[Path]:
        if item.key not in self.has_pdf:
            return None
        path = self.directory / f"{item.key}.pdf"
        path.write_bytes(b"%PDF-1.4 test")
        return path


@pytest.fixture
def make_service(tmp_path):
    def build(has_pdf=()):
        queue = JobQueueService(SqliteJobRepository(str(tmp_path / "jobs.sqlite")))
        items = create_autospec(ItemRepository, instance=True)
        items.get_item.side_effect = lambda key: ZoteroItem(
            key=key, version=1, item_type="journalArticle"
        )
        uploads = create_autospec(AttachmentRepository, instance=True)
        uploads.upload_attachment.return_value = True
        service = PDFFinderService(queue, items, uploads, [_Resolver(tmp_path, has_pdf)])
        return service, queue, uploads

    return build


@pytest.mark.anyio
async def test_fetch_pdfs_returns_one_result_per_key_in_order(make_service):
    service, _, uploads = make_service(has_pdf=["AAAA"])

    results = await service.fetch_pdfs(["AAAA", "BBBB"])

    assert [(r.key, r.status) for r in results] == [("AAAA", ATTACHED), ("BBBB", FAILED)]
    assert [c.args[0] for c in uploads.upload_attachment.call_args_list] == ["AAAA"]


@pytest.mark.anyio
async def test_a_failed_search_is_a_result_with_a_reason_not_an_exception(make_service):
    service, _, _ = make_service()

    [result] = await service.fetch_pdfs(["BBBB"])

    assert result.status == FAILED
    assert "No PDF found" in result.detail
    assert result.attached is False


@pytest.mark.anyio
async def test_duplicate_keys_are_searched_once(make_service):
    service, queue, _ = make_service(has_pdf=["AAAA"])

    results = await service.fetch_pdfs(["AAAA", "AAAA"])

    assert len(results) == 1
    assert len(queue.list_jobs()) == 1


def test_results_serialize_for_a_program_or_a_tool():
    job = Job("K1", "fetch_pdf", {"result": {"method": "ArXivResolver"}}, id=7, status="COMPLETED")

    assert pdf_fetch_result("K1", 7, job).to_dict() == {
        "key": "K1",
        "job_id": 7,
        "status": "ATTACHED",
        "detail": "via ArXivResolver",
        "will_retry": False,
    }


@pytest.mark.parametrize(
    ("job", "status", "detail", "retry"),
    [
        (None, FAILED, "the job is gone from the queue", False),
        (Job("K", "t", {}, status="PENDING"), PENDING, "not processed in this run", False),
        (
            Job("K", "t", {}, status="RETRY", last_error="Errors: A: 403\nB: x"),
            FAILED,
            "A: 403 B: x",
            True,
        ),
        (Job("K", "t", {}, status="FAILED", last_error=None), FAILED, "unknown error", False),
        (
            Job("K", "t", {}, status="FAILED", last_error="x" * 500),
            FAILED,
            "x" * 197 + "...",
            False,
        ),
    ],
)
def test_every_job_state_has_a_result(job, status, detail, retry):
    result = pdf_fetch_result("K", 1, job)

    assert (result.status, result.detail, result.will_retry) == (status, detail, retry)
