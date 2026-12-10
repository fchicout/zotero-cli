"""`zotero-cli mcp install CLIENT` through the command line (Issue #787). Temporary homes only."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from zotero_cli.cli.main import build_parser
from zotero_cli.core.exceptions import ZoteroCliError
from zotero_cli.infra.mcp_install import McpInstaller


def run(tmp_path: Path, *argv: str) -> Any:
    args = build_parser().parse_args(["mcp", "install", *argv])
    home, project = tmp_path / "home", tmp_path / "project"
    home.mkdir(exist_ok=True)
    project.mkdir(exist_ok=True)
    installer = McpInstaller(home, project, which=lambda _name: None)
    with patch("zotero_cli.infra.factory.GatewayFactory.get_mcp_installer", return_value=installer):
        _execute(args)
    return home


def _execute(args: Any) -> None:
    from zotero_cli.cli.commands.mcp_cmd import McpCommand

    McpCommand().execute(args)


def test_the_three_clients_parse() -> None:
    for client in ("claude", "opencode", "agy"):
        args = build_parser().parse_args(["mcp", "install", client])
        assert (args.verb, args.client, args.scope, args.name) == (
            "install",
            client,
            "user",
            "zotero",
        )


def test_a_preview_changes_nothing(tmp_path, capsys) -> None:
    home = run(tmp_path, "agy")

    assert "Nothing was changed" in capsys.readouterr().out
    assert not (home / ".gemini").exists()


def test_execute_writes_the_entry_and_says_to_restart(tmp_path, capsys) -> None:
    home = run(tmp_path, "agy", "--allow-write", "--execute")

    document = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text())
    assert document["mcpServers"]["zotero"]["args"][-2:] == ["serve", "--allow-write"]
    assert "Restart" in capsys.readouterr().out


def test_an_existing_entry_is_reported_not_replaced(tmp_path, capsys) -> None:
    run(tmp_path, "agy", "--execute")
    capsys.readouterr()

    run(tmp_path, "agy", "--execute")

    assert "already has a server named" in capsys.readouterr().out


def test_claude_without_the_program_prints_the_line_to_run(tmp_path, capsys) -> None:
    run(tmp_path, "claude")

    assert "claude mcp add --scope user zotero --" in capsys.readouterr().out


def test_claude_execute_without_the_program_is_an_error(tmp_path) -> None:
    with pytest.raises(ZoteroCliError, match="not installed"):
        run(tmp_path, "claude", "--execute")


def test_opencode_preview_shows_the_entry(tmp_path, capsys) -> None:
    run(tmp_path, "opencode")

    assert '"type": "local"' in capsys.readouterr().out
