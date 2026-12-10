"""Issue #787: `mcp install` writes the server into a client's configuration safely.

Every test works in a temporary home and project; the real client configurations are never read."""

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from zotero_cli.core.exceptions import UsageError, ZoteroCliError
from zotero_cli.infra.mcp_install import McpInstaller, ServerCommand, server_command

SERVER = ServerCommand("/opt/bin/zotero-cli", ["mcp", "serve"])


class Shell:
    """Stands in for the programs the installer runs, and records what it was asked to run."""

    def __init__(
        self, installed: Optional[List[str]] = None, existing: bool = False, opencode: str = "2.4.6"
    ):
        self.installed = installed or []
        self.existing = existing
        self.opencode_version = opencode
        self.ran: List[List[str]] = []
        self.fail_on: Optional[str] = None

    def which(self, name: str) -> Optional[str]:
        return f"/usr/bin/{name}" if name in self.installed else None

    def run(self, argv: List[str], **kwargs: Any) -> "subprocess.CompletedProcess[str]":
        self.ran.append(argv)
        if argv[:3] == ["claude", "mcp", "get"]:
            return subprocess.CompletedProcess(argv, 0 if self.existing else 1, "", "")
        if argv[:2] == ["opencode", "--version"]:
            return subprocess.CompletedProcess(argv, 0, f"{self.opencode_version}\n", "")
        if self.fail_on and self.fail_on in argv:
            return subprocess.CompletedProcess(argv, 1, "", "boom: not allowed")
        return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def dirs(tmp_path: Path) -> Dict[str, Path]:
    home, project = tmp_path / "home", tmp_path / "project"
    home.mkdir()
    project.mkdir()
    return {"home": home, "project": project}


def installer(dirs: Dict[str, Path], shell: Optional[Shell] = None) -> McpInstaller:
    shell = shell or Shell()
    return McpInstaller(dirs["home"], dirs["project"], which=shell.which, run=shell.run)  # type: ignore[arg-type]


def read(path: Path) -> Dict[str, Any]:
    document: Dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return document


# --- the command a client starts ---------------------------------------------------------------


def test_the_server_command_is_absolute_and_carries_this_runs_options(tmp_path):
    command = server_command(
        allow_write=True,
        offline=True,
        config_path=tmp_path / "c.toml",
        force_user=True,
        executable="/opt/bin/zotero-cli",
    )

    assert command.command == "/opt/bin/zotero-cli"
    assert command.args == [
        "--config",
        str(tmp_path / "c.toml"),
        "--offline",
        "--user",
        "mcp",
        "serve",
        "--allow-write",
    ]


def test_a_plain_server_command_is_just_mcp_serve():
    assert server_command(executable="/x/zotero-cli").args == ["mcp", "serve"]


def test_a_relative_program_is_made_absolute():
    assert os.path.isabs(server_command(executable="zotero-cli").command)


# --- agy -----------------------------------------------------------------------------------------


def test_agy_creates_the_file_with_the_entry(dirs):
    plan = installer(dirs).plan("agy", SERVER)

    assert plan.action == "add"
    assert plan.path == dirs["home"] / ".gemini" / "config" / "mcp_config.json"
    assert plan.document == {
        "mcpServers": {"zotero": {"command": "/opt/bin/zotero-cli", "args": ["mcp", "serve"]}}
    }


def test_a_preview_writes_nothing(dirs):
    plan = installer(dirs).plan("agy", SERVER)

    assert plan.path is not None
    assert not plan.path.exists()


def test_agy_keeps_other_servers_and_settings_and_copies_the_file_first(dirs):
    path = dirs["home"] / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"other": 1, "mcpServers": {"ai-memory": {"serverUrl": "https://x"}}})
    )
    os.chmod(path, 0o600)
    tool = installer(dirs)

    message = tool.apply(tool.plan("agy", SERVER))

    data = read(path)
    assert data["other"] == 1
    assert data["mcpServers"]["ai-memory"] == {"serverUrl": "https://x"}
    assert data["mcpServers"]["zotero"]["command"] == "/opt/bin/zotero-cli"
    [backup] = list(path.parent.glob("mcp_config.json.bak-*"))
    assert json.loads(backup.read_text())["mcpServers"] == {"ai-memory": {"serverUrl": "https://x"}}
    assert "kept as" in message
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_an_existing_entry_is_left_alone_unless_forced(dirs):
    path = dirs["home"] / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"mcpServers": {"zotero": {"command": "old"}}}))
    tool = installer(dirs)

    kept = tool.plan("agy", SERVER)
    forced = tool.plan("agy", SERVER, force=True)

    assert kept.action == "exists"
    assert tool.apply(kept) == kept.note
    assert read(path)["mcpServers"]["zotero"] == {"command": "old"}
    assert forced.action == "replace"
    tool.apply(forced)
    assert read(path)["mcpServers"]["zotero"]["command"] == "/opt/bin/zotero-cli"


def test_agy_project_scope_uses_the_projects_agents_folder(dirs):
    plan = installer(dirs).plan("agy", SERVER, scope="project")

    assert plan.path == dirs["project"] / ".agents" / "mcp_config.json"


def test_a_file_with_comments_is_never_rewritten(dirs):
    path = dirs["home"] / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    original = '{\n  // my servers\n  "mcpServers": {}\n}\n'
    path.write_text(original)
    tool = installer(dirs)
    plan = tool.plan("agy", SERVER)

    assert plan.action == "manual"
    assert '"zotero"' in plan.snippet
    with pytest.raises(ZoteroCliError, match="not plain JSON|not rewritten"):
        tool.apply(plan)
    assert path.read_text() == original


@pytest.mark.parametrize("content", ["[1, 2]", '{"mcpServers": []}'])
def test_a_file_of_the_wrong_shape_is_never_rewritten(dirs, content):
    path = dirs["home"] / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text(content)

    assert installer(dirs).plan("agy", SERVER).action == "manual"
    assert path.read_text() == content


def test_an_empty_file_is_treated_as_new(dirs):
    path = dirs["home"] / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    path.write_text("  \n")

    assert installer(dirs).plan("agy", SERVER).action == "add"


def test_no_api_key_is_ever_in_the_written_entry(dirs):
    plan = installer(dirs).plan("agy", server_command(executable="/x/zotero-cli"))

    assert "key" not in json.dumps(plan.document).lower()


# --- opencode --------------------------------------------------------------------------------------


def test_opencode_new_file_uses_the_current_format_with_the_schema(dirs):
    tool = installer(dirs, Shell(installed=["opencode"], opencode="2.4.6"))
    plan = tool.plan("opencode", SERVER)

    assert plan.path == dirs["home"] / ".config" / "opencode" / "opencode.json"
    assert plan.document == {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "servers": {
                "zotero": {"type": "local", "command": ["/opt/bin/zotero-cli", "mcp", "serve"]}
            }
        },
    }


def test_opencode_new_file_with_an_old_version_uses_the_older_format(dirs):
    tool = installer(dirs, Shell(installed=["opencode"], opencode="1.14.2"))

    plan = tool.plan("opencode", SERVER)

    assert plan.document is not None
    assert plan.document["mcp"] == {
        "zotero": {
            "type": "local",
            "command": ["/opt/bin/zotero-cli", "mcp", "serve"],
            "enabled": True,
        }
    }


def test_opencode_not_installed_defaults_to_the_current_format(dirs):
    plan = installer(dirs, Shell(installed=[])).plan("opencode", SERVER)

    assert plan.document is not None
    assert "servers" in plan.document["mcp"]


def test_opencode_follows_the_format_the_file_already_uses(dirs):
    base = dirs["home"] / ".config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.json").write_text(
        json.dumps({"mcp": {"other": {"type": "local", "command": ["x"], "enabled": True}}})
    )

    plan = installer(dirs, Shell(installed=["opencode"], opencode="2.4.6")).plan("opencode", SERVER)

    assert plan.document is not None
    assert set(plan.document["mcp"]) == {
        "other",
        "zotero",
    }  # the older format, beside the existing server


def test_opencode_joins_an_existing_servers_section(dirs):
    base = dirs["home"] / ".config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.json").write_text(
        json.dumps({"mcp": {"servers": {"other": {"type": "local", "command": ["x"]}}}})
    )

    plan = installer(dirs, Shell(installed=["opencode"], opencode="1.0.0")).plan("opencode", SERVER)

    assert plan.document is not None
    assert set(plan.document["mcp"]["servers"]) == {"other", "zotero"}


def test_opencode_prefers_the_jsonc_file_that_exists_and_edits_it_when_plain(dirs):
    base = dirs["home"] / ".config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.jsonc").write_text(json.dumps({"$schema": "https://opencode.ai/config.json"}))
    tool = installer(dirs)

    plan = tool.plan("opencode", SERVER)
    tool.apply(plan)

    assert plan.path == base / "opencode.jsonc"
    assert read(base / "opencode.jsonc")["mcp"]["servers"]["zotero"]["type"] == "local"
    assert not (base / "opencode.json").exists()


def test_opencode_jsonc_with_comments_is_manual(dirs):
    base = dirs["home"] / ".config" / "opencode"
    base.mkdir(parents=True)
    (base / "opencode.jsonc").write_text('{\n  // keep\n  "model": "x",\n}\n')

    plan = installer(dirs).plan("opencode", SERVER)

    assert plan.action == "manual"
    assert '"servers"' in plan.snippet


def test_opencode_project_scope_uses_the_project_file(dirs):
    plan = installer(dirs).plan("opencode", SERVER, scope="project")

    assert plan.path == dirs["project"] / "opencode.json"


# --- claude -----------------------------------------------------------------------------------------


def test_claude_adds_with_its_own_command(dirs):
    shell = Shell(installed=["claude"])
    tool = installer(dirs, shell)
    plan = tool.plan("claude", SERVER, scope="project", name="zot")

    assert plan.action == "add"
    assert plan.argvs == [
        [
            "claude",
            "mcp",
            "add",
            "--scope",
            "project",
            "zot",
            "--",
            "/opt/bin/zotero-cli",
            "mcp",
            "serve",
        ]
    ]
    tool.apply(plan)
    assert shell.ran[-1] == plan.argvs[0]


def test_claude_without_the_program_says_what_to_run(dirs):
    plan = installer(dirs, Shell(installed=[])).plan("claude", SERVER)

    assert plan.action == "manual"
    assert plan.snippet.startswith("claude mcp add --scope user zotero -- ")


def test_claude_with_an_existing_server_is_left_alone_unless_forced(dirs):
    shell = Shell(installed=["claude"], existing=True)
    tool = installer(dirs, shell)

    kept = tool.plan("claude", SERVER)
    forced = tool.plan("claude", SERVER, force=True)

    assert kept.action == "exists"
    assert forced.action == "replace"
    assert [a[:3] for a in forced.argvs] == [["claude", "mcp", "remove"], ["claude", "mcp", "add"]]


def test_a_failing_claude_command_is_an_error_with_its_message(dirs):
    shell = Shell(installed=["claude"])
    shell.fail_on = "add"
    tool = installer(dirs, shell)
    plan = tool.plan("claude", SERVER)

    with pytest.raises(ZoteroCliError, match="boom"):
        tool.apply(plan)


# --- arguments ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("client", "scope", "name"),
    [
        ("vim", "user", "zotero"),
        ("agy", "local", "zotero"),
        ("opencode", "global", "zotero"),
        ("agy", "user", "bad name!"),
        ("agy", "user", ""),
    ],
)
def test_bad_arguments_are_usage_errors(dirs, client, scope, name):
    tool = installer(dirs)

    with pytest.raises(UsageError):
        tool.plan(client, SERVER, scope=scope, name=name)


def test_claude_accepts_the_local_scope(dirs):
    assert (
        installer(dirs, Shell(installed=["claude"])).plan("claude", SERVER, scope="local").action
        == "add"
    )
