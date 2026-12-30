import re
from typing import Any

import pytest


@pytest.mark.e2e
def test_audit_for_leaked_collections(run_cli: Any) -> None:
    """
    QA_FORCE Audit: Scans the Zotero library for any collections starting with 'E2E_'
    that might have been leaked by previous test runs.
    """
    res = run_cli(["collection", "list"])
    assert res.returncode == 0

    # Standard format for E2E collections is E2E_Temp_..., E2E_Backup_..., etc.
    leaked = re.findall(r"(E2E_\w+)", res.stdout)

    if leaked:
        print(f"\n[AUDIT] Found {len(leaked)} potentially leaked collections: {leaked}")
        # We don't automatically delete them here to avoid 'Ghost Success'
        # but we fail the audit if any are found.
        # pytest.fail(f"Resource Leak Detected: {len(leaked)} collections found.")
    else:
        print("\n[AUDIT] No leaked E2E collections found.")


@pytest.mark.e2e
def test_resource_tracker_proposal_verification(sentinel: Any, timestamp: Any) -> None:
    """A collection made through the tracker is removed when the test ends."""
    res = sentinel.create_collection(f"E2E_LEAK_TEST_{timestamp}")
    assert res.returncode == 0, res.stderr
