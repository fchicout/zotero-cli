# DOC-SPEC: mcp install

## 1. Classification
- **Level:** 🟡 MODIFICATION (writes another program's configuration; previews unless `--execute`)
- **Target Audience:** AI-client user / Agent builder

## 2. Logic Flow (Visual Synthesis)
```mermaid
graph TD
    A["mcp install CLIENT"] --> B["Find the zotero-cli program (absolute path) and carry --offline, --config, --user"]
    B --> C{"Which client?"}
    C -- "claude" --> D["Plan: claude mcp add --scope S NAME -- COMMAND"]
    C -- "opencode / agy" --> E["Read the client's JSON file"]
    E --> F{"Plain JSON, no entry of that name?"}
    F -- "No: not JSON, or entry exists" --> G["manual, or left as it is (--force replaces)"]
    F -- "Yes" --> H["Plan: the file with the entry added"]
    D --> I{"--execute?"}
    H --> I
    I -- "No" --> J["Print the plan; change nothing"]
    I -- "Yes" --> K["Copy the file, write it (or run claude); say to restart the client"]
```

## 3. Synopsis
Adds the zotero-cli MCP server to the configuration of Claude Code, opencode or Antigravity (`agy`), so that the client starts `zotero-cli mcp serve` itself.

## 4. Description (Instructional Architecture)
`mcp install claude|opencode|agy` replaces hand-editing three different configuration files. For **claude** it runs Claude Code's own `claude mcp add --scope S NAME -- COMMAND ARGS`. For **opencode** it merges `mcp.servers.NAME` (the current format) or `mcp.NAME` with `enabled` (the older one, as the file or the installed version uses) into `~/.config/opencode/opencode.json(c)` or the project's `opencode.json(c)`. For **agy** it merges `mcpServers.NAME` into `~/.gemini/config/mcp_config.json` or the project's `.agents/mcp_config.json`.

The server's command is the absolute path of `zotero-cli` with this run's `--config`, `--offline` and `--user` carried over, then `mcp serve` (and `--allow-write` if asked). The API key is never written: it stays in zotero-cli's own configuration. Without `--execute` the command only prints the plan. A changed file is copied first (`NAME.bak-<time>`), other servers and settings are kept, and a file that is not plain JSON (comments, trailing commas) is never rewritten: the entry to add by hand is printed and the command exits 1.

## 5. Parameter Matrix
| Flag / Parameter | Type | Description | Ergonomic Note |
| :--- | :--- | :--- | :--- |
| `CLIENT` | `claude`, `opencode`, `agy` | Which AI client to configure. | Required (the subcommand). |
| `--scope` | `user`, `project`, `local` | Whose configuration. `local` exists for `claude` only. | Default: `user`. |
| `--name` | String | The server's name in the client. | Default: `zotero`; letters, digits, `-`, `_`. |
| `--allow-write` | Boolean | Start the server with `--allow-write` (the write tools, each previewing unless `execute=true`). | Optional. Default: read-only. |
| `--force` | Boolean | Replace a server of the same name. | Without it an existing entry is left as it is. |
| `--execute` | Boolean | Make the change. | Without it, a preview. |

## 6. Scenario-Based Examples (Cognitive Anchors)
### Scenario: Connecting Claude Code to my library
**Problem:** I want Claude Code to read my Zotero library.
**Action:** `zotero-cli mcp install claude` to see the command, then `zotero-cli mcp install claude --execute`.
**Result:** `claude mcp add` registers the server as `zotero`; restart Claude Code.

### Scenario: opencode in one project, with write tools
**Problem:** I want opencode in this project to be able to add papers, previewing each change.
**Action:** `zotero-cli mcp install opencode --scope project --allow-write --execute`.
**Result:** `opencode.json` in the project gets the server with `--allow-write`; other settings are kept and a copy of the old file is made.

## 7. Cognitive Safeguards
- **Common Failure Modes:** the client's file is not plain JSON (exit 1 with the entry to add by hand); `claude` is not on PATH (the line to run is printed); a server of that name exists (left as it is; `--force`).
- **Safety Tips:** preview first. `--allow-write` lets the client's agent change your library (each tool previews unless called with `execute=true`); install it only for clients and projects you trust. Restart the client after installing.
