"""One table of how each CLI command is reached from a program and from an MCP client
(Issue #784).

zotero-cli is one piece of software with three faces: the command line, the Python library and
the MCP server. For every leaf command of the command line this says which library call does
the same job, which MCP tool (if any) offers it, and why not when there is none. The table is
checked by `tests/unit/core/test_surface.py`: a CLI command with no row fails, every library
entry point must import, and every MCP tool named must exist. `docs/INTERFACES.md` shows it, and
`zotero-cli schema` carries each row on its command.

A library entry point is "module:Name.method" or "module:function". It is the call that does the
work and returns data: the CLI only parses arguments and formats what comes back."""

from dataclasses import dataclass
from typing import Dict, Optional

_I = "zotero_cli.core.interfaces"
_S = "zotero_cli.core.services"


@dataclass(frozen=True)
class Surface:
    library: str
    mcp: Optional[str] = None  # the MCP tool that offers the command, when one does
    note: str = ""  # why a command has no MCP tool, or what its library entry point leaves out


SURFACE: Dict[str, Surface] = {
    # --- collections ---
    "collection list": Surface(
        f"{_I}:CollectionRepository.get_all_collections", "list_collections"
    ),
    "collection create": Surface(f"{_I}:CollectionRepository.create_collection"),
    "collection rename": Surface(f"{_I}:CollectionRepository.rename_collection"),
    "collection delete": Surface(f"{_S}.collection_service:CollectionService.delete_collection"),
    "collection clean": Surface(f"{_S}.collection_service:CollectionService.plan_clean"),
    "collection purge": Surface(f"{_S}.purge_service:PurgeService.purge_collection_assets"),
    "collection backup": Surface(f"{_S}.backup_service:BackupService.backup_collection"),
    "collection export": Surface(f"{_S}.export_service:ExportService.export_collection"),
    # --- import ---
    "import file": Surface(f"{_S}.import_service:ImportService.import_papers"),
    "import arxiv": Surface(f"{_S}.import_service:ImportService.import_papers"),
    "import doi": Surface(f"{_S}.import_service:ImportService.import_papers"),
    "import bdtd": Surface(f"{_S}.import_service:ImportService.import_papers"),
    "import semanticscholar": Surface(f"{_S}.import_service:ImportService.import_papers"),
    "import manual": Surface(f"{_S}.import_service:ImportService.add_manual_paper"),
    # --- items ---
    "item list": Surface(f"{_I}:CollectionRepository.get_items_in_collection", "list_items"),
    "item inspect": Surface(f"{_I}:ItemRepository.get_item", "get_item"),
    "item annotations": Surface(f"{_I}:AttachmentRepository.get_annotations", "get_annotations"),
    "item add": Surface(f"{_I}:ItemRepository.create_generic_item"),
    "item update": Surface(f"{_I}:ItemRepository.update_item"),
    "item move": Surface(f"{_S}.collection_service:CollectionService.move_item"),
    "item trash": Surface(f"{_I}:ItemRepository.trash_item"),
    "item restore": Surface(f"{_I}:ItemRepository.restore_item"),
    "item delete": Surface(f"{_I}:ItemRepository.delete_item"),
    "item purge": Surface(f"{_S}.purge_service:PurgeService.purge_item_assets"),
    "item merge": Surface(f"{_S}.merge_service:MergeService.merge"),
    "item transfer": Surface(f"{_S}.transfer_service:TransferService.transfer_item"),
    "item hydrate": Surface(f"{_S}.enrichment_service:EnrichmentService.hydrate"),
    "item export": Surface(f"{_S}.export_service:ExportService.export_items"),
    "item pdf fetch": Surface(f"{_S}.pdf_finder_service:PDFFinderService.fetch_pdfs"),
    "item pdf attach": Surface(f"{_I}:AttachmentRepository.upload_attachment"),
    "item pdf strip": Surface(f"{_S}.purge_service:PurgeService.purge_item_assets"),
    # --- search, tags, storage ---
    "search": Surface(f"{_S}.search_service:SearchService.search", "search_items"),
    "tag list": Surface(f"{_S}.tag_service:TagService.list_tags", "list_tags"),
    "tag add": Surface(f"{_S}.tag_service:TagService.add_tags_to_item"),
    "tag purge": Surface(f"{_S}.purge_service:PurgeService.purge_tags"),
    "storage checkout": Surface(f"{_S}.storage_service:StorageService.checkout_items"),
    # --- reports ---
    "report duplicates": Surface(
        f"{_S}.duplicate_service:DuplicateFinder.compare_collections", "find_duplicates"
    ),
    "report audit": Surface(
        f"{_S}.integrity_service:IntegrityService.audit_collection", "audit_collection"
    ),
    "report stats": Surface(
        f"{_S}.library_report_service:LibraryReportService.stats", "get_library_stats"
    ),
    "report attachments": Surface(
        f"{_S}.library_report_service:LibraryReportService.attachments", "get_attachment_report"
    ),
    # --- system ---
    "system info": Surface(
        "zotero_cli.infra.environment_info:describe_environment", "get_environment_info"
    ),
    "system groups": Surface(f"{_I}:ZoteroGateway.get_user_groups", "list_groups"),
    "system check": Surface(
        f"{_S}.diagnostics_service:DiagnosticsService.run_checks",
        note="not offered: it contacts third-party services, and every MCP tool is closed-world",
    ),
    "system selftest": Surface(
        f"{_S}.selftest:run_selftest",
        note="not offered: it tests the installation, not the library",
    ),
    "system demo-sandbox": Surface(f"{_S}.sandbox_service:SandboxService.create_sandbox"),
    "system backup": Surface(f"{_S}.backup_service:BackupService.backup_system"),
    "system verify": Surface(
        f"{_S}.verify_service:VerifyService.verify_archive",
        note="not offered: it reads an archive path the caller chooses",
    ),
    "system restore": Surface(f"{_S}.restore_service:RestoreService.restore_archive"),
    "system normalize": Surface(
        "zotero_cli.infra.canonical_csv_lib:CanonicalCsvLibGateway.write_file"
    ),
    "system switch": Surface("zotero_cli.core.config:ConfigManager.save_group_context"),
    "system jobs list": Surface(f"{_S}.job_queue_service:JobQueueService.list_jobs", "list_jobs"),
    "system jobs retry": Surface(f"{_S}.job_queue_service:JobQueueService.retry_job"),
    "system jobs run": Surface(f"{_S}.pdf_finder_service:PDFFinderService.process_jobs"),
    # --- the program itself ---
    "init": Surface(
        "zotero_cli.core.config:ConfigManager.update_config",
        note="the wizard is interactive; a program writes the same keys with ConfigManager",
    ),
    "schema": Surface("zotero_cli.cli.schema:build_schema", "describe_cli"),
    "serve": Surface("zotero_cli.api.main:create_app", note="is itself a server (HTTP)"),
    "mcp serve": Surface(
        "zotero_cli.infra.mcp_server:build_server", note="is itself the MCP server"
    ),
}
