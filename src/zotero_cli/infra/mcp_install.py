"""Puts the zotero-cli MCP server into an AI client's own configuration (Issue #787).

`plan()` works out what to do and writes nothing; `apply()` does it. Three clients:

- **claude** (Claude Code): runs its own `claude mcp add --scope S NAME -- COMMAND ARGS`, so
  `~/.claude.json` is never edited by hand.
- **opencode**: merges the server into `~/.config/opencode/opencode.json(c)` (or the project's
  `opencode.json(c)`): `mcp.servers.NAME` in the current format, `mcp.NAME` with `enabled` in
  the older one, whichever the file uses (or the installed version, for a file with no server).
- **agy** (Antigravity): merges `mcpServers.NAME` into `~/.gemini/config/mcp_config.json` (or
  the project's `.agents/mcp_config.json`).

A file that is not plain JSON (comments, trailing commas) is not rewritten: the plan is "manual"
and says what to add. Other servers and keys are kept, an existing copy is made first, and an
entry of the same name is replaced only when asked. Nothing secret is written: the API key
stays in zotero-cli's own configuration."""

import json
import os
import re
import shlex
import shutil
import subprocess  # nosec B404 - runs the client's own `claude mcp` command, with a list, no shell
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from zotero_cli.core.exceptions import UsageError, ZoteroCliError

CLIENTS = ("claude", "opencode", "agy")
FILE_SCOPES = ("user", "project")
CLAUDE_SCOPES = ("user", "project", "local")
OPENCODE_SCHEMA = "https://opencode.ai/config.json"

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass(frozen=True)
class ServerCommand:
    """How a client starts the server."""

    command: str
    args: List[str] = field(default_factory=list)

    @property
    def argv(self) -> List[str]:
        return [self.command, *self.args]


def server_command(
    *,
    allow_write: bool = False,
    offline: bool = False,
    config_path: Optional[Path] = None,
    force_user: bool = False,
    executable: Optional[str] = None,
) -> ServerCommand:
    """The command that starts `mcp serve`, with the global options of this run carried over
    and an absolute path for the program (a client does not start with your shell's PATH)."""
    program = executable or shutil.which("zotero-cli") or str(Path(sys.argv[0]).resolve())
    args: List[str] = []
    if config_path is not None:
        args += ["--config", str(config_path)]
    if offline:
        args.append("--offline")
    if force_user:
        args.append("--user")
    args += ["mcp", "serve"]
    if allow_write:
        args.append("--allow-write")
    return ServerCommand(str(Path(program).absolute()), args)


@dataclass
class InstallPlan:
    client: str
    scope: str
    name: str
    # add: nothing of that name yet; replace: one exists and --force; exists: one exists, left
    # as it is; manual: this tool cannot make the change, `snippet` says what to do by hand.
    action: str
    target: str  # the file, or the command line, it works on
    entry: Optional[Dict[str, Any]] = None
    path: Optional[Path] = None
    document: Optional[Dict[str, Any]] = None  # the whole file after the change
    argvs: List[List[str]] = field(default_factory=list)  # commands to run, in order
    snippet: str = ""
    note: str = ""

    @property
    def changes_something(self) -> bool:
        return self.action in ("add", "replace")


class McpInstaller:
    def __init__(
        self,
        home: Path,
        cwd: Path,
        which: Callable[[str], Optional[str]] = shutil.which,
        run: Runner = subprocess.run,
    ):
        self.home, self.cwd, self._which, self._run = home, cwd, which, run

    # ---- planning --------------------------------------------------------------------------

    def plan(
        self,
        client: str,
        server: ServerCommand,
        scope: str = "user",
        name: str = "zotero",
        force: bool = False,
    ) -> InstallPlan:
        if client not in CLIENTS:
            raise UsageError(f"Unknown client '{client}'; choose one of: {', '.join(CLIENTS)}.")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise UsageError("The server name may use letters, digits, '-' and '_' (at most 64).")
        allowed = CLAUDE_SCOPES if client == "claude" else FILE_SCOPES
        if scope not in allowed:
            raise UsageError(f"{client} supports the scopes: {', '.join(allowed)}.")
        if client == "claude":
            return self._plan_claude(server, scope, name, force)
        if client == "opencode":
            return self._plan_opencode(server, scope, name, force)
        return self._plan_agy(server, scope, name, force)

    def _plan_claude(
        self, server: ServerCommand, scope: str, name: str, force: bool
    ) -> InstallPlan:
        add = ["claude", "mcp", "add", "--scope", scope, name, "--", *server.argv]
        line = shlex.join(add)
        if not self._which("claude"):
            return InstallPlan(
                "claude",
                scope,
                name,
                "manual",
                line,
                snippet=line,
                note="The `claude` command is not installed or not on PATH: run this line where it is.",
            )
        exists = (
            self._run(
                ["claude", "mcp", "get", name], capture_output=True, text=True, timeout=30
            ).returncode
            == 0
        )
        if exists and not force:
            return InstallPlan(
                "claude",
                scope,
                name,
                "exists",
                line,
                note=f"Claude Code already has a server named '{name}'; --force replaces it.",
            )
        argvs = [["claude", "mcp", "remove", "--scope", scope, name]] if exists else []
        return InstallPlan(
            "claude", scope, name, "replace" if exists else "add", line, argvs=[*argvs, add]
        )

    def _plan_agy(self, server: ServerCommand, scope: str, name: str, force: bool) -> InstallPlan:
        path = (
            self.home / ".gemini" / "config" / "mcp_config.json"
            if scope == "user"
            else self.cwd / ".agents" / "mcp_config.json"
        )
        entry: Dict[str, Any] = {"command": server.command, "args": list(server.args)}
        return self._merge(path, "agy", scope, name, force, entry, ("mcpServers",), "mcpServers")

    def _plan_opencode(
        self, server: ServerCommand, scope: str, name: str, force: bool
    ) -> InstallPlan:
        base = self.home / ".config" / "opencode" if scope == "user" else self.cwd
        path = next(
            (base / n for n in ("opencode.jsonc", "opencode.json") if (base / n).exists()),
            base / "opencode.json",
        )
        document, problem = self._read(path)
        command = server.argv
        legacy = self._opencode_is_legacy(document)
        entry: Dict[str, Any] = {"type": "local", "command": command}
        if legacy:
            entry["enabled"] = True
        keys = ("mcp",) if legacy else ("mcp", "servers")
        plan = self._merge(
            path,
            "opencode",
            scope,
            name,
            force,
            entry,
            keys,
            "mcp",
            document=document,
            problem=problem,
        )
        if plan.document is not None and not path.exists():
            plan.document = {"$schema": OPENCODE_SCHEMA, **plan.document}
        return plan

    def _opencode_is_legacy(self, document: Optional[Dict[str, Any]]) -> bool:
        """The older format has the servers directly under `mcp` (with `enabled`); the current
        one under `mcp.servers`. A file with servers shows which; an empty one is judged by the
        installed version."""
        mcp = (document or {}).get("mcp")
        if isinstance(mcp, dict) and mcp:
            return "servers" not in mcp
        if not self._which("opencode"):
            return False
        try:
            out = self._run(["opencode", "--version"], capture_output=True, text=True, timeout=15)
            found = re.search(r"(\d+)\.\d+", out.stdout or "")
            return found is not None and int(found.group(1)) < 2
        except (OSError, subprocess.SubprocessError):
            return False

    # ---- JSON files ------------------------------------------------------------------------

    @staticmethod
    def _read(path: Path) -> "tuple[Optional[Dict[str, Any]], str]":
        """(the document, "") or (None, why this tool will not rewrite the file)."""
        if not path.exists():
            return {}, ""
        text = path.read_text(encoding="utf-8")
        if not text.strip():
            return {}, ""
        try:
            data = json.loads(text)
        except ValueError:
            return (
                None,
                "it is not plain JSON (comments, trailing commas or damage), so it is not rewritten",
            )
        if not isinstance(data, dict):
            return None, "its top level is not an object"
        return data, ""

    def _merge(
        self,
        path: Path,
        client: str,
        scope: str,
        name: str,
        force: bool,
        entry: Dict[str, Any],
        keys: Sequence[str],
        top: str,
        document: Optional[Dict[str, Any]] = None,
        problem: str = "",
    ) -> InstallPlan:
        if document is None and not problem:
            document, problem = self._read(path)
        snippet = json.dumps(self._nest(keys, name, entry), indent=2)
        if document is None:
            return InstallPlan(
                client,
                scope,
                name,
                "manual",
                str(path),
                entry,
                path,
                snippet=snippet,
                note=f"{path} is not rewritten: {problem}. Add this to it:",
            )
        node: Any = document
        for key in keys:
            child = node.get(key)
            if child is None:
                child = node[key] = {}
            if not isinstance(child, dict):
                return InstallPlan(
                    client,
                    scope,
                    name,
                    "manual",
                    str(path),
                    entry,
                    path,
                    snippet=snippet,
                    note=f"'{key}' in {path} is not an object, so the file is not rewritten. Add this to it:",
                )
            node = child
        exists = name in node
        if exists and not force:
            return InstallPlan(
                client,
                scope,
                name,
                "exists",
                str(path),
                entry,
                path,
                note=f"{path} already has a server named '{name}'; --force replaces it.",
            )
        node[name] = entry
        return InstallPlan(
            client,
            scope,
            name,
            "replace" if exists else "add",
            str(path),
            entry,
            path,
            document=document,
        )

    @staticmethod
    def _nest(keys: Sequence[str], name: str, entry: Dict[str, Any]) -> Dict[str, Any]:
        result: Dict[str, Any] = {name: entry}
        for key in reversed(keys):
            result = {key: result}
        return result

    # ---- doing it --------------------------------------------------------------------------

    def apply(self, plan: InstallPlan) -> str:
        """Carries the plan out; returns what was done. `manual` raises, with the snippet."""
        if plan.action == "exists":
            return plan.note
        if plan.action == "manual":
            raise ZoteroCliError(f"{plan.note}\n{plan.snippet}")
        if plan.argvs:
            for argv in plan.argvs:
                done = self._run(argv, capture_output=True, text=True, timeout=60)
                if done.returncode != 0:
                    detail = (done.stderr or done.stdout or "").strip().splitlines()[:3]
                    raise ZoteroCliError(
                        f"`{shlex.join(argv)}` failed: {' '.join(detail) or done.returncode}"
                    )
            return f"Ran: {plan.target}"
        assert plan.path is not None and plan.document is not None  # nosec B101 - a file plan has both
        return self._write(plan.path, plan.document)

    @staticmethod
    def _write(path: Path, document: Dict[str, Any]) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        backup = ""
        mode = 0o600
        if path.exists():
            mode = path.stat().st_mode & 0o777
            copy = path.with_name(f"{path.name}.bak-{time.strftime('%Y%m%d%H%M%S')}")
            shutil.copy2(path, copy)
            backup = f" (the previous file is kept as {copy.name})"
        temp = path.with_name(f".{path.name}.tmp")
        temp.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
        os.chmod(temp, mode)
        os.replace(temp, path)
        return f"Wrote {path}{backup}."
