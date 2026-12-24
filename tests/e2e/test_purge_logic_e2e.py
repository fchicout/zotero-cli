import time
from typing import Any

import pytest

from zotero_cli.core.services.purge_service import PurgeService
from zotero_cli.infra.factory import GatewayFactory


@pytest.fixture
def purge_service() -> Any:
    # Uses real gateway but we'll use a specific test collection
    gateway = GatewayFactory.get_zotero_gateway()
    return PurgeService(gateway)


# The newest arXiv submission when this was written (2026-12-23): cs.AI, "Busy Agents Act Like
# Humans". The test imports it, so it has an item of its own even in an empty sandbox library.
SEED_ARXIV_ID = "2612.39769"


@pytest.mark.e2e
def test_purge_logic_integration_e2e(
    purge_service: Any, run_cli: Any, temp_collection: Any
) -> None:
    """
    High-fidelity verification of PurgeService logic against real gateway structure.
    We test dry_run=True to avoid unintended side effects in the real library
    during this verification phase, while still hitting the full gateway stack.
    """
    res = run_cli(
        ["import", "arxiv", "--query", f"id:{SEED_ARXIV_ID}", "--limit", "1"]
        + ["--collection", temp_collection]
    )
    assert res.returncode == 0, res.stderr
    assert "Imported 1 items" in res.stdout

    # 1. Test Attachment Discovery (Dry Run), only on the item imported above
    gateway = purge_service.gateway
    collection_key = gateway.get_collection_id_by_name(temp_collection)
    assert collection_key, f"collection {temp_collection} not found"
    items: list[Any] = []
    for _ in range(10):
        items = list(gateway.get_items_in_collection(collection_key))
        if items:
            break
        time.sleep(2)
    assert items, "the imported paper did not appear in its collection"

    keys = [item.key for item in items]

    # Verify discovery logic doesn't crash with real data
    # SAFETY: Explicitly passing dry_run=True
    stats = purge_service.purge_attachments(keys, dry_run=True)
    assert "skipped" in stats
    assert stats["deleted"] == 0, "SAFETY VETO: E2E test attempted a real deletion!"
    assert stats["errors"] == 0

    # 2. Test Note Discovery (Dry Run)
    stats_notes = purge_service.purge_notes(keys, dry_run=True)
    assert "skipped" in stats_notes
    assert stats_notes["deleted"] == 0, "SAFETY VETO: E2E test attempted a real deletion!"
    assert stats_notes["errors"] == 0

    # 3. Test Tag Discovery (Dry Run)
    stats_tags = purge_service.purge_tags(keys, dry_run=True)
    assert "skipped" in stats_tags
    assert stats_tags["deleted"] == 0, "SAFETY VETO: E2E test attempted a real deletion!"
    assert stats_tags["errors"] == 0


@pytest.mark.e2e
def test_purge_offline_veto_e2e(purge_service: Any) -> None:
    """Verify that the Offline Veto is enforced even in E2E context."""
    # Force an offline gateway
    offline_gateway = GatewayFactory.get_zotero_gateway()
    # Mocking the name since we can't easily swap the whole factory in this run
    offline_gateway.__class__.__name__ = "SqliteZoteroGateway"

    service = PurgeService(offline_gateway)
    with pytest.raises(RuntimeError, match="Offline Veto"):
        service.purge_attachments(["K1"])
