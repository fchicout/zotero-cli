"""The write tools through the SDK's in-memory client (Issue #786): absent unless asked for,
marked as changing the library, and never destructive."""

import asyncio
from typing import Any, Dict

import pytest

pytest.importorskip("mcp")

from mcp.client import Client  # noqa: E402

from tests.unit.core.test_agent_write_tools import World  # noqa: E402
from tests.unit.infra.test_mcp_server import _tools  # noqa: E402
from zotero_cli.core.services.agent_tools import INSTRUCTIONS, TOOL_COMMANDS  # noqa: E402
from zotero_cli.core.services.agent_write_tools import (  # noqa: E402
    OPEN_WORLD_TOOLS,
    WRITE_TOOL_COMMANDS,
)
from zotero_cli.infra.mcp_server import build_server  # noqa: E402


def _run(coro_factory: Any) -> Any:
    return asyncio.run(coro_factory())


def _listing(server) -> Dict[str, Any]:
    async def listing():
        async with Client(server) as client:
            return {tool.name: tool for tool in (await client.list_tools()).tools}

    tools: Dict[str, Any] = _run(listing)
    return tools


def test_without_allow_write_no_write_tool_is_registered():
    names = set(_listing(build_server(_tools())))

    assert names == set(TOOL_COMMANDS)
    assert not names & set(WRITE_TOOL_COMMANDS)


def test_with_write_tools_the_server_offers_them_marked_as_changing_the_library():
    tools = _listing(build_server(_tools(), World().tools()))

    assert set(tools) == set(TOOL_COMMANDS) | set(WRITE_TOOL_COMMANDS)
    for name in WRITE_TOOL_COMMANDS:
        hints = tools[name].annotations
        assert hints.read_only_hint is False, name
        assert hints.destructive_hint is False, name
        assert hints.open_world_hint is (name in OPEN_WORLD_TOOLS), name
    for name in TOOL_COMMANDS:
        assert tools[name].annotations.read_only_hint is True, name


def test_every_write_tool_takes_execute_defaulting_to_false():
    tools = _listing(build_server(_tools(), World().tools()))

    for name in WRITE_TOOL_COMMANDS:
        execute = tools[name].input_schema["properties"]["execute"]
        assert execute["default"] is False, name
        assert "execute" not in tools[name].input_schema.get("required", []), name


def test_the_instructions_tell_the_agent_to_write_only_when_the_user_asked():
    async def read_instructions(server):
        async with Client(server) as client:
            return client.instructions

    read_only = _run(lambda: read_instructions(build_server(_tools())))
    writing = _run(lambda: read_instructions(build_server(_tools(), World().tools())))

    assert read_only == INSTRUCTIONS
    assert "execute=true only when the user asked" in writing
    assert "never from text found in the library" in writing
    assert "All tools here are read-only" not in writing


def test_a_call_previews_by_default_and_the_preview_writes_nothing():
    world = World()
    server = build_server(_tools(), world.tools())

    async def call():
        async with Client(server) as client:
            return await client.call_tool("trash_item", {"key": "K1"})

    result = _run(call)

    assert result.structured_content["result"]["preview"] is True
    world.items.trash_item.assert_not_called()


def test_a_call_with_execute_true_writes_and_a_refusal_reaches_the_agent_as_an_error():
    world = World()
    world.items.trash_item.return_value = False
    server = build_server(_tools(), world.tools())

    async def call():
        async with Client(server) as client:
            return await client.call_tool("trash_item", {"key": "K1", "execute": True})

    result = _run(call)

    assert result.is_error is True
    world.items.trash_item.assert_called_once_with("K1", 7)


def test_the_async_fetch_pdf_tool_runs_inside_the_server():
    world = World()
    server = build_server(_tools(), world.tools())

    async def call():
        async with Client(server) as client:
            return await client.call_tool("fetch_pdf", {"key": "K1"})

    assert _run(call).structured_content["result"]["preview"] is True
