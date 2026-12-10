"""Issue #733: removing and renaming tags keeps the other tags and their type."""

from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from zotero_cli.core.exceptions import Conflict, NotFound
from zotero_cli.core.interfaces import CollectionRepository, ItemRepository, TagRepository
from zotero_cli.core.services.purge_service import PurgeService
from zotero_cli.core.services.tag_service import TagService, tag_objects
from zotero_cli.core.zotero_item import ZoteroItem


def item(key: str, tags: List[Dict[str, Any]]) -> ZoteroItem:
    return ZoteroItem(
        key=key,
        version=3,
        item_type="journalArticle",
        tags=[t["tag"] for t in tags],
        raw_data={"key": key, "data": {"tags": tags}},
    )


class World:
    def __init__(self) -> None:
        self.items = MagicMock(spec=ItemRepository)
        self.items.update_item_metadata.return_value = True
        self.collections = MagicMock(spec=CollectionRepository)
        self.service = TagService(
            self.items,
            MagicMock(spec=TagRepository),
            MagicMock(spec=PurgeService),
            self.collections,
        )

    def written(self, call: int = 0) -> List[Dict[str, Any]]:
        tags: List[Dict[str, Any]] = self.items.update_item_metadata.call_args_list[call][0][2][
            "tags"
        ]
        return tags

    def collection_with(self, *members: ZoteroItem) -> None:
        self.collections.get_collection_id_by_name.return_value = "COL1"
        self.collections.get_collection.return_value = {"key": "COL1"}
        self.collections.get_items_in_collection.return_value = list(members)


@pytest.fixture
def world() -> World:
    return World()


MIXED: List[Dict[str, Any]] = [{"tag": "keep"}, {"tag": "auto", "type": 1}, {"tag": "drop"}]


def test_remove_keeps_the_other_tags_and_their_type(world):
    change = world.service.remove_tags(item("A", MIXED), ["drop"])

    assert change.applied
    assert change.removed == ["drop"]
    assert world.written() == [{"tag": "keep"}, {"tag": "auto", "type": 1}]
    assert world.items.update_item_metadata.call_args[0][:2] == ("A", 3)


def test_remove_is_case_sensitive(world):
    change = world.service.remove_tags(item("A", MIXED), ["DROP"])

    assert change.removed == []
    assert change.not_present == ["DROP"]
    world.items.update_item_metadata.assert_not_called()


def test_removing_a_tag_that_is_not_there_writes_nothing(world):
    change = world.service.remove_tags(item("A", MIXED), ["drop", "gone"])

    assert change.removed == ["drop"]
    assert change.not_present == ["gone"]
    assert change.remaining == ["keep", "auto"]


def test_remove_preview_writes_nothing(world):
    change = world.service.remove_tags(item("A", MIXED), ["drop"], execute=False)

    assert not change.applied
    assert change.removed == ["drop"]
    world.items.update_item_metadata.assert_not_called()


def test_a_refused_write_is_a_conflict(world):
    world.items.update_item_metadata.return_value = False

    target = item("A", MIXED)

    with pytest.raises(Conflict):
        world.service.remove_tags(target, ["drop"])


def test_the_old_bool_api_still_works(world):
    assert world.service.remove_tags_from_item("A", item("A", MIXED), ["gone"]) is True


def test_add_keeps_the_type_of_existing_tags(world):
    world.service.add_tags_to_item("A", item("A", MIXED), ["new"])

    assert world.written() == [*MIXED, {"tag": "new"}]


def test_tags_without_stored_objects_fall_back_to_names():
    bare = ZoteroItem(key="A", version=1, item_type="book", tags=["x", "y"])

    assert tag_objects(bare) == [{"tag": "x"}, {"tag": "y"}]


def test_stale_stored_objects_are_ignored_when_names_differ():
    odd = ZoteroItem(
        key="A",
        version=1,
        item_type="book",
        tags=["x"],
        raw_data={"data": {"tags": [{"tag": "other"}]}},
    )

    assert tag_objects(odd) == [{"tag": "x"}]


def test_collection_removal_lists_only_items_that_have_the_tag(world):
    world.collection_with(item("A", MIXED), item("B", [{"tag": "keep"}]))

    result = world.service.remove_tags_from_collection("Phase1", ["drop"])

    assert result.total_items == 2
    assert [c.key for c in result.changes] == ["A"]
    assert not result.changes[0].applied
    world.items.update_item_metadata.assert_not_called()


def test_collection_removal_executes(world):
    world.collection_with(item("A", MIXED), item("B", MIXED))

    result = world.service.remove_tags_from_collection("Phase1", ["drop"], execute=True)

    assert all(c.applied for c in result.changes)
    assert world.items.update_item_metadata.call_count == 2


def test_unknown_collection_is_not_found(world):
    world.collections.get_collection_id_by_name.return_value = None
    world.collections.get_collection.return_value = None

    with pytest.raises(NotFound):
        world.service.remove_tags_from_collection("nope", ["x"])


def test_collection_tags_need_the_collection_repository():
    service = TagService(
        MagicMock(spec=ItemRepository), MagicMock(spec=TagRepository), MagicMock(spec=PurgeService)
    )

    with pytest.raises(NotFound):
        service.remove_tags_from_collection("c", ["x"])


def test_rename_keeps_type_and_previews_by_default(world):
    world.items.get_items_by_tag.return_value = [item("A", MIXED)]

    preview = world.service.rename_tags("auto", "auto2")

    assert preview[0].added == ["auto2"]
    assert not preview[0].applied
    world.items.update_item_metadata.assert_not_called()
    world.service.rename_tags("auto", "auto2", execute=True)
    assert {"tag": "auto2", "type": 1} in world.written()


def test_rename_into_an_existing_tag_merges(world):
    world.items.get_items_by_tag.return_value = [item("A", [{"tag": "old"}, {"tag": "new"}])]

    [change] = world.service.rename_tags("old", "new", execute=True)

    assert change.added == []
    assert world.written() == [{"tag": "new"}]


def test_rename_in_a_collection_skips_items_without_the_tag(world):
    world.collection_with(item("A", [{"tag": "old"}]), item("B", [{"tag": "other"}]))

    changes = world.service.rename_tags("old", "new", collection="Phase1", execute=True)

    assert [c.key for c in changes] == ["A"]


def test_legacy_rename_counts_applied_items(world):
    world.items.get_items_by_tag.return_value = [
        item("A", [{"tag": "old"}]),
        item("B", [{"tag": "old"}]),
    ]

    assert world.service.rename_tag("old", "new") == 2


def test_change_to_dict_is_json_ready(world):
    change = world.service.remove_tags(item("A", MIXED), ["drop"], execute=False)

    assert change.to_dict()["removed"] == ["drop"]
    assert change.changes_item
