"""Issue #784: the figures behind `report stats` and `report attachments`, as data."""

from typing import Any, Dict, List

from zotero_cli.core.services.library_report_service import LibraryReportService
from zotero_cli.core.zotero_item import ZoteroItem


def _item(key: str, kind: str, **data: Any) -> ZoteroItem:
    return ZoteroItem.from_raw_zotero_item({"key": key, "data": {"itemType": kind, **data}})


def _paper(key: str, date: str = "", creators: int = 1, kind: str = "journalArticle") -> ZoteroItem:
    return _item(key, kind, date=date, title=f"Paper {key}", creators=[{"name": "A"}] * creators)


def _pdf(key: str, parent: str, size: int = 1000) -> ZoteroItem:
    return _item(key, "attachment", parentItem=parent, contentType="application/pdf", filesize=size)


class _Library:
    """A library as the two repositories the service takes, with one collection."""

    def __init__(self, items: List[ZoteroItem], collection_keys: List[str]):
        self.items = items
        self.collection_keys = collection_keys
        self.children_asked: List[List[str]] = []

    def get_all_items(self):
        return iter(self.items)

    def get_collection_id_by_name(self, name: str):
        return "COL1" if name == "Reading" else None

    def get_items_in_collection(self, collection_id: str):
        wanted = set(self.collection_keys)
        return iter([i for i in self.items if i.key in wanted])

    def get_children_by_parent(self, parent_keys: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        self.children_asked.append(list(parent_keys))
        grouped: Dict[str, List[Dict[str, Any]]] = {key: [] for key in parent_keys}
        for item in self.items:
            if item.item_type == "attachment" and item.parent_item in grouped:
                grouped[item.parent_item].append(item.raw_data)
        return grouped


def _service(items, collection_keys=()):
    library = _Library(items, list(collection_keys))
    return LibraryReportService(library, library), library  # type: ignore[arg-type]


def test_stats_count_types_years_and_creators():
    service, _ = _service(
        [
            _paper("A", "2023-05-01", creators=2),
            _paper("B", "2023", creators=1),
            _paper("C", "2021-01-01", creators=3, kind="book"),
            _paper("D", "", creators=0),
        ]
    )

    stats = service.stats()

    assert stats.scope == "Full Library"
    assert (stats.total_items, stats.total_creators) == (4, 6)
    assert stats.type_counts == {"journalArticle": 3, "book": 1}
    assert stats.year_counts == {"2023": 2, "2021": 1}


def test_stats_to_dict_is_the_json_the_command_prints():
    service, _ = _service(
        [_paper("A", "2023"), _paper("B", "2023"), _paper("C", "2021", kind="book")]
    )

    assert service.stats().to_dict() == {
        "scope": "Full Library",
        "total_items": 3,
        "total_creators": 3,
        "by_type": [
            {"type": "journalArticle", "count": 2, "percent": 66.67},
            {"type": "book", "count": 1, "percent": 33.33},
        ],
        "by_year": [{"year": "2021", "count": 1}, {"year": "2023", "count": 2}],
    }


def test_stats_of_an_empty_library_are_zero_not_an_error():
    service, _ = _service([])

    stats = service.stats()

    assert (stats.total_items, stats.by_type(), stats.by_year()) == (0, [], [])


def test_stats_of_a_collection_name_its_scope():
    service, _ = _service([_paper("A", "2020"), _paper("B", "2021")], ["A"])

    stats = service.stats("Reading")

    assert (stats.scope, stats.total_items) == ("Collection: Reading", 1)


def test_attachments_of_the_library_count_pdfs_space_and_papers_without_one():
    service, _ = _service(
        [
            _paper("A"),
            _paper("B"),
            _pdf("P1", "A", size=2048),
            _item("X1", "attachment", parentItem="B", contentType="text/html", filesize=512),
        ]
    )

    report = service.attachments()

    assert (report.total_attachments, report.pdf_files, report.other_files) == (2, 1, 1)
    assert report.total_bytes == 2560
    assert [i.key for i in report.items_missing_pdf] == ["B"]
    assert report.total_megabytes == 2560 / (1024 * 1024)


def test_attachments_to_dict_caps_the_list_but_not_the_count():
    service, _ = _service([_paper(str(n)) for n in range(5)])

    data = service.attachments().to_dict(max_missing=2)

    assert data["items_missing_pdf_count"] == 5
    assert [m["key"] for m in data["items_missing_pdf"]] == ["0", "1"]
    assert data["items_missing_pdf"][0] == {
        "key": "0",
        "type": "journalArticle",
        "title": "Paper 0",
    }


def test_attachments_of_a_collection_fetch_its_papers_children_together():
    service, library = _service(
        [_paper("A"), _paper("B"), _paper("Z"), _pdf("P1", "A")], collection_keys=["A", "B"]
    )

    report = service.attachments("Reading")

    assert report.scope == "Collection: Reading"
    assert library.children_asked == [["A", "B"]]  # one batched request, not one per paper
    assert (report.total_attachments, report.pdf_files) == (1, 1)
    assert [i.key for i in report.items_missing_pdf] == ["B"]


def test_a_non_paper_item_is_never_listed_as_missing_a_pdf():
    service, _ = _service([_item("N1", "note"), _paper("A")])

    assert [i.key for i in service.attachments().items_missing_pdf] == ["A"]
