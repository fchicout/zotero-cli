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

# Why a command has no MCP tool; shared by several commands.
_DELETES = "not offered: deletes for good"
_WRITES_A_PATH = "not offered: writes a path the caller chooses"
_READS_A_PATH = "not offered: reads a path the caller chooses"
_CONFIGURES_CLIENT = "not offered: it configures other programs, not the library"
_INSTALL = "zotero_cli.infra.mcp_install:McpInstaller.plan"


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
    "collection create": Surface(
        f"{_I}:CollectionRepository.create_collection", "create_collection"
    ),
    "collection rename": Surface(
        f"{_I}:CollectionRepository.rename_collection", "rename_collection"
    ),
    "collection delete": Surface(
        f"{_S}.collection_service:CollectionService.delete_collection",
        note=_DELETES,
    ),
    "collection clean": Surface(
        f"{_S}.collection_service:CollectionService.plan_clean",
        note=_DELETES,
    ),
    "collection purge": Surface(
        f"{_S}.purge_service:PurgeService.purge_collection_assets",
        note=_DELETES,
    ),
    "collection backup": Surface(
        f"{_S}.backup_service:BackupService.backup_collection",
        note=_WRITES_A_PATH,
    ),
    "collection export": Surface(
        f"{_S}.export_service:ExportService.export_collection",
        note=_WRITES_A_PATH,
    ),
    # --- import ---
    "import file": Surface(
        f"{_S}.import_service:ImportService.import_papers",
        note=_READS_A_PATH,
    ),
    "import arxiv": Surface(f"{_S}.import_service:ImportService.import_papers", "import_arxiv"),
    "import doi": Surface(f"{_S}.import_service:ImportService.import_papers", "import_doi"),
    "import bdtd": Surface(f"{_S}.import_service:ImportService.import_papers", "import_bdtd"),
    "import semanticscholar": Surface(
        f"{_S}.import_service:ImportService.import_papers", "import_semantic_scholar"
    ),
    "import manual": Surface(
        f"{_S}.import_service:ImportService.add_manual_paper", "import_manual"
    ),
    # --- items ---
    "item list": Surface(f"{_I}:CollectionRepository.get_items_in_collection", "list_items"),
    "item inspect": Surface(f"{_I}:ItemRepository.get_item", "get_item"),
    "item annotations": Surface(f"{_I}:AttachmentRepository.get_annotations", "get_annotations"),
    "item add": Surface(f"{_I}:ItemRepository.create_generic_item", "add_item"),
    "item update": Surface(f"{_I}:ItemRepository.update_item", "update_item"),
    "item move": Surface(f"{_S}.collection_service:CollectionService.move_item", "move_item"),
    "item trash": Surface(f"{_I}:ItemRepository.trash_item", "trash_item"),
    "item restore": Surface(f"{_I}:ItemRepository.restore_item", "restore_item"),
    "item delete": Surface(
        f"{_I}:ItemRepository.delete_item",
        note="not offered: deletes for good (trash_item is offered)",
    ),
    "item purge": Surface(f"{_S}.purge_service:PurgeService.purge_item_assets", note=_DELETES),
    "item merge": Surface(
        f"{_S}.merge_service:MergeService.merge", note="not offered: merges and deletes items"
    ),
    "item transfer": Surface(
        f"{_S}.transfer_service:TransferService.transfer_item",
        note="not offered: crosses libraries and can delete the source",
    ),
    "item hydrate": Surface(f"{_S}.enrichment_service:EnrichmentService.hydrate", "hydrate_item"),
    "item export": Surface(
        f"{_S}.export_service:ExportService.export_items",
        note="not offered: writes a path the caller chooses (get_bibliography formats references)",
    ),
    "item pdf fetch": Surface(f"{_S}.pdf_finder_service:PDFFinderService.fetch_pdfs", "fetch_pdf"),
    "item pdf attach": Surface(
        f"{_I}:AttachmentRepository.upload_attachment",
        note=_READS_A_PATH,
    ),
    "item pdf strip": Surface(
        f"{_S}.purge_service:PurgeService.purge_item_assets",
        note="not offered: deletes attachments for good",
    ),
    # --- search, tags, storage ---
    "search": Surface(f"{_S}.search_service:SearchService.search", "search_items"),
    "tag list": Surface(f"{_S}.tag_service:TagService.list_tags", "list_tags"),
    "tag add": Surface(f"{_S}.tag_service:TagService.add_tags_to_item", "add_tags"),
    "tag remove": Surface(
        f"{_S}.tag_service:TagService.remove_tags",
        note="not offered: it removes data (re-adding needs the original list)",
    ),
    "tag rename": Surface(
        f"{_S}.tag_service:TagService.rename_tags",
        note="not offered: it rewrites tags across many items",
    ),
    "tag purge": Surface(f"{_S}.purge_service:PurgeService.purge_tags", note=_DELETES),
    "storage checkout": Surface(
        f"{_S}.storage_service:StorageService.checkout_items",
        note="not offered: moves files to a path the caller chooses",
    ),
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
    "system throttle": Surface(
        "zotero_cli.core.utils.throttle_status:throttle_status", "throttle_status"
    ),
    "system check": Surface(
        f"{_S}.diagnostics_service:DiagnosticsService.run_checks",
        note="not offered: it contacts third-party services, and every MCP tool is closed-world",
    ),
    "system selftest": Surface(
        f"{_S}.selftest:run_selftest",
        note="not offered: it tests the installation, not the library",
    ),
    "system demo-sandbox": Surface(
        f"{_S}.sandbox_service:SandboxService.create_sandbox",
        note="not offered: a demonstration, not a tool",
    ),
    "system backup": Surface(
        f"{_S}.backup_service:BackupService.backup_system",
        note=_WRITES_A_PATH,
    ),
    "system verify": Surface(
        f"{_S}.verify_service:VerifyService.verify_archive",
        note="not offered: it reads an archive path the caller chooses",
    ),
    "system restore": Surface(
        f"{_S}.restore_service:RestoreService.restore_archive",
        note="not offered: restores an archive path the caller chooses, and deletes",
    ),
    "system normalize": Surface(
        "zotero_cli.infra.canonical_csv_lib:CanonicalCsvLibGateway.write_file",
        note="not offered: reads and writes paths the caller chooses",
    ),
    "system switch": Surface(
        "zotero_cli.core.config:ConfigManager.save_group_context",
        note="not offered: changes the local configuration, not the library",
    ),
    "system jobs list": Surface(f"{_S}.job_queue_service:JobQueueService.list_jobs", "list_jobs"),
    "system jobs retry": Surface(
        f"{_S}.job_queue_service:JobQueueService.retry_job",
        note="not offered: local queue state, not the library",
    ),
    "system jobs run": Surface(
        f"{_S}.pdf_finder_service:PDFFinderService.process_jobs",
        note="not offered: runs the local queue worker",
    ),
    # --- the program itself ---
    "init": Surface(
        "zotero_cli.core.config:ConfigManager.update_config",
        note="the wizard is interactive; a program writes the same keys with ConfigManager",
    ),
    "schema": Surface("zotero_cli.cli.schema:build_schema", "describe_cli"),
    "serve": Surface("zotero_cli.api.main:create_app", note="is itself a server (HTTP)"),
    "mcp install claude": Surface(
        _INSTALL,
        note=_CONFIGURES_CLIENT,
    ),
    "mcp install opencode": Surface(
        _INSTALL,
        note=_CONFIGURES_CLIENT,
    ),
    "mcp install agy": Surface(
        _INSTALL,
        note=_CONFIGURES_CLIENT,
    ),
    "mcp serve": Surface(
        "zotero_cli.infra.mcp_server:build_server", note="is itself the MCP server"
    ),
}
