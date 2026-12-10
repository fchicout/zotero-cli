"""What `item pdf fetch` says and how it exits once its jobs have run (Issue #729)."""

from typing import Dict

from zotero_cli.core.exceptions import PartialFailure, ZoteroCliError
from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.core.services.pdf_fetch_result import pdf_fetch_result
from zotero_cli.core.utils.terminal_safety import SafeConsole as Console
from zotero_cli.core.utils.terminal_safety import safe_markup


def report_pdf_fetch(console: Console, queue: JobQueueService, jobs: Dict[str, int]) -> None:
    """One line per item (`jobs` maps item key to job ID) and a summary. Raises when
    an item got no PDF: PartialFailure (exit 7) if others did, else exit 1."""
    attached = 0
    will_retry = False
    for key, job_id in jobs.items():
        result = pdf_fetch_result(key, job_id, queue.get_job(job_id))
        attached += result.attached
        will_retry = will_retry or result.will_retry
        line = f"{key}  {result.status}  {result.detail}"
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
