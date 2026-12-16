"""Issue #785: the report and system tools an agent can call, read-only and capped."""

from typing import Any, Dict, List
from unittest.mock import create_autospec

import pytest

from zotero_cli.core.exceptions import ConfigurationError, NotFound
from zotero_cli.core.interfaces import (
    AttachmentRepository,
    CollectionRepository,
    FullTextProvider,
    ItemRepository,
    TagRepository,
)
from zotero_cli.core.services.agent_tools import AgentTools, ReportSources
from zotero_cli.core.services.duplicate_service import (
    DuplicateFinder,
    DuplicateGroup,
    DuplicateOccurrence,
)
from zotero_cli.core.services.integrity_service import AuditReport, IntegrityService
from zotero_cli.core.services.job_queue_service import JobQueueService
from zotero_cli.core.services.library_report_service import LibraryReportService
from zotero_cli.core.services.search_service import SearchService
from zotero_cli.core.zotero_item import ZoteroItem
from zotero_cli.infra.sqlite_job_repo import SqliteJobRepository


def _paper(key: str, title: str = "", date: str = "2021") -> ZoteroItem:
    return ZoteroItem.from_raw_zotero_item(
        {
            "key": key,
            "data": {"itemType": "journalArticle", "title": title or f"T{key}", "date": date},
        }
    )


class _Library:
    def __init__(self, items: List[ZoteroItem]):
        self.items = items

    def get_all_items(self):
        return iter(self.items)

    def get_collection_id_by_name(self, name: str):
        return "COL1" if name == "Reading" else None

    def get_items_in_collection(self, collection_id: str):
        return iter(self.items)


@pytest.fixture
def jobs(tmp_path):
    return JobQueueService(SqliteJobRepository(str(tmp_path / "jobs.sqlite")))


def _tools(jobs, items=(), duplicates=None, integrity=None, sources=True) -> AgentTools:
    library = _Library(list(items))
    reports = ReportSources(
        reports=LibraryReportService(library, library),  # type: ignore[arg-type]
        integrity=integrity or create_autospec(IntegrityService, instance=True),
        duplicates=duplicates or create_autospec(DuplicateFinder, instance=True),
        environment=lambda: {"version": "9.9", "configured": True},
        groups=lambda: [{"id": 1, "name": "Lab\x1b[31m", "role": "owner"}],
        jobs=jobs,
    )
    return AgentTools(
        search=SearchService(create_autospec(object)),  # never called here
        items=create_autospec(ItemRepository, instance=True),
        collections=create_autospec(CollectionRepository, instance=True),
        tags=create_autospec(TagRepository, instance=True),
        attachments=create_autospec(AttachmentRepository, instance=True),
        text=create_autospec(FullTextProvider, instance=True),
        resolve_collection=lambda name: {"Reading": "COL1", "COL1": "COL1"}.get(name),
        format_bibliography=lambda found, style, render: "",
        describe_cli=lambda command: {},
        sources=reports if sources else None,
    )


def test_library_stats_are_the_commands_json(jobs):
    tools = _tools(jobs, [_paper("A", date="2023"), _paper("B", date="2021")])

    stats = tools.get_library_stats()

    assert stats["scope"] == "Full Library"
    assert stats["total_items"] == 2
    assert stats["by_year"] == [{"year": "2021", "count": 1}, {"year": "2023", "count": 1}]


def test_library_stats_of_a_collection(jobs):
    tools = _tools(jobs, [_paper("A")])

    assert tools.get_library_stats("Reading")["scope"] == "Collection: Reading"


def test_the_attachment_report_caps_the_list_and_cleans_titles(jobs):
    tools = _tools(jobs, [_paper(str(n), title=f"Bad\x1b[2Jtitle {n}") for n in range(30)])

    report = tools.get_attachment_report(max_missing=3)

    assert report["items_missing_pdf_count"] == 30
    assert len(report["items_missing_pdf"]) == 3
    assert "\x1b" not in report["items_missing_pdf"][0]["title"]
    assert len(tools.get_attachment_report(max_missing=10_000)["items_missing_pdf"]) == 30


def test_duplicates_come_as_groups_with_where_each_copy_is(jobs):
    finder = create_autospec(DuplicateFinder, instance=True)
    finder.compare_collections.return_value = [
        DuplicateGroup(
            "doi",
            "10.1000/x",
            [
                DuplicateOccurrence("A", "COL1", "Paper"),
                DuplicateOccurrence("B", "COL2", "Paper\x07"),
            ],
        ),
        DuplicateGroup("title", "same", [DuplicateOccurrence("C", "COL1", "S")]),
    ]
    tools = _tools(jobs, duplicates=finder)

    found = tools.find_duplicates(["Reading"], limit=1)

    finder.compare_collections.assert_called_once_with(["COL1"])
    assert (found["total_groups"], found["returned"]) == (2, 1)
    assert found["groups"][0]["match_type"] == "doi"
    assert [i["key"] for i in found["groups"][0]["items"]] == ["A", "B"]
    assert found["groups"][0]["items"][1]["title"] == "Paper"


def test_duplicates_in_an_unknown_collection_say_so(jobs):
    tools = _tools(jobs)

    with pytest.raises(NotFound, match="Nowhere"):
        tools.find_duplicates(["Nowhere"])


def test_duplicates_of_the_whole_library_pass_no_collection_filter(jobs):
    finder = create_autospec(DuplicateFinder, instance=True)
    finder.compare_collections.return_value = []
    tools = _tools(jobs, duplicates=finder)

    assert tools.find_duplicates()["groups"] == []
    finder.compare_collections.assert_called_once_with(None)


def test_an_audit_counts_everything_and_lists_a_capped_few(jobs):
    integrity = create_autospec(IntegrityService, instance=True)
    integrity.audit_collection.return_value = AuditReport(
        total_items=40,
        items_missing_id=[_paper(str(n)) for n in range(30)],
        items_missing_pdf=[_paper("P")],
    )
    tools = _tools(jobs, integrity=integrity)

    audit = tools.audit_collection("Reading", limit=5)

    assert audit["total_items"] == 40
    assert audit["missing_identifier"]["count"] == 30
    assert len(audit["missing_identifier"]["items"]) == 5
    assert audit["missing_pdf"]["items"][0]["key"] == "P"
    assert audit["missing_title"] == {"count": 0, "items": []}


def test_an_audit_of_an_unknown_collection_is_not_found(jobs):
    integrity = create_autospec(IntegrityService, instance=True)
    integrity.audit_collection.return_value = None

    tools = _tools(jobs, integrity=integrity)

    with pytest.raises(NotFound):
        tools.audit_collection("Nowhere")


def test_environment_info_is_what_the_source_gives(jobs):
    assert _tools(jobs).get_environment_info() == {"version": "9.9", "configured": True}


def test_groups_are_listed(jobs):
    groups = _tools(jobs).list_groups()

    assert groups == {"returned": 1, "groups": [{"id": 1, "name": "Lab\x1b[31m", "role": "owner"}]}


def test_jobs_are_listed_with_their_cleaned_last_error(jobs):
    job_id = jobs.enqueue("K1", "fetch_pdf", {})
    jobs.pop_next_job("fetch_pdf")
    jobs.fail_job(job_id, "Errors: 403\x1b[31m bad")

    listed = _tools(jobs).list_jobs("fetch_pdf")

    assert listed["returned"] == 1
    row: Dict[str, Any] = listed["jobs"][0]
    assert (row["type"], row["item_key"], row["status"], row["attempts"]) == (
        "fetch_pdf",
        "K1",
        "RETRY",
        1,
    )
    assert "\x1b" not in row["error"]


@pytest.mark.parametrize(
    "call",
    [
        lambda t: t.get_library_stats(),
        lambda t: t.get_attachment_report(),
        lambda t: t.find_duplicates(),
        lambda t: t.audit_collection("Reading"),
        lambda t: t.get_environment_info(),
        lambda t: t.list_groups(),
        lambda t: t.list_jobs(),
    ],
)
def test_without_its_sources_a_report_tool_says_it_is_unavailable(jobs, call):
    tools = _tools(jobs, sources=False)

    with pytest.raises(ConfigurationError, match="not available"):
        call(tools)


def test_no_report_tool_maps_to_a_write_command():
    from zotero_cli.cli.schema import COMMAND_EFFECTS
    from zotero_cli.core.services.agent_tools import TOOL_COMMANDS

    for tool in (
        "get_library_stats",
        "get_attachment_report",
        "find_duplicates",
        "audit_collection",
        "get_environment_info",
        "list_groups",
        "list_jobs",
        "throttle_status",
    ):
        command = TOOL_COMMANDS[tool]
        assert command is not None
        assert COMMAND_EFFECTS[command] == "read", tool


def test_the_throttle_tool_needs_no_library_and_lists_quiet_sources_on_request(jobs):
    tools = _tools(jobs, sources=False)  # it reads the throttle, not the library

    everything = tools.throttle_status(only_active=False)

    assert everything["returned"] == len(everything["hosts"])
    assert "api.core.ac.uk" in [row["host"] for row in everything["hosts"]]
    assert tools.throttle_status() == {"returned": 0, "hosts": []}
