"""The outcome of one item's PDF search, read back from its job (Issue #784). Kept apart from
the finder service so the command line can use it without importing the HTTP stack."""

from dataclasses import dataclass
from typing import Any, Dict, Optional

from zotero_cli.core.models import Job

ATTACHED = "ATTACHED"
FAILED = "FAILED"
PENDING = "PENDING"
_REASON_LENGTH = 200


@dataclass(frozen=True)
class PdfFetchResult:
    """What became of one item's PDF search (Issue #784: this used to live in the CLI)."""

    key: str
    job_id: int
    status: str  # ATTACHED | FAILED | PENDING (not processed in this run)
    detail: str  # the resolver that attached it, or why it failed
    will_retry: bool = False  # a failed job that stays queued for another try

    @property
    def attached(self) -> bool:
        return self.status == ATTACHED

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "job_id": self.job_id,
            "status": self.status,
            "detail": self.detail,
            "will_retry": self.will_retry,
        }


def pdf_fetch_result(key: str, job_id: int, job: Optional[Job]) -> PdfFetchResult:
    """The outcome of a `fetch_pdf` job, read back after it ran."""
    if job is None:
        return PdfFetchResult(key, job_id, FAILED, "the job is gone from the queue")
    if job.status == "COMPLETED":
        method = job.payload.get("result", {}).get("method")
        return PdfFetchResult(key, job_id, ATTACHED, f"via {method}" if method else "")
    if job.status not in ("RETRY", "FAILED"):
        return PdfFetchResult(key, job_id, PENDING, "not processed in this run")
    reason = " ".join((job.last_error or "unknown error").removeprefix("Errors: ").split())
    if len(reason) > _REASON_LENGTH:
        reason = reason[: _REASON_LENGTH - 3] + "..."
    return PdfFetchResult(key, job_id, FAILED, reason, will_retry=job.status == "RETRY")
