"""Issue #784: every CLI command is reachable as a library call, and the table that says so is true."""

import importlib
from pathlib import Path

import pytest

from zotero_cli.cli.main import build_parser
from zotero_cli.cli.schema import COMMAND_EFFECTS, build_schema, leaf_paths
from zotero_cli.core.services.agent_tools import TOOL_COMMANDS
from zotero_cli.core.surface import SURFACE

DOC = Path(__file__).resolve().parents[3] / "docs" / "INTERFACES.md"
BEGIN, END = "<!-- interface-matrix:begin -->", "<!-- interface-matrix:end -->"


def test_every_cli_command_has_a_row_and_no_row_is_stale():
    commands = set(leaf_paths(build_parser()))

    assert commands - set(SURFACE) == set(), "add these commands to core/surface.py"
    assert set(SURFACE) - commands == set(), "these rows name no command"


@pytest.mark.parametrize("command", sorted(SURFACE))
def test_the_library_entry_point_exists(command):
    module_name, _, attribute = SURFACE[command].library.partition(":")
    target = importlib.import_module(module_name)
    for part in attribute.split("."):
        target = getattr(target, part)

    assert callable(target)


def test_every_mcp_tool_named_exists_and_maps_back_to_its_command():
    for command, surface in SURFACE.items():
        if surface.mcp is not None:
            assert surface.mcp in TOOL_COMMANDS, command
            assert TOOL_COMMANDS[surface.mcp] == command, command


def test_a_command_without_an_mcp_tool_says_why_or_is_a_write_command():
    for command, surface in SURFACE.items():
        if surface.mcp is None and COMMAND_EFFECTS.get(command) != "write":
            assert surface.note or command in _READ_COMMANDS_NOT_YET_OFFERED, command


# Read-only commands whose MCP tool is added by the "MCP read tools" work (Issue #785); the
# entry is removed there, so this list only shrinks.
_READ_COMMANDS_NOT_YET_OFFERED = {
    "collection backup",
    "collection export",
    "item export",
    "item pdf fetch",
    "report audit",
    "report attachments",
    "report duplicates",
    "report stats",
    "system backup",
    "system check",
    "system groups",
    "system info",
    "system jobs list",
    "system jobs retry",
    "system normalize",
    "system selftest",
    "system switch",
    "system verify",
    "init",
}


def test_the_schema_carries_the_library_call_and_the_mcp_tool_of_each_command():
    schema = build_schema(build_parser())

    def leaves(node):
        for child in node.get("commands", []):
            yield from leaves(child)
        if "commands" not in node:
            yield node

    by_path = {" ".join(n["path"]): n for top in schema["commands"] for n in leaves(top)}
    assert by_path["report stats"]["library"].endswith("LibraryReportService.stats")
    assert by_path["search"]["mcp_tool"] == "search_items"
    assert all(n["library"] for n in by_path.values())


def _row(command: str) -> str:
    surface = SURFACE[command]
    effect = COMMAND_EFFECTS.get(command, "")
    mcp = f"`{surface.mcp}`" if surface.mcp else (surface.note or "-")
    library = surface.library.replace(":", " : ")
    return f"| `{command}` | {effect} | `{library}` | {mcp} |"


def _table() -> str:
    lines = [
        "| Command | Effect | Library entry point (`module : callable`) | MCP tool |",
        "| :--- | :--- | :--- | :--- |",
    ]
    lines += [_row(command) for command in sorted(SURFACE)]
    return "\n".join(lines)


@pytest.mark.skipif(not DOC.exists(), reason="docs not shipped")
def test_the_docs_show_the_same_matrix():
    text = DOC.read_text(encoding="utf-8")

    assert BEGIN in text
    assert END in text
    assert text.split(BEGIN)[1].split(END)[0].strip() == _table()
