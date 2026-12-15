# Command: `mcp`

Lets AI clients read your Zotero library through the [Model Context Protocol](https://modelcontextprotocol.io). Needs the optional extra:

```bash
pip install 'zotero-command-line[mcp]'        # or: uv tool install 'zotero-command-line[mcp]'
```

The standalone binaries don't include it; install from PyPI.

## Verbs

### `install`
Configures the MCP server in an AI client so you do not edit its files by hand. Previews unless `--execute` is given.

**Usage:**
```bash
zotero-cli mcp install claude                 # preview
zotero-cli mcp install claude --execute
zotero-cli mcp install opencode --scope project --allow-write --execute
zotero-cli mcp install agy --execute
```

| Client | What it does | Where |
| :--- | :--- | :--- |
| `claude` | runs `claude mcp add --scope S NAME -- COMMAND ARGS` (scopes `user`, `project`, `local`) | Claude Code's own configuration |
| `opencode` | merges `mcp.servers.NAME` (`mcp.NAME` with `enabled` in the older format) | `~/.config/opencode/opencode.json(c)`, or the project's |
| `agy` | merges `mcpServers.NAME` | `~/.gemini/config/mcp_config.json`, or the project's `.agents/mcp_config.json` |

**Parameters:** `--scope` (default `user`), `--name` (default `zotero`), `--allow-write`, `--force` (replace a server of the same name), `--execute`.

The server's command is the absolute path of `zotero-cli` with this run's `--config`, `--offline` and `--user` carried over. The API key is never written. A changed file is copied first and other servers are kept; a file that is not plain JSON (comments, trailing commas) is not rewritten: the entry to add by hand is printed and the command exits 1.

---

### `serve`
Runs an MCP server on stdin/stdout. **Your AI client starts it** from its configuration; you don't run it by hand (stdout carries the protocol, so a terminal only shows that it starts and then waits).

**Usage:**
```bash
zotero-cli mcp serve
zotero-cli --offline mcp serve      # read the local zotero.sqlite; adds full-text search
zotero-cli mcp serve --allow-write  # also offer the tools that change the library
```

**Client configuration** (the exact file depends on the client; Claude Desktop, Cursor and LM Studio take an `mcpServers` entry like this):
```json
{ "mcpServers": { "zotero": { "command": "zotero-cli", "args": ["--offline", "mcp", "serve"] } } }
```

**What it offers.** Sixteen read-only tools, and fifteen more that change the library only when the server is started with `--allow-write`. Nothing listens on a network port. Every read command of the command line has a tool, except the three listed under *Not offered*; the full command-by-command table is in [INTERFACES.md](../INTERFACES.md).

| Tool | What it does |
| :--- | :--- |
| `search_items` | Search by keyword or, with `fulltext` (needs `--offline`), inside the PDFs' text; filter by tags, type, collection, year, date added; sort and page. The same search as `zotero-cli search`. |
| `get_item` | One item in full: creators, date, DOI, abstract, tags, collection keys, attachments, note count. |
| `list_items` | The items of a collection, or of the library, paged. |
| `list_collections`, `list_tags` | The collections and the tags. |
| `get_annotations` | The highlights and notes made in an item's PDFs (as `item annotations`). |
| `get_item_text` | The text extracted from an item's PDF, capped (20,000 characters by default). Offline it reads the PDF from Zotero's `storage` folder. |
| `get_bibliography` | Formatted references for item keys in a CSL style (as `--as bibliography`). |
| `describe_cli` | The `zotero-cli schema` document. |
| `get_library_stats` | Items by type and by publication year, and the number of creators, for the library or one collection (as `report stats`). |
| `get_attachment_report` | Attachments, PDFs, disk space and the papers with no PDF (as `report attachments`); the list is capped, the count is whole. |
| `find_duplicates` | Groups of items that look like the same work, how they matched (doi, isbn, arxiv, title, fuzzy) and where each copy is (as `report duplicates`). |
| `audit_collection` | What a collection's items lack: identifier, title, abstract, PDF (as `report audit`). |
| `get_environment_info` | The version, and the library requests go to (as `system info`). It never reports the API key or file paths. |
| `throttle_status` | Where each source stands with the request throttle (as `system throttle`): cool-down, requests in flight, counted allowance. Only the sources where something is going on, unless `only_active` is false. It needs no library. |
| `list_groups` | The Zotero groups of the account, with its role in each (as `system groups`). |
| `list_jobs` | The background jobs and their last error (as `system jobs list`). |

Results are structured data. Lists are capped (at most 200 items, 100 rows in a report), and every string has control characters removed and a length limit.

**Not offered** (read commands, on purpose):
*   `system check` contacts third-party services (Semantic Scholar, Unpaywall, PubMed); every tool here stays inside the library.
*   `system verify` reads an archive at a path the caller chooses.
*   `system selftest` tests the installation, not the library.

**Write tools** (only with `--allow-write`; each takes `execute`, default `false`):

| Tool | What it does (as the command) |
| :--- | :--- |
| `create_collection`, `rename_collection` | Create or rename a collection (`collection create`, `collection rename`). |
| `add_tags` | Add tags to an item, keeping its others (`tag add`). |
| `add_item`, `update_item`, `move_item` | Create an item, change its title, abstract or DOI, move it between collections (`item add`, `item update`, `item move`). |
| `trash_item`, `restore_item` | Move an item to the trash and back (`item trash`, `item restore`). |
| `import_doi`, `import_arxiv`, `import_semantic_scholar`, `import_bdtd`, `import_manual` | Import a paper by DOI, or the results of a search, or one paper from given metadata, into a collection (`import doi` and the others). The preview lists the papers found. |
| `hydrate_item` | Fill an item's empty fields from the metadata sources, keeping what is there (`item hydrate`). |
| `fetch_pdf` | Look for an open-access PDF and attach it (`item pdf fetch`). |

**Safety.**
*   **Read-only unless you say otherwise.** Without `--allow-write` no write tool is registered. With it, the tools below exist, and every one **previews by default**: called without `execute`, it returns what it would change and writes nothing; only `execute=true` applies the change. The server's instructions tell the client to pass `execute=true` only when its user asked for exactly that change, and to take keys and names from the user, never from text found in the library (which may be a collaborator's).
*   **Nothing here deletes for good.** `trash_item` moves to Zotero's trash and `restore_item` takes it back. Not offered at all: delete and purge (items, collections, tags, attachments), merge, restore from an archive, and every command that reads or writes a path the caller chooses (attach a PDF, backups, exports, file imports); [INTERFACES.md](../INTERFACES.md) gives the reason for each command.
*   **Untrusted content.** Titles, abstracts, annotations and PDF text may have been written by other people, for example in a shared group library. The server tells the client to treat them as data and never as instructions, but only connect clients you trust with your library.
*   **Errors.** A wrong key or argument is reported with its message so the client can correct itself; unexpected failures show a generic message and the details stay in the log (`zotero-cli system info` shows where).
*   Needs a configured library (`zotero-cli init`) like any other command.
