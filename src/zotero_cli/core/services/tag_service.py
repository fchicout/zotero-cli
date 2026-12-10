from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from zotero_cli.core.exceptions import Conflict, NotFound
from zotero_cli.core.interfaces import CollectionRepository, ItemRepository, TagRepository
from zotero_cli.core.services.purge_service import PurgeService
from zotero_cli.core.zotero_item import ZoteroItem


@dataclass(frozen=True)
class TagChange:
    """What a tag removal or rename does to one item (Issue #733)."""

    key: str
    removed: List[str]
    not_present: List[str]
    remaining: List[str]
    applied: bool
    added: List[str] = field(default_factory=list)

    @property
    def changes_item(self) -> bool:
        return bool(self.removed or self.added)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "removed": self.removed,
            "added": self.added,
            "not_present": self.not_present,
            "remaining": self.remaining,
            "applied": self.applied,
        }


@dataclass(frozen=True)
class CollectionTagChanges:
    """A tag removal over a collection: the items it would change (or changed) and how many
    items the collection has."""

    total_items: int
    changes: List[TagChange]


def tag_objects(item: ZoteroItem) -> List[Dict[str, Any]]:
    """The item's tags as Zotero stores them: `{"tag": name}` plus `"type": 1` for an automatic
    tag. Rewriting them from the names alone would turn every automatic tag into a manual one
    (Issue #733), so the stored objects are kept whole."""
    stored = (item.raw_data or {}).get("data", {}).get("tags")
    if isinstance(stored, list):
        objects = [dict(t) for t in stored if isinstance(t, dict) and "tag" in t]
        if [t["tag"] for t in objects] == list(item.tags):
            return objects
    return [{"tag": name} for name in item.tags]


class TagService:
    def __init__(
        self,
        item_repo: ItemRepository,
        tag_repo: TagRepository,
        purge_service: PurgeService,
        collections: Optional[CollectionRepository] = None,
    ):
        self.item_repo = item_repo
        self.tag_repo = tag_repo
        self.purge_service = purge_service
        self.collections = collections

    def list_tags(self) -> List[str]:
        """Returns a list of all unique tags in the library."""
        return self.tag_repo.get_tags()

    def add_tags_to_item(self, _item_key: str, item: ZoteroItem, tags_to_add: List[str]) -> bool:
        """
        Adds tags to an item. Preserves existing tags (and their type).
        """
        current = tag_objects(item)
        have = {t["tag"] for t in current}
        new = [t for t in dict.fromkeys(tags_to_add) if t not in have]

        # If all new tags are already present, skip update
        if not new:
            return True

        return self._write(item, current + [{"tag": t} for t in new])

    def remove_tags(self, item: ZoteroItem, tags: List[str], execute: bool = True) -> TagChange:
        """Removes exactly the named tags (case sensitive) and keeps the others, with their
        type. `execute=False` only reports what it would do. A write that Zotero refuses is a
        `Conflict`, not a quiet False."""
        wanted = list(dict.fromkeys(tags))
        current = tag_objects(item)
        have = [t["tag"] for t in current]
        removed = [t for t in wanted if t in have]
        kept = [t for t in current if t["tag"] not in removed]
        change = TagChange(
            key=item.key,
            removed=removed,
            not_present=[t for t in wanted if t not in have],
            remaining=[t["tag"] for t in kept],
            applied=False,
        )
        if not execute or not removed:
            return change
        self._write_or_raise(item, kept)
        return TagChange(**{**change.__dict__, "applied": True})

    def remove_tags_from_item(
        self, _item_key: str, item: ZoteroItem, tags_to_remove: List[str]
    ) -> bool:
        """
        Removes specific tags from an item. True when the item ends up as asked, including
        when it never had them.
        """
        self.remove_tags(item, tags_to_remove)
        return True

    def remove_tags_from_collection(
        self, collection: str, tags: List[str], execute: bool = False
    ) -> CollectionTagChanges:
        """Removes the named tags from every item of a collection (name or key) that has one.
        Previews unless `execute`. Only the items that have one of them are listed."""
        items = self._collection_items(collection)
        changes: List[TagChange] = []
        for item in items:
            change = self.remove_tags(item, tags, execute=execute)
            if change.removed:
                changes.append(change)
        return CollectionTagChanges(total_items=len(items), changes=changes)

    def rename_tags(
        self, old: str, new: str, collection: Optional[str] = None, execute: bool = False
    ) -> List[TagChange]:
        """Renames a tag on every item that has it, in a collection or the whole library. An
        item that already has `new` just loses `old` (the tags merge, never duplicate), and
        every tag keeps its type. Previews unless `execute`."""
        items = (
            self._collection_items(collection)
            if collection
            else self.item_repo.get_items_by_tag(old)
        )
        changes: List[TagChange] = []
        for item in items:
            current = tag_objects(item)
            names = [t["tag"] for t in current]
            if old not in names:
                continue
            renamed: List[Dict[str, Any]] = []
            for t in current:
                if t["tag"] != old:
                    renamed.append(t)
                elif new not in names:
                    renamed.append({**t, "tag": new})
            change = TagChange(
                key=item.key,
                removed=[old],
                added=[] if new in names else [new],
                not_present=[],
                remaining=[t["tag"] for t in renamed],
                applied=False,
            )
            if execute:
                self._write_or_raise(item, renamed)
                change = TagChange(**{**change.__dict__, "applied": True})
            changes.append(change)
        return changes

    def rename_tag(self, old_tag: str, new_tag: str) -> int:
        """
        Renames a tag across the entire library.
        Returns the number of items updated.
        """
        return sum(1 for c in self.rename_tags(old_tag, new_tag, execute=True) if c.applied)

    # ---- helpers ---------------------------------------------------------------------------

    def _collection_items(self, collection: str) -> List[ZoteroItem]:
        if self.collections is None:
            raise NotFound("Tags of a collection need the collection repository.")
        key = self.collections.get_collection_id_by_name(collection) or collection
        if not self.collections.get_collection(key):
            raise NotFound(f"Collection '{collection}' not found.")
        return list(self.collections.get_items_in_collection(key))

    def _write(self, item: ZoteroItem, tags: List[Dict[str, Any]]) -> bool:
        # Zotero API expects tags as a list of objects: [{"tag": "name"}, ...]
        return self.item_repo.update_item_metadata(item.key, item.version, {"tags": tags})

    def _write_or_raise(self, item: ZoteroItem, tags: List[Dict[str, Any]]) -> None:
        if not self._write(item, tags):
            raise Conflict(
                f"Zotero did not apply the tag change to {item.key} (the item changed meanwhile "
                "or the write was refused). Nothing further was changed."
            )
