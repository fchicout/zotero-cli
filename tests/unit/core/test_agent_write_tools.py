"""Issue #786: the tools that change the library preview by default and write only on execute=true."""

from typing import Any, Dict, List
from unittest.mock import create_autospec

import pytest

from zotero_cli.core.exceptions import NotFound, UsageError, ZoteroCliError
from zotero_cli.core.interfaces import CollectionRepository, ItemRepository
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.services.agent_write_tools import (
    OPEN_WORLD_TOOLS,
    WRITE_TOOL_COMMANDS,
    AgentWriteTools,
)
from zotero_cli.core.services.collection_service import CollectionService
from zotero_cli.core.services.enrichment_service import EnrichmentService, HydrationResult
from zotero_cli.core.services.import_service import ImportService
from zotero_cli.core.services.pdf_fetch_result import PdfFetchResult
from zotero_cli.core.services.pdf_finder_service import PDFFinderService
from zotero_cli.core.services.tag_service import TagService
from zotero_cli.core.zotero_item import ZoteroItem


class World:
    """The collaborators of the write tools, as autospecs, and the papers the sources give."""

    def __init__(self) -> None:
        self.items = create_autospec(ItemRepository, instance=True)
        self.collections = create_autospec(CollectionRepository, instance=True)
        self.tags = create_autospec(TagService, instance=True)
        self.moves = create_autospec(CollectionService, instance=True)
        self.importer = create_autospec(ImportService, instance=True)
        self.enrichment = create_autospec(EnrichmentService, instance=True)
        self.pdf = create_autospec(PDFFinderService, instance=True)
        self.item = ZoteroItem(
            key="K1", version=7, item_type="journalArticle", title="Old", tags=["a"]
        )
        self.paper = ResearchPaper(
            title="Found \x1b[31mpaper", abstract="", authors=["Ada L"], year="2020"
        )
        self.items.get_item.side_effect = lambda key: self.item if key == "K1" else None
        self.collections.get_collection_id_by_name.side_effect = lambda n: {"Reading": "COL1"}.get(
            n
        )
        self.collections.get_collection.side_effect = lambda k: (
            {"key": k, "data": {"name": "Reading", "version": 3}} if k in ("COL1",) else None
        )
        self.asked: Dict[str, Any] = {}

    def tools(self) -> AgentWriteTools:
        def found(label: str):
            def lookup(*args: Any) -> List[ResearchPaper]:
                self.asked[label] = args
                return [self.paper]

            return lookup

        return AgentWriteTools(
            items=self.items,
            collections=self.collections,
            tag_service=self.tags,
            collection_service=self.moves,
            importer=self.importer,
            enrichment=self.enrichment,
            pdf_finder=self.pdf,
            papers_for_doi=found("doi"),
            papers_for_arxiv=found("arxiv"),
            papers_for_semantic_scholar=found("s2"),
            papers_for_bdtd=found("bdtd"),
        )


@pytest.fixture
def world() -> World:
    return World()


def test_every_write_tool_exists_and_none_is_a_read_or_a_destructive_command():
    from zotero_cli.cli.schema import COMMAND_EFFECTS

    tools = World().tools()
    for name, command in WRITE_TOOL_COMMANDS.items():
        assert callable(getattr(tools, name)), name
        assert COMMAND_EFFECTS[command] in ("write", "local"), command
        assert command not in {
            "item delete",
            "item purge",
            "item merge",
            "item pdf strip",
            "tag purge",
            "collection delete",
            "collection clean",
            "collection purge",
            "system restore",
        }, command
    assert OPEN_WORLD_TOOLS <= set(WRITE_TOOL_COMMANDS)


# --- previews write nothing, execute writes ---------------------------------------------------


def test_create_collection_previews_then_creates(world):
    world.collections.create_collection.return_value = "NEW1"
    tools = world.tools()

    preview = tools.create_collection("Phase 2")
    assert (preview["preview"], preview["applied"]) == (True, False)
    world.collections.create_collection.assert_not_called()

    done = tools.create_collection("Phase 2", execute=True)
    assert (done["preview"], done["applied"], done["key"]) == (False, True, "NEW1")
    world.collections.create_collection.assert_called_once_with("Phase 2", None)


def test_create_collection_refuses_an_existing_name_and_a_missing_parent(world):
    tools = world.tools()
    with pytest.raises(UsageError, match="already exists"):
        tools.create_collection("Reading")
    with pytest.raises(NotFound, match="Nowhere"):
        tools.create_collection("New", parent="Nowhere")


def test_rename_collection(world):
    world.collections.rename_collection.return_value = True
    tools = world.tools()

    preview = tools.rename_collection("Reading", "Read")
    assert (preview["old"], preview["new"], preview["applied"]) == ("Reading", "Read", False)
    world.collections.rename_collection.assert_not_called()

    tools.rename_collection("Reading", "Read", execute=True)
    world.collections.rename_collection.assert_called_once_with("COL1", 3, "Read")


def test_add_tags_keeps_the_others_and_says_what_was_already_there(world):
    world.tags.add_tags_to_item.return_value = True
    tools = world.tools()

    preview = tools.add_tags("K1", ["a", "b"])
    assert preview["adding"] == ["b"]
    assert preview["already_present"] == ["a"]
    world.tags.add_tags_to_item.assert_not_called()

    tools.add_tags("K1", ["a", "b"], execute=True)
    world.tags.add_tags_to_item.assert_called_once_with("K1", world.item, ["b"])


def test_add_tags_that_are_all_present_write_nothing_even_on_execute(world):
    result = world.tools().add_tags("K1", ["a"], execute=True)

    assert result["applied"] is False
    world.tags.add_tags_to_item.assert_not_called()


def test_add_item_builds_a_template_only_on_execute(world):
    world.items.get_item_template.return_value = {"title": "", "creators": [], "collections": []}
    world.items.create_generic_item.return_value = "NEWITEM"
    tools = world.tools()

    preview = tools.add_item("Reading", "A Title", authors=["Ada Lovelace"])
    assert preview["applied"] is False
    world.items.create_generic_item.assert_not_called()

    done = tools.add_item("Reading", "A Title", authors=["Ada Lovelace"], execute=True)
    template = world.items.create_generic_item.call_args.args[0]
    assert done["key"] == "NEWITEM"
    assert template["collections"] == ["COL1"]
    assert template["creators"] == [
        {"creatorType": "author", "firstName": "Ada", "lastName": "Lovelace"}
    ]


def test_update_item_shows_old_and_new_and_uses_the_current_version(world):
    world.items.update_item.return_value = True
    tools = world.tools()

    preview = tools.update_item("K1", title="New")
    assert preview["changes"]["title"] == {"old": "Old", "new": "New"}
    world.items.update_item.assert_not_called()

    tools.update_item("K1", title="New", execute=True)
    world.items.update_item.assert_called_once_with("K1", 7, {"title": "New"})


def test_update_item_needs_something_to_change(world):
    tools = world.tools()

    with pytest.raises(UsageError, match="to change"):
        tools.update_item("K1")


def test_move_trash_and_restore(world):
    world.moves.move_item.return_value = True
    world.items.trash_item.return_value = True
    world.items.restore_item.return_value = True
    tools = world.tools()

    for call in (
        lambda: tools.move_item("K1", "Reading"),
        lambda: tools.trash_item("K1"),
        lambda: tools.restore_item("K1"),
    ):
        assert call()["preview"] is True
    world.moves.move_item.assert_not_called()
    world.items.trash_item.assert_not_called()
    world.items.restore_item.assert_not_called()

    assert tools.move_item("K1", "Reading", from_collection="Old", execute=True)["applied"]
    assert tools.trash_item("K1", execute=True)["applied"]
    assert tools.restore_item("K1", execute=True)["applied"]
    world.moves.move_item.assert_called_once_with("Old", "Reading", "K1")
    world.items.trash_item.assert_called_once_with("K1", 7)
    world.items.restore_item.assert_called_once_with("K1", 7)


@pytest.mark.parametrize(
    "call",
    [
        lambda t: t.add_tags("NOPE", ["x"]),
        lambda t: t.update_item("NOPE", title="x"),
        lambda t: t.move_item("NOPE", "Reading"),
        lambda t: t.trash_item("NOPE"),
        lambda t: t.restore_item("NOPE"),
        lambda t: t.hydrate_item("NOPE"),
    ],
)
def test_an_unknown_item_is_not_found(world, call):
    tools = world.tools()

    with pytest.raises(NotFound, match="NOPE"):
        call(tools)


def test_a_change_zotero_refuses_is_an_error_not_a_silent_success(world):
    world.items.trash_item.return_value = False
    tools = world.tools()

    with pytest.raises(ZoteroCliError, match="did not apply"):
        tools.trash_item("K1", execute=True)


# --- imports ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("tool", "label", "args"),
    [
        ("import_doi", "doi", ("10.1000/x",)),
        ("import_arxiv", "arxiv", ("agile", 10)),
        ("import_semantic_scholar", "s2", ("agile", 10)),
        ("import_bdtd", "bdtd", ("agile", 10)),
    ],
)
def test_an_import_previews_what_it_found_and_imports_only_on_execute(world, tool, label, args):
    world.importer.import_papers.return_value = 1
    tools = world.tools()
    run = getattr(tools, tool)

    def call(**kw: Any) -> Dict[str, Any]:
        result: Dict[str, Any] = run(args[0], "Reading", **kw)
        return result

    preview = call()
    assert preview["found"] == 1
    assert preview["applied"] is False
    assert "\x1b" not in preview["papers"][0]["title"]
    world.importer.import_papers.assert_not_called()

    done = call(execute=True)
    assert (done["applied"], done["imported"]) == (True, 1)
    world.importer.import_papers.assert_called_once()
    assert world.asked[label][0] == args[0]


def test_an_import_with_nothing_found_imports_nothing_even_on_execute(world):
    tools = world.tools()
    tools._papers_for_doi = lambda doi: []  # type: ignore[assignment]

    result = tools.import_doi("10.1000/none", "Reading", execute=True)

    assert (result["found"], result["applied"]) == (0, False)
    world.importer.import_papers.assert_not_called()


def test_an_import_limit_is_capped(world):
    world.tools().import_arxiv("agile", "Reading", limit=10_000)

    assert world.asked["arxiv"] == ("agile", 50)


def test_import_manual(world):
    world.importer.add_manual_paper.return_value = True
    tools = world.tools()

    assert tools.import_manual("Reading", "A Title", authors=["Ada L"])["applied"] is False
    world.importer.add_manual_paper.assert_not_called()
    assert tools.import_manual("Reading", "A Title", execute=True)["applied"] is True
    with pytest.raises(UsageError, match="title"):
        tools.import_manual("Reading", "  ")


# --- hydrate and fetch ------------------------------------------------------------------------


def test_hydrate_passes_execute_through_and_cleans_the_answer(world):
    world.enrichment.hydrate.return_value = HydrationResult(
        key="K1",
        title="T",
        status="proposed",
        source="OpenAlex",
        changes={"abstractNote": {"old": "", "new": "Abstract\x1b[0m"}},
    )

    preview = world.tools().hydrate_item("K1")

    assert (preview["preview"], preview["applied"]) == (True, False)
    assert preview["changes"]["abstractNote"]["new"] == "Abstract[0m"
    assert world.enrichment.hydrate.call_args.kwargs["execute"] is False


@pytest.mark.anyio
async def test_fetch_pdf_searches_only_on_execute(world):
    world.pdf.fetch_pdfs.return_value = [PdfFetchResult("K1", 1, "ATTACHED", "via ArXivResolver")]
    tools = world.tools()

    preview = await tools.fetch_pdf("K1")
    assert preview["applied"] is False
    world.pdf.fetch_pdfs.assert_not_called()

    done = await tools.fetch_pdf("K1", execute=True)
    assert (done["applied"], done["status"], done["detail"]) == (
        True,
        "ATTACHED",
        "via ArXivResolver",
    )
    world.pdf.fetch_pdfs.assert_awaited_once_with(["K1"])
