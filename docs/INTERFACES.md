# Interfaces: the CLI, the Python library and MCP

zotero-cli is one piece of software with three faces: **a command line**, **a Python library** and **an MCP server** for AI clients (Claude Code, opencode, agy and others). Each command does its work in one place, a library call that returns data. The command line parses arguments and formats what comes back; the MCP server offers the same calls as tools.

This page says, for every command, which library call does the job and which MCP tool offers it. It is generated from `src/zotero_cli/core/surface.py` and a test keeps it true: a new command without a row fails the tests, every entry point must import, and every MCP tool named must exist. `zotero-cli schema` carries each row too (`library` and `mcp_tool` on every command), so an agent can find the call from the command it knows.

## The mandate

Parity between the three faces is a rule for every change, not a goal for later: a feature is finished only when it is a library call, a command and an MCP tool, or `core/surface.py` records why there is no tool. The accepted reasons are that the command deletes for good, reads or writes a path the caller chooses, changes local state (the job queue, configuration), or is a server. Everything else is offered. A write tool previews unless `execute=true`, and exists only when the server is started with `--allow-write`. `mcp install claude|opencode|agy` puts the server into a client's configuration. [CONTRIBUTING.md](../CONTRIBUTING.md) says what a change must contain; [COMPATIBILITY.md](COMPATIBILITY.md) says the tool names and library entry points are public surface.

## The matrix

<!-- interface-matrix:begin -->
| Command | Effect | Library entry point (`module : callable`) | MCP tool |
| :--- | :--- | :--- | :--- |
| `collection backup` | local | `zotero_cli.core.services.backup_service : BackupService.backup_collection` | not offered: writes a path the caller chooses |
| `collection clean` | write | `zotero_cli.core.services.collection_service : CollectionService.plan_clean` | not offered: deletes for good |
| `collection create` | write | `zotero_cli.core.interfaces : CollectionRepository.create_collection` | `create_collection` |
| `collection delete` | write | `zotero_cli.core.services.collection_service : CollectionService.delete_collection` | not offered: deletes for good |
| `collection export` | local | `zotero_cli.core.services.export_service : ExportService.export_collection` | not offered: writes a path the caller chooses |
| `collection list` | read | `zotero_cli.core.interfaces : CollectionRepository.get_all_collections` | `list_collections` |
| `collection purge` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_collection_assets` | not offered: deletes for good |
| `collection rename` | write | `zotero_cli.core.interfaces : CollectionRepository.rename_collection` | `rename_collection` |
| `import arxiv` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | `import_arxiv` |
| `import bdtd` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | `import_bdtd` |
| `import doi` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | `import_doi` |
| `import file` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | not offered: reads a path the caller chooses |
| `import manual` | write | `zotero_cli.core.services.import_service : ImportService.add_manual_paper` | `import_manual` |
| `import semanticscholar` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | `import_semantic_scholar` |
| `init` | local | `zotero_cli.core.config : ConfigManager.update_config` | the wizard is interactive; a program writes the same keys with ConfigManager |
| `item add` | write | `zotero_cli.core.interfaces : ItemRepository.create_generic_item` | `add_item` |
| `item annotations` | read | `zotero_cli.core.interfaces : AttachmentRepository.get_annotations` | `get_annotations` |
| `item delete` | write | `zotero_cli.core.interfaces : ItemRepository.delete_item` | not offered: deletes for good (trash_item is offered) |
| `item export` | local | `zotero_cli.core.services.export_service : ExportService.export_items` | not offered: writes a path the caller chooses (get_bibliography formats references) |
| `item hydrate` | write | `zotero_cli.core.services.enrichment_service : EnrichmentService.hydrate` | `hydrate_item` |
| `item inspect` | read | `zotero_cli.core.interfaces : ItemRepository.get_item` | `get_item` |
| `item list` | read | `zotero_cli.core.interfaces : CollectionRepository.get_items_in_collection` | `list_items` |
| `item merge` | write | `zotero_cli.core.services.merge_service : MergeService.merge` | not offered: merges and deletes items |
| `item move` | write | `zotero_cli.core.services.collection_service : CollectionService.move_item` | `move_item` |
| `item pdf attach` | write | `zotero_cli.core.interfaces : AttachmentRepository.upload_attachment` | not offered: reads a path the caller chooses |
| `item pdf fetch` | local | `zotero_cli.core.services.pdf_finder_service : PDFFinderService.fetch_pdfs` | `fetch_pdf` |
| `item pdf strip` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_item_assets` | not offered: deletes attachments for good |
| `item purge` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_item_assets` | not offered: deletes for good |
| `item restore` | write | `zotero_cli.core.interfaces : ItemRepository.restore_item` | `restore_item` |
| `item transfer` | write | `zotero_cli.core.services.transfer_service : TransferService.transfer_item` | not offered: crosses libraries and can delete the source |
| `item trash` | write | `zotero_cli.core.interfaces : ItemRepository.trash_item` | `trash_item` |
| `item update` | write | `zotero_cli.core.interfaces : ItemRepository.update_item` | `update_item` |
| `mcp install agy` | local | `zotero_cli.infra.mcp_install : McpInstaller.plan` | not offered: it configures other programs, not the library |
| `mcp install claude` | local | `zotero_cli.infra.mcp_install : McpInstaller.plan` | not offered: it configures other programs, not the library |
| `mcp install opencode` | local | `zotero_cli.infra.mcp_install : McpInstaller.plan` | not offered: it configures other programs, not the library |
| `mcp serve` | read | `zotero_cli.infra.mcp_server : build_server` | is itself the MCP server |
| `report attachments` | read | `zotero_cli.core.services.library_report_service : LibraryReportService.attachments` | `get_attachment_report` |
| `report audit` | read | `zotero_cli.core.services.integrity_service : IntegrityService.audit_collection` | `audit_collection` |
| `report duplicates` | read | `zotero_cli.core.services.duplicate_service : DuplicateFinder.compare_collections` | `find_duplicates` |
| `report stats` | read | `zotero_cli.core.services.library_report_service : LibraryReportService.stats` | `get_library_stats` |
| `schema` | read | `zotero_cli.cli.schema : build_schema` | `describe_cli` |
| `search` | read | `zotero_cli.core.services.search_service : SearchService.search` | `search_items` |
| `serve` | read | `zotero_cli.api.main : create_app` | is itself a server (HTTP) |
| `storage checkout` | write | `zotero_cli.core.services.storage_service : StorageService.checkout_items` | not offered: moves files to a path the caller chooses |
| `system backup` | local | `zotero_cli.core.services.backup_service : BackupService.backup_system` | not offered: writes a path the caller chooses |
| `system check` | read | `zotero_cli.core.services.diagnostics_service : DiagnosticsService.run_checks` | not offered: it contacts third-party services, and every MCP tool is closed-world |
| `system demo-sandbox` | write | `zotero_cli.core.services.sandbox_service : SandboxService.create_sandbox` | not offered: a demonstration, not a tool |
| `system groups` | read | `zotero_cli.core.interfaces : ZoteroGateway.get_user_groups` | `list_groups` |
| `system info` | read | `zotero_cli.infra.environment_info : describe_environment` | `get_environment_info` |
| `system jobs list` | read | `zotero_cli.core.services.job_queue_service : JobQueueService.list_jobs` | `list_jobs` |
| `system jobs retry` | local | `zotero_cli.core.services.job_queue_service : JobQueueService.retry_job` | not offered: local queue state, not the library |
| `system jobs run` | write | `zotero_cli.core.services.pdf_finder_service : PDFFinderService.process_jobs` | not offered: runs the local queue worker |
| `system normalize` | local | `zotero_cli.infra.canonical_csv_lib : CanonicalCsvLibGateway.write_file` | not offered: reads and writes paths the caller chooses |
| `system restore` | write | `zotero_cli.core.services.restore_service : RestoreService.restore_archive` | not offered: restores an archive path the caller chooses, and deletes |
| `system selftest` | read | `zotero_cli.core.services.selftest : run_selftest` | not offered: it tests the installation, not the library |
| `system switch` | local | `zotero_cli.core.config : ConfigManager.save_group_context` | not offered: changes the local configuration, not the library |
| `system throttle` | read | `zotero_cli.core.utils.throttle_status : throttle_status` | `throttle_status` |
| `system verify` | read | `zotero_cli.core.services.verify_service : VerifyService.verify_archive` | not offered: it reads an archive path the caller chooses |
| `tag add` | write | `zotero_cli.core.services.tag_service : TagService.add_tags_to_item` | `add_tags` |
| `tag list` | read | `zotero_cli.core.services.tag_service : TagService.list_tags` | `list_tags` |
| `tag purge` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_tags` | not offered: deletes for good |
| `tag remove` | write | `zotero_cli.core.services.tag_service : TagService.remove_tags` | not offered: it removes data (re-adding needs the original list) |
| `tag rename` | write | `zotero_cli.core.services.tag_service : TagService.rename_tags` | not offered: it rewrites tags across many items |
<!-- interface-matrix:end -->

"Effect" is the command's effect in `zotero-cli schema`: `read` changes nothing, `local` writes only a local file or setting, `write` changes the library (and previews first unless `--execute` is passed). A dash in the MCP column means no tool offers the command; the MCP server today has read tools only (see [commands/mcp.md](commands/mcp.md)).

## Using the library

Build services through `GatewayFactory` (`zotero_cli.infra.factory`), which reads the same configuration as the command line; the calls return data and print nothing:

```python
from zotero_cli.infra.factory import GatewayFactory

report = GatewayFactory.get_library_report_service()  # as `zotero-cli report stats|attachments`
stats = report.stats("Reading List")  # LibraryStats
print(stats.to_dict())  # the JSON `report stats --format json` prints
print(report.attachments().to_dict(max_missing=25))  # papers without a PDF, disk space
```

A failed request raises a typed error ([PROVIDERS.md](PROVIDERS.md#how-a-failure-shows)); the command line turns the same error into an exit code ([EXIT_CODES.md](EXIT_CODES.md)).

## Adding a command

1. Put the work in a core service (or an infra gateway) that returns data. A handler in `cli/commands/` only parses arguments, calls it and formats the result.
2. Add the command's row to `SURFACE` in `core/surface.py`, and its effect to `COMMAND_EFFECTS` in `cli/schema.py`.
3. Decide whether an agent should have it: a read command gets an MCP tool in `core/services/agent_tools.py` (and its entry in `TOOL_COMMANDS`); a write command gets one only under the opt-in write tools, never a destructive one.
4. Regenerate the matrix above; the tests tell you when it is out of date.
