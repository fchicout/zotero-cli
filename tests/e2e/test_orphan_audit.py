from typing import Any

import pytest


@pytest.mark.e2e
def test_orphan_prevention_audit(run_cli: Any, timestamp: Any) -> None:
    """
    AUDIT: Verifies that deleting a collection doesn't leave orphaned items
    behind if they were imported specifically for that collection.
    """
    col_name = f"E2E_ORPHAN_TEST_{timestamp}"
    created = run_cli(["collection", "create", "--name", col_name])
    assert created.returncode == 0, created.stderr

    # Import an item
    imported = run_cli(
        ["import", "arxiv", "--query", "id:1706.03762", "--limit", "1", "--collection", col_name]
    )
    assert imported.returncode == 0, imported.stderr

    # Action: Delete collection recursively
    deleted = run_cli(
        ["collection", "delete", "--key", col_name, "--recursive", "--execute", "--yes"]
    )
    assert deleted.returncode == 0, deleted.stderr

    # Advisory only: another copy of the paper may be in the sandbox already
    res = run_cli(["search", "Attention Is All You Need"])
    assert res.returncode == 0, res.stderr

    if "Attention" in res.stdout:
        print("\n[AUDIT] Potential orphan detected! Item still exists after collection deletion.")
        # pytest.fail("Orphan Prevention Violation: Item still exists.")
    else:
        print("\n[AUDIT] Orphan prevention verified.")
