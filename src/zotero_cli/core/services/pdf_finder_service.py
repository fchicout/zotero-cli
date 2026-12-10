import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from zotero_cli.core.interfaces import AttachmentRepository, ItemRepository, PDFResolver
from zotero_cli.core.models import Job
from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.core.services.pdf_fetch_result import (
    ATTACHED,
    FAILED,
    PENDING,
    PdfFetchResult,
    pdf_fetch_result,
)
from zotero_cli.core.utils.url_safety import looks_like_pdf

__all__ = [
    "ATTACHED",
    "FAILED",
    "PENDING",
    "PDFFinderService",
    "PdfFetchResult",
    "pdf_fetch_result",
]

logger = logging.getLogger(__name__)


def _file_looks_like_pdf(path: Any) -> bool:
    try:
        with open(path, "rb") as f:
            return looks_like_pdf(f.read(1024))
    except OSError:
        return False


class PDFFinderService:
    """
    Orchestrates the discovery and attachment of PDFs using a chain of resolvers.
    Integrates with JobQueue for persistent, traceable background processing.
    """

    def __init__(
        self,
        job_queue: JobQueueService,
        item_repo: ItemRepository,
        attachment_repo: AttachmentRepository,
        resolvers: List[PDFResolver],
    ):
        self.job_queue = job_queue
        self.item_repo = item_repo
        self.attachment_repo = attachment_repo
        self.resolvers = resolvers

    def enqueue_find_pdf(self, item_key: str) -> int:
        """
        Enqueues a job to find and attach a PDF for the given item.
        """
        return self.job_queue.enqueue(item_key, "fetch_pdf", {})

    def outcomes(self, jobs: Dict[str, int]) -> List[PdfFetchResult]:
        """The results of the jobs of items (item key -> job ID) once they have run."""
        return [
            pdf_fetch_result(key, job_id, self.job_queue.get_job(job_id))
            for key, job_id in jobs.items()
        ]

    async def fetch_pdfs(self, keys: Sequence[str]) -> List[PdfFetchResult]:
        """Looks for a PDF for each item and attaches what it finds: one result per key,
        in order. Nothing is printed; a failed item has a reason, not an exception."""
        jobs = {key: self.enqueue_find_pdf(key) for key in dict.fromkeys(keys)}
        await self.process_jobs()
        return self.outcomes(jobs)

    async def process_jobs(self, count: Optional[int] = None) -> None:
        """
        Processes pending fetch_pdf jobs.
        """
        processed = 0
        while True:
            if count is not None and processed >= count:
                break

            job = self.job_queue.pop_next_job("fetch_pdf")
            if not job:
                break

            await self._process_job(job)
            processed += 1

    async def _process_job(self, job: Job) -> None:
        item_key = job.item_key
        job_id = job.id
        # internal invariant, not user input
        assert job_id is not None, "Job ID must not be None for processing"  # nosec B101

        logger.info(f"Worker: Processing job {job_id} for item {item_key}")

        item = self.item_repo.get_item(item_key)
        if not item:
            self.job_queue.fail_job(job_id, f"Item {item_key} not found", retry=False)
            return

        # Resolver Chain Execution
        pdf_path: Optional[Path] = None
        method_used: Optional[str] = None
        errors: List[str] = []

        from zotero_cli.core.interfaces import ResolutionError

        for resolver in self.resolvers:
            resolver_name = resolver.__class__.__name__
            try:
                logger.debug(f"Trying resolver {resolver_name} for {item_key}")
                pdf_path = await resolver.resolve(item)
                if pdf_path:
                    method_used = resolver_name
                    break
            except ResolutionError as e:
                error_msg = f"{resolver_name}: {str(e)}"
                logger.warning(f"Resolver failed for {item_key}: {error_msg}")
                errors.append(error_msg)
            except Exception as e:
                error_msg = f"{resolver_name}: Unexpected error: {str(e)}"
                logger.error(f"Resolver crashed for {item_key}: {error_msg}")
                errors.append(error_msg)

        if pdf_path and not _file_looks_like_pdf(pdf_path):
            # Last check before anything reaches the library, whichever
            # resolver produced the file.
            logger.warning(f"{method_used} returned a file without a PDF signature for {item_key}")
            errors.append(f"{method_used}: downloaded file is not a PDF")
            Path(pdf_path).unlink(missing_ok=True)
            pdf_path = None

        if pdf_path:
            try:
                logger.info(f"Success! PDF found via {method_used}. Uploading to Zotero...")
                success = self.attachment_repo.upload_attachment(
                    item_key, str(pdf_path), mime_type="application/pdf"
                )
                if success:
                    self.job_queue.complete_job(
                        job_id, {"method": method_used, "path": str(pdf_path)}
                    )
                else:
                    self.job_queue.fail_job(job_id, "Zotero attachment upload failed")
            finally:
                # Cleanup
                if pdf_path.exists():
                    pdf_path.unlink()
        else:
            if errors:
                summary = " | ".join(errors)
                logger.info(f"Failed: Resolver errors for {item_key}: {summary}")
                self.job_queue.fail_job(job_id, f"Errors: {summary}", retry=True)
            else:
                logger.info(f"Failed: No PDF found by any resolver for {item_key}")
                self.job_queue.fail_job(
                    job_id, "No PDF found (All resolvers returned None)", retry=True
                )
