"""What `item pdf fetch` says and how it exits once its jobs have run (Issue #729)."""

from typing import Dict, Optional

from zotero_cli.core.exceptions import PartialFailure, ZoteroCliError
from zotero_cli.core.models import Job
from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.core.utils.terminal_safety import SafeConsole as Console
from zotero_cli.core.utils.terminal_safety import safe_markup

_REASON_LENGTH = 200
_ATTACHED = "ATTACHED"
_FAILED = "FAILED"
_RETRY = "RETRY"


def report_pdf_fetch(console: Console, queue: JobQueueService, jobs: Dict[str, int]) -> None:
    """One line per item (`jobs` maps item key to job ID) and a summary. Raises when
    an item got no PDF: PartialFailure (exit 7) if others did, else exit 1."""
    attached = 0
    will_retry = False
    for key, job_id in jobs.items():
        job = queue.get_job(job_id)
        status, detail = _outcome(job)
        attached += status == _ATTACHED
        will_retry = will_retry or (job is not None and job.status == _RETRY)
        line = f"{key}  {status}  {detail}"
        console.print(safe_markup(line), soft_wrap=True)

    missing = len(jobs) - attached
    console.print(f"\nAttached {safe_markup(attached)} of {len(jobs)}.")
    if not missing:
        return
    if will_retry:
        console.print(
            "Failed jobs stay queued: `zotero-cli system jobs run --type fetch_pdf` retries "
            "those that are due.",
            soft_wrap=True,
        )
    message = f"{missing} of {len(jobs)} item(s) got no PDF (see: zotero-cli system jobs list)."
    if attached:
        raise PartialFailure(message)
    raise ZoteroCliError(message)


def _outcome(job: Optional[Job]) -> tuple[str, str]:
    if job is None:
        return _FAILED, "the job is gone from the queue"
    if job.status == "COMPLETED":
        method = job.payload.get("result", {}).get("method")
        return _ATTACHED, f"via {method}" if method else ""
    if job.status not in (_RETRY, _FAILED):
        return "PENDING", "not processed in this run"
    reason = " ".join((job.last_error or "unknown error").removeprefix("Errors: ").split())
    if len(reason) > _REASON_LENGTH:
        reason = reason[: _REASON_LENGTH - 3] + "..."
    return _FAILED, reason
