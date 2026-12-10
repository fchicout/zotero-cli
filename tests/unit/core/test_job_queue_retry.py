"""Issue #784: retrying a job is a library call."""

import pytest

from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.infra.sqlite_job_repo import SqliteJobRepository


@pytest.fixture
def queue(tmp_path):
    return JobQueueService(SqliteJobRepository(str(tmp_path / "jobs.sqlite")))


def test_retry_job_makes_a_failed_job_due_again(queue):
    job_id = queue.enqueue("K1", "fetch_pdf", {})
    queue.pop_next_job("fetch_pdf")
    queue.fail_job(job_id, "403")
    failed = queue.get_job(job_id)
    assert (failed.status, failed.attempts) == ("RETRY", 1)
    assert failed.next_retry_at is not None

    assert queue.retry_job(job_id) is True

    again = queue.get_job(job_id)
    assert (again.status, again.attempts, again.next_retry_at) == ("PENDING", 0, None)
    assert queue.pop_next_job("fetch_pdf") is not None


def test_retry_job_of_a_missing_job_is_false(queue):
    assert queue.retry_job(999) is False
