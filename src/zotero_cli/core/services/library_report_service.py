"""Library figures as data (Issue #784): the numbers behind `report stats` and `report
attachments`, so a program or an MCP tool can ask for them without the command line."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from zotero_cli.core.interfaces import CollectionRepository, ItemRepository
from zotero_cli.core.services.children_index import children_by_parent
from zotero_cli.core.zotero_item import ZoteroItem

# What counts as a paper when looking for one without a PDF.
PAPER_TYPES = ("journalArticle", "thesis", "conferencePaper", "book", "report")


@dataclass
class LibraryStats:
    scope: str
    total_items: int = 0
    total_creators: int = 0
    type_counts: Dict[str, int] = field(default_factory=dict)
    year_counts: Dict[str, int] = field(default_factory=dict)

    def by_type(self) -> List[Dict[str, Any]]:
        """Item types, most common first, with their share in percent."""
        return [
            {
                "type": kind,
                "count": count,
                "percent": round(count / self.total_items * 100, 2) if self.total_items else 0.0,
            }
            for kind, count in sorted(self.type_counts.items(), key=lambda x: x[1], reverse=True)
        ]

    def by_year(self) -> List[Dict[str, Any]]:
        return [{"year": y, "count": n} for y, n in sorted(self.year_counts.items())]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scope": self.scope,
            "total_items": self.total_items,
            "total_creators": self.total_creators,
            "by_type": self.by_type(),
            "by_year": self.by_year(),
        }


@dataclass
class AttachmentReport:
    scope: str
    total_attachments: int = 0
    pdf_files: int = 0
    total_bytes: int = 0
    items_missing_pdf: List[ZoteroItem] = field(default_factory=list)

    @property
    def other_files(self) -> int:
        return self.total_attachments - self.pdf_files

    @property
    def total_megabytes(self) -> float:
        return self.total_bytes / (1024 * 1024)

    def to_dict(self, max_missing: Optional[int] = None) -> Dict[str, Any]:
        """`max_missing` caps the list of items without a PDF (the count is always whole)."""
        missing = (
            self.items_missing_pdf if max_missing is None else self.items_missing_pdf[:max_missing]
        )
        return {
            "scope": self.scope,
            "total_attachments": self.total_attachments,
            "pdf_files": self.pdf_files,
            "other_files": self.other_files,
            "total_bytes": self.total_bytes,
            "items_missing_pdf_count": len(self.items_missing_pdf),
            "items_missing_pdf": [
                {"key": item.key, "type": item.item_type, "title": item.title or ""}
                for item in missing
            ],
        }


class LibraryReportService:
    def __init__(self, items: ItemRepository, collections: CollectionRepository):
        self.items = items
        self.collections = collections

    def _scope(self, collection: Optional[str]) -> "tuple[str, Any]":
        """(its name for a report, the items of the collection or of the whole library)."""
        if collection:
            col_id = self.collections.get_collection_id_by_name(collection) or collection
            return f"Collection: {collection}", self.collections.get_items_in_collection(col_id)
        return "Full Library", self.items.get_all_items()

    def stats(self, collection: Optional[str] = None) -> LibraryStats:
        """Counts by item type and by publication year, and the number of creators. Counted
        while the items stream in, without keeping them (Issue #439)."""
        scope, items = self._scope(collection)
        stats = LibraryStats(scope=scope)
        for item in items:
            stats.total_items += 1
            stats.type_counts[item.item_type] = stats.type_counts.get(item.item_type, 0) + 1
            data = item.raw_data.get("data", {})
            year = Path(data.get("date", "") or "").name[:4]
            if year.isdigit():
                stats.year_counts[year] = stats.year_counts.get(year, 0) + 1
            stats.total_creators += len(data.get("creators", []))
        return stats

    def attachments(self, collection: Optional[str] = None) -> AttachmentReport:
        """Attachments, the PDF share and the disk space, and the papers with no PDF. Every
        attachment is counted once, by key: the full library lists the child attachments
        already, while a collection lists only its members, so its papers' attachments are
        fetched together (Issues #429, #439)."""
        scope, items = self._scope(collection)
        parents: List[ZoteroItem] = []
        attachments: Dict[str, Dict[str, Any]] = {}
        for item in items:
            if item.item_type in PAPER_TYPES:
                parents.append(item)
            elif item.item_type == "attachment":
                attachments[item.key] = item.raw_data.get("data", {})
        if collection:
            fetched = children_by_parent(self.items, [p.key for p in parents], "attachment")
            for children in fetched.values():
                for child in children:
                    data = child.get("data", child)
                    attachments[child.get("key") or data.get("key")] = data

        report = AttachmentReport(scope=scope, total_attachments=len(attachments))
        with_pdf = set()
        for data in attachments.values():
            size = data.get("filesize", 0)
            if isinstance(size, int):
                report.total_bytes += size
            if "pdf" in (data.get("contentType") or "").lower():
                report.pdf_files += 1
                if data.get("parentItem"):
                    with_pdf.add(data["parentItem"])
        report.items_missing_pdf = [item for item in parents if item.key not in with_pdf]
        return report
