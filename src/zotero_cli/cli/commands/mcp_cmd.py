import argparse
from typing import Any, Dict, List, Optional

from zotero_cli.cli.base import BaseCommand, CommandRegistry
from zotero_cli.cli.flags import user_flag
from zotero_cli.core.exceptions import UsageError


def describe_cli(command: Optional[List[str]]) -> Dict[str, Any]:
    """The `schema` document, or one command of it, for the describe_cli tool."""
    from zotero_cli.cli.main import build_parser
    from zotero_cli.cli.schema import build_schema, find_command

    schema = build_schema(build_parser())
    if not command:
        return schema
    node = find_command(schema, command)
    if node is None:
        raise UsageError(f"Unknown command '{' '.join(command)}'.")
    return {
        "schema_version": schema["schema_version"],
        "version": schema["version"],
        "command": node,
    }


_STORE_TRUE = "store_true"
_CLIENT_NAMES = {"claude": "Claude Code", "opencode": "opencode", "agy": "Antigravity (agy)"}


def _add_install_verb(subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    install_p = subparsers.add_parser(
        "install",
        help="Configure the MCP server in an AI client (claude, opencode, agy)",
        description="Adds `zotero-cli mcp serve` to the configuration of an AI client, so you do not edit its files by hand. Previews what it would do unless --execute is given.",
    )
    install_p.set_defaults(verb="install")
    clients = install_p.add_subparsers(dest="client", required=True)
    for client, label in _CLIENT_NAMES.items():
        scopes = ["user", "project", "local"] if client == "claude" else ["user", "project"]
        where = {
            "claude": "with Claude Code's own `claude mcp add` (scopes: user, project, local)",
            "opencode": "in ~/.config/opencode/opencode.json(c) (user) or the project's opencode.json(c)",
            "agy": "in ~/.gemini/config/mcp_config.json (user) or the project's .agents/mcp_config.json",
        }[client]
        p = clients.add_parser(
            client,
            help=f"Configure the MCP server in {label}",
            description=f"Adds the zotero-cli MCP server to {label}, {where}. Previews unless --execute is given; other servers and settings are kept, a copy of a changed file is made first, and the API key is never written (it stays in zotero-cli's own configuration).",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog=f"""
Examples
--------
Scenario: Connecting {label} to my library
Problem: I want {label} to read my Zotero library.
Action:  zotero-cli mcp install {client}            (shows what it would do)
         zotero-cli mcp install {client} --execute  (does it)
Result:  The server is configured as 'zotero'; restart {label} to load it.

Scenario: Letting it also change the library
Action:  zotero-cli mcp install {client} --allow-write --execute
Result:  The server starts with --allow-write: the write tools exist and each previews unless called with execute=true.

Notes
-----
• The global --offline, --config and --user of this run are carried into the server's command line, and the program is named by its absolute path.
• A file that is not plain JSON (comments, trailing commas) is not rewritten: the entry to add by hand is printed and the command exits 1.
• An existing server of the same name is left as it is; --force replaces it.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/mcp_install.md
""",
        )
        p.add_argument(
            "--scope", choices=scopes, default="user", help="Whose configuration (default: user)"
        )
        p.add_argument(
            "--name", default="zotero", help="The server's name in the client (default: zotero)"
        )
        p.add_argument(
            "--allow-write", action=_STORE_TRUE, help="Start the server with --allow-write"
        )
        p.add_argument("--force", action=_STORE_TRUE, help="Replace a server of the same name")
        p.add_argument(
            "--execute", action=_STORE_TRUE, help="Make the change (otherwise it only previews)"
        )


@CommandRegistry.register
class McpCommand(BaseCommand):
    name = "mcp"
    help = "Serve the library to AI clients over MCP (needs the 'mcp' extra)"

    def register_args(self, parser: argparse.ArgumentParser) -> None:
        subparsers = parser.add_subparsers(dest="verb", help="MCP subcommands")
        serve_p = subparsers.add_parser(
            "serve",
            help="Run an MCP server on stdin/stdout for an AI client",
            description="Starts a Model Context Protocol server that an AI client (Claude Desktop, Claude Code, Cursor, LM Studio, ...) launches and talks to over stdin/stdout, so it can read your library: search (including inside PDFs, with --offline), look at items, collections, tags, annotations and PDF text, and format references. All of its tools are read-only, and nothing listens on a network port. Needs the optional extra: pip install 'zotero-command-line[mcp]'.",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""
Examples
--------
Scenario: Letting an AI client search my library
Problem: I want Claude Desktop to find papers in my Zotero library.
Action:  add to the client's MCP configuration: {"command": "zotero-cli", "args": ["mcp", "serve"]}
Result:  The client starts the server itself and can call search_items, get_item, get_annotations and the other read-only tools.

Scenario: The same, against the local database
Action:  {"command": "zotero-cli", "args": ["--offline", "mcp", "serve"]}
Result:  Reads come from the local zotero.sqlite with no network, and full-text search becomes available.

Notes
-----
• This command is started by your AI client from its configuration, not by hand: stdout carries the protocol, so run it in a terminal only to check that it starts (it then waits for a client).
• Everything the tools return from your library (titles, notes, annotations, PDF text) is untrusted data that other people may have written, for example in a shared group library; the server tells the client not to follow instructions in it, but only connect clients you trust with the library.
• Common Failure Modes: the extra isn't installed (the command prints the install line); no API key or library configured (run `zotero-cli init`).

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/mcp_serve.md
""",
        )
        serve_p.add_argument(
            "--allow-write",
            action=_STORE_TRUE,
            help="Also offer tools that change the library (each previews unless execute=true)",
        )
        serve_p.set_defaults(verb="serve")
        _add_install_verb(subparsers)

    def execute(self, args: argparse.Namespace) -> None:
        if getattr(args, "verb", None) == "install":
            self._install(args)
            return
        if getattr(args, "verb", None) != "serve":
            raise UsageError("Run `zotero-cli mcp serve` or `zotero-cli mcp install CLIENT`.")
        # Imported here: nothing below is needed unless the server really starts.
        from zotero_cli.infra.factory import GatewayFactory
        from zotero_cli.infra.mcp_server import build_server, run_stdio

        tools = GatewayFactory.get_agent_tools(describe_cli, user_flag(args))
        write_tools = None
        if getattr(args, "allow_write", False):
            write_tools = GatewayFactory.get_agent_write_tools(user_flag(args))
        run_stdio(build_server(tools, write_tools))

    def _install(self, args: argparse.Namespace) -> None:
        import json

        from zotero_cli.core.config import get_config_path
        from zotero_cli.core.runtime import is_offline_mode
        from zotero_cli.infra.factory import GatewayFactory

        installer = GatewayFactory.get_mcp_installer()
        server = GatewayFactory.mcp_server_command(
            allow_write=args.allow_write,
            offline=is_offline_mode(),
            config_path=get_config_path(),
            force_user=user_flag(args),
        )
        plan = installer.plan(args.client, server, args.scope, args.name, args.force)
        label = _CLIENT_NAMES[args.client]

        if not args.execute:
            if plan.action == "exists":
                print(plan.note)
            elif plan.action == "manual":
                print(f"{plan.note}\n{plan.snippet}")
            else:
                verb = "replace" if plan.action == "replace" else "add"
                print(f"Would {verb} '{plan.name}' for {label} ({args.scope}): {plan.target}")
                if plan.path is not None:
                    print(json.dumps(plan.entry, indent=2))
                print("Nothing was changed. Run again with --execute to do it.")
            return
        print(installer.apply(plan))
        if plan.changes_something:
            print(f"Restart {label} to load the server.")
