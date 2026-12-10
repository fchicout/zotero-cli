# Interfaces: the CLI, the Python library and MCP

zotero-cli is one piece of software with three faces: **a command line**, **a Python library** and **an MCP server** for AI clients (Claude Code, opencode, agy and others). Each command does its work in one place, a library call that returns data. The command line parses arguments and formats what comes back; the MCP server offers the same calls as tools.

This page says, for every command, which library call does the job and which MCP tool offers it. It is generated from `src/zotero_cli/core/surface.py` and a test keeps it true: a new command without a row fails the tests, every entry point must import, and every MCP tool named must exist. `zotero-cli schema` carries each row too (`library` and `mcp_tool` on every command), so an agent can find the call from the command it knows.

## The matrix

<!-- interface-matrix:begin -->
| Command | Effect | Library entry point (`module : callable`) | MCP tool |
| :--- | :--- | :--- | :--- |
| `collection backup` | local | `zotero_cli.core.services.backup_service : BackupService.backup_collection` | - |
| `collection clean` | write | `zotero_cli.core.services.collection_service : CollectionService.plan_clean` | - |
| `collection create` | write | `zotero_cli.core.interfaces : CollectionRepository.create_collection` | - |
| `collection delete` | write | `zotero_cli.core.services.collection_service : CollectionService.delete_collection` | - |
| `collection export` | local | `zotero_cli.core.services.export_service : ExportService.export_collection` | - |
| `collection list` | read | `zotero_cli.core.interfaces : CollectionRepository.get_all_collections` | `list_collections` |
| `collection purge` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_collection_assets` | - |
| `collection rename` | write | `zotero_cli.core.interfaces : CollectionRepository.rename_collection` | - |
| `import arxiv` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | - |
| `import bdtd` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | - |
| `import doi` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | - |
| `import file` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | - |
| `import manual` | write | `zotero_cli.core.services.import_service : ImportService.add_manual_paper` | - |
| `import semanticscholar` | write | `zotero_cli.core.services.import_service : ImportService.import_papers` | - |
| `init` | local | `zotero_cli.core.config : ConfigManager.update_config` | the wizard is interactive; a program writes the same keys with ConfigManager |
| `item add` | write | `zotero_cli.core.interfaces : ItemRepository.create_generic_item` | - |
| `item annotations` | read | `zotero_cli.core.interfaces : AttachmentRepository.get_annotations` | `get_annotations` |
| `item delete` | write | `zotero_cli.core.interfaces : ItemRepository.delete_item` | - |
| `item export` | local | `zotero_cli.core.services.export_service : ExportService.export_items` | - |
| `item hydrate` | write | `zotero_cli.core.services.enrichment_service : EnrichmentService.hydrate` | - |
| `item inspect` | read | `zotero_cli.core.interfaces : ItemRepository.get_item` | `get_item` |
| `item list` | read | `zotero_cli.core.interfaces : CollectionRepository.get_items_in_collection` | `list_items` |
| `item merge` | write | `zotero_cli.core.services.merge_service : MergeService.merge` | - |
| `item move` | write | `zotero_cli.core.services.collection_service : CollectionService.move_item` | - |
| `item pdf attach` | write | `zotero_cli.core.interfaces : AttachmentRepository.upload_attachment` | - |
| `item pdf fetch` | local | `zotero_cli.core.services.pdf_finder_service : PDFFinderService.fetch_pdfs` | - |
| `item pdf strip` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_item_assets` | - |
| `item purge` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_item_assets` | - |
| `item restore` | write | `zotero_cli.core.interfaces : ItemRepository.restore_item` | - |
| `item transfer` | write | `zotero_cli.core.services.transfer_service : TransferService.transfer_item` | - |
| `item trash` | write | `zotero_cli.core.interfaces : ItemRepository.trash_item` | - |
| `item update` | write | `zotero_cli.core.interfaces : ItemRepository.update_item` | - |
| `mcp serve` | read | `zotero_cli.infra.mcp_server : build_server` | is itself the MCP server |
| `report attachments` | read | `zotero_cli.core.services.library_report_service : LibraryReportService.attachments` | `get_attachment_report` |
| `report audit` | read | `zotero_cli.core.services.integrity_service : IntegrityService.audit_collection` | `audit_collection` |
| `report duplicates` | read | `zotero_cli.core.services.duplicate_service : DuplicateFinder.compare_collections` | `find_duplicates` |
| `report stats` | read | `zotero_cli.core.services.library_report_service : LibraryReportService.stats` | `get_library_stats` |
| `schema` | read | `zotero_cli.cli.schema : build_schema` | `describe_cli` |
| `search` | read | `zotero_cli.core.services.search_service : SearchService.search` | `search_items` |
| `serve` | read | `zotero_cli.api.main : create_app` | is itself a server (HTTP) |
| `storage checkout` | write | `zotero_cli.core.services.storage_service : StorageService.checkout_items` | - |
| `system backup` | local | `zotero_cli.core.services.backup_service : BackupService.backup_system` | - |
| `system check` | read | `zotero_cli.core.services.diagnostics_service : DiagnosticsService.run_checks` | not offered: it contacts third-party services, and every MCP tool is closed-world |
| `system demo-sandbox` | write | `zotero_cli.core.services.sandbox_service : SandboxService.create_sandbox` | - |
| `system groups` | read | `zotero_cli.core.interfaces : ZoteroGateway.get_user_groups` | `list_groups` |
| `system info` | read | `zotero_cli.infra.environment_info : describe_environment` | `get_environment_info` |
| `system jobs list` | read | `zotero_cli.core.services.job_queue_service : JobQueueService.list_jobs` | `list_jobs` |
| `system jobs retry` | local | `zotero_cli.core.services.job_queue_service : JobQueueService.retry_job` | - |
| `system jobs run` | write | `zotero_cli.core.services.pdf_finder_service : PDFFinderService.process_jobs` | - |
| `system normalize` | local | `zotero_cli.infra.canonical_csv_lib : CanonicalCsvLibGateway.write_file` | - |
| `system restore` | write | `zotero_cli.core.services.restore_service : RestoreService.restore_archive` | - |
| `system selftest` | read | `zotero_cli.core.services.selftest : run_selftest` | not offered: it tests the installation, not the library |
| `system switch` | local | `zotero_cli.core.config : ConfigManager.save_group_context` | - |
| `system verify` | read | `zotero_cli.core.services.verify_service : VerifyService.verify_archive` | not offered: it reads an archive path the caller chooses |
| `tag add` | write | `zotero_cli.core.services.tag_service : TagService.add_tags_to_item` | - |
| `tag list` | read | `zotero_cli.core.services.tag_service : TagService.list_tags` | `list_tags` |
| `tag purge` | write | `zotero_cli.core.services.purge_service : PurgeService.purge_tags` | - |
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
