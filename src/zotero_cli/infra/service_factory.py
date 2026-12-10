from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from zotero_cli.core.config import ZoteroConfig, get_config, get_state_dir
from zotero_cli.infra.config_resolution import resolve_config
from zotero_cli.infra.metadata_client_factory import MetadataClientFactory
from zotero_cli.infra.repository_factory import RepositoryFactory
from zotero_cli.infra.resolver_factory import ResolverFactory

if TYPE_CHECKING:
    from zotero_cli.core.interfaces import ZoteroGateway
    from zotero_cli.core.models import LibraryRef
    from zotero_cli.core.services.agent_tools import AgentTools, ReportSources
    from zotero_cli.core.services.agent_write_tools import AgentWriteTools
    from zotero_cli.core.services.attachment_service import AttachmentService
    from zotero_cli.core.services.backup_service import BackupService
    from zotero_cli.core.services.collection_service import CollectionService
    from zotero_cli.core.services.diagnostics_service import DiagnosticsService
    from zotero_cli.core.services.enrichment_service import EnrichmentService
    from zotero_cli.core.services.export_service import ExportService
    from zotero_cli.core.services.import_service import ImportService
    from zotero_cli.core.services.integrity_service import IntegrityService
    from zotero_cli.core.services.job_queue_service import JobQueueService
    from zotero_cli.core.services.library_report_service import LibraryReportService
    from zotero_cli.core.services.merge_service import MergeService
    from zotero_cli.core.services.pdf_finder_service import PDFFinderService
    from zotero_cli.core.services.purge_service import PurgeService
    from zotero_cli.core.services.restore_service import RestoreService
    from zotero_cli.core.services.sandbox_service import SandboxService
    from zotero_cli.core.services.search_service import SearchService
    from zotero_cli.core.services.storage_service import StorageService
    from zotero_cli.core.services.tag_service import TagService
    from zotero_cli.core.services.transfer_service import TransferService
    from zotero_cli.core.services.verify_service import VerifyService


def _library_of(gateway: Any) -> "Optional[LibraryRef]":
    """The library a gateway reads (Issue #659): the Web API client keeps it on its HTTP
    client, the offline gateway on itself; None when the gateway cannot say."""
    from zotero_cli.core.models import LibraryRef

    for source in (getattr(gateway, "http", None), gateway):
        library_type = getattr(source, "library_type", None)
        library_id = getattr(source, "library_id", None)
        if isinstance(library_type, str) and isinstance(library_id, str):
            if library_type and library_id:
                return LibraryRef(library_type, library_id)
    return None


class ServiceFactory:
    """
    Constructs the domain services (SLR workflow, import/export, screening,
    purge, job queue, PDF finding, etc.) by composing the narrow repositories
    from RepositoryFactory with the external clients from MetadataClientFactory
    and the resolver chain from ResolverFactory.
    """

    @staticmethod
    def get_attachment_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "AttachmentService":
        config = resolve_config(config)

        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        col_repo = RepositoryFactory.get_collection_repository(config, force_user, offline=offline)
        att_repo = RepositoryFactory.get_attachment_repository(config, force_user, offline=offline)
        note_repo = RepositoryFactory.get_note_repository(config, force_user, offline=offline)
        aggregator = MetadataClientFactory.get_metadata_aggregator(config)
        from zotero_cli.core.services.attachment_service import AttachmentService

        return AttachmentService(item_repo, col_repo, att_repo, note_repo, aggregator)

    @staticmethod
    def get_collection_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "CollectionService":
        config = resolve_config(config)

        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        col_repo = RepositoryFactory.get_collection_repository(config, force_user, offline=offline)

        from zotero_cli.core.services.collection_service import CollectionService

        return CollectionService(item_repo, col_repo)

    @staticmethod
    def get_export_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "ExportService":
        from zotero_cli.core.services.export_service import ExportService

        collection_repo = RepositoryFactory.get_collection_repository(
            config, force_user, offline=offline
        )
        bibtex_gateway = MetadataClientFactory.get_bibtex_gateway()
        ris_gateway = MetadataClientFactory.get_ris_gateway()
        from zotero_cli.core.runtime import is_offline_mode
        from zotero_cli.infra.bxc_formatter import BxcBibliographyFormatter

        formatter = BxcBibliographyFormatter(
            offline=is_offline_mode() if offline is None else offline
        )
        return ExportService(collection_repo, bibtex_gateway, ris_gateway, formatter)

    @staticmethod
    def get_transfer_service() -> "TransferService":
        from zotero_cli.core.services.transfer_service import TransferService

        return TransferService()

    @staticmethod
    def get_enrichment_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "EnrichmentService":
        config = resolve_config(config)

        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        col_repo = RepositoryFactory.get_collection_repository(config, force_user, offline=offline)
        arxiv_gateway = MetadataClientFactory.get_arxiv_gateway()
        aggregator = MetadataClientFactory.get_metadata_aggregator(config)
        # OpenAlex's search backs the opt-in --by-title matching (Issue #344).
        title_searcher = MetadataClientFactory.get_openalex_client(config)

        from zotero_cli.core.services.enrichment_service import EnrichmentService

        return EnrichmentService(item_repo, col_repo, arxiv_gateway, aggregator, title_searcher)

    @staticmethod
    def get_restore_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "RestoreService":
        gateway = RepositoryFactory.get_zotero_gateway(config, force_user, offline=offline)
        from zotero_cli.core.services.restore_service import RestoreService

        return RestoreService(gateway, gateway, gateway, gateway, library=_library_of(gateway))

    @staticmethod
    def get_library_report_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
        gateway: Optional["ZoteroGateway"] = None,
    ) -> "LibraryReportService":
        """`gateway`: one that is already open is reused instead of building another."""
        if gateway is None:
            gateway = RepositoryFactory.get_zotero_gateway(config, force_user, offline=offline)
        from zotero_cli.core.services.library_report_service import LibraryReportService

        return LibraryReportService(gateway, gateway)

    @staticmethod
    def get_integrity_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "IntegrityService":
        gateway = RepositoryFactory.get_zotero_gateway(config, force_user, offline=offline)
        from zotero_cli.core.services.integrity_service import IntegrityService

        return IntegrityService(gateway, gateway)

    @staticmethod
    def get_import_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "ImportService":
        config = resolve_config(config)

        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        col_service = ServiceFactory.get_collection_service(config, force_user, offline=offline)

        from zotero_cli.core.services.import_service import ImportService

        return ImportService(item_repo, col_service)

    @staticmethod
    def get_search_service(gateway: "ZoteroGateway") -> "SearchService":
        from zotero_cli.core.services.search_service import SearchService

        return SearchService(gateway)

    @staticmethod
    def get_backup_service(gateway: "ZoteroGateway") -> "BackupService":
        from zotero_cli.core.services.backup_service import BackupService

        return BackupService(gateway, gateway, gateway, library=_library_of(gateway))

    @staticmethod
    def get_storage_service(
        config: ZoteroConfig,
        gateway: "ZoteroGateway",
        notify: Optional[Callable[[str], None]] = None,
    ) -> "StorageService":
        from zotero_cli.core.services.storage_service import StorageService

        return StorageService(config, gateway, gateway, notify=notify)

    @staticmethod
    def get_agent_tools(
        describe_cli: Callable[[Optional[List[str]]], Dict[str, Any]], force_user: bool = False
    ) -> "AgentTools":
        """The tool surface behind `mcp serve` (read-only)."""
        from zotero_cli.core.services.agent_tools import AgentTools

        gateway = RepositoryFactory.get_zotero_gateway(force_user=force_user)
        collections = ServiceFactory.get_collection_service(force_user=force_user)
        export = ServiceFactory.get_export_service(force_user=force_user)
        return AgentTools(
            search=ServiceFactory.get_search_service(gateway),
            items=gateway,
            collections=gateway,
            tags=gateway,
            attachments=gateway,
            text=ServiceFactory.get_attachment_service(force_user=force_user),
            resolve_collection=collections.resolve_collection,
            format_bibliography=export.serialize_bibliography,
            describe_cli=describe_cli,
            sources=ServiceFactory.get_report_sources(gateway, force_user),
        )

    @staticmethod
    def get_agent_write_tools(force_user: bool = False) -> "AgentWriteTools":
        """The tools behind `mcp serve --allow-write`: they change the library, and preview
        unless called with execute=true."""
        from zotero_cli.core.services.agent_write_tools import AgentWriteTools
        from zotero_cli.core.strategies import (
            ArxivImportStrategy,
            DoiImportStrategy,
            SearchableProviderImportStrategy,
        )

        gateway = RepositoryFactory.get_zotero_gateway(force_user=force_user)
        aggregator = MetadataClientFactory.get_metadata_aggregator()
        arxiv = ArxivImportStrategy(MetadataClientFactory.get_arxiv_gateway())
        s2 = SearchableProviderImportStrategy(MetadataClientFactory.get_semantic_scholar_client())
        bdtd = SearchableProviderImportStrategy(MetadataClientFactory.get_bdtd_client())
        doi = DoiImportStrategy(aggregator)
        return AgentWriteTools(
            items=gateway,
            collections=gateway,
            tag_service=ServiceFactory.get_tag_service(force_user=force_user),
            collection_service=ServiceFactory.get_collection_service(force_user=force_user),
            importer=ServiceFactory.get_import_service(force_user=force_user),
            enrichment=ServiceFactory.get_enrichment_service(force_user=force_user),
            pdf_finder=ServiceFactory.get_pdf_finder_service(force_user=force_user),
            papers_for_doi=lambda value: list(doi.fetch_papers(value)),
            papers_for_arxiv=lambda query, limit: list(arxiv.fetch_papers(query, limit=limit)),
            papers_for_semantic_scholar=lambda query, limit: list(
                s2.fetch_papers(query, limit=limit)
            ),
            papers_for_bdtd=lambda query, limit: list(bdtd.fetch_papers(query, limit=limit)),
        )

    @staticmethod
    def get_report_sources(gateway: "ZoteroGateway", force_user: bool = False) -> "ReportSources":
        """What the MCP report and system tools read, over the open `gateway`."""
        from zotero_cli.core.services.agent_tools import ReportSources
        from zotero_cli.core.services.duplicate_service import DuplicateFinder
        from zotero_cli.core.services.integrity_service import IntegrityService
        from zotero_cli.core.services.library_report_service import LibraryReportService

        def environment() -> Dict[str, Any]:
            from zotero_cli.infra.environment_info import describe_environment

            info = describe_environment(None, force_user).to_dict()
            for private in ("config_path", "state_dir", "log_file"):
                info.pop(private)  # an agent does not need the user's paths
            return info

        def groups() -> List[Dict[str, Any]]:
            user_id = get_config().user_id
            if not user_id:
                from zotero_cli.core.exceptions import ConfigurationError

                raise ConfigurationError("No user ID is configured, so groups cannot be listed.")
            return [
                {
                    "id": g.get("id"),
                    "name": (g.get("data") or {}).get("name", ""),
                    "role": (g.get("meta") or {}).get("userRole", ""),
                }
                for g in gateway.get_user_groups(user_id)
            ]

        return ReportSources(
            reports=LibraryReportService(gateway, gateway),
            integrity=IntegrityService(gateway, gateway),
            duplicates=DuplicateFinder(gateway, gateway),
            environment=environment,
            groups=groups,
            jobs=ServiceFactory.get_job_queue_service(force_user=force_user),
        )

    @staticmethod
    def get_purge_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "PurgeService":
        config = resolve_config(config)

        gateway = RepositoryFactory.get_zotero_gateway(config, force_user, offline=offline)

        from zotero_cli.core.services.purge_service import PurgeService

        return PurgeService(gateway)

    @staticmethod
    def get_merge_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "MergeService":
        config = resolve_config(config)

        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        note_repo = RepositoryFactory.get_note_repository(config, force_user, offline=offline)

        from zotero_cli.core.services.merge_service import MergeService

        return MergeService(item_repo, note_repo)

    @staticmethod
    def get_tag_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "TagService":
        config = resolve_config(config)

        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        tag_repo = RepositoryFactory.get_tag_repository(config, force_user, offline=offline)
        purge_service = ServiceFactory.get_purge_service(config, force_user, offline=offline)
        col_repo = RepositoryFactory.get_collection_repository(config, force_user, offline=offline)

        from zotero_cli.core.services.tag_service import TagService

        return TagService(item_repo, tag_repo, purge_service, col_repo)

    @staticmethod
    def get_job_queue_service(
        config: Optional[ZoteroConfig] = None, force_user: bool = False
    ) -> "JobQueueService":
        # Decouple from Zotero's main DB. Store jobs in the config directory.
        db_dir = get_state_dir()
        db_path = str(db_dir / "jobs.sqlite")

        from zotero_cli.infra.sqlite_job_repo import SqliteJobRepository

        repo = SqliteJobRepository(db_path)

        # Scope jobs to the active library (Issue #150): a config directory
        # can in principle be shared or omitted across invocations, and
        # without this, two SLR projects would silently share one job pool.
        # force_user (Issue #257) makes --user apply to this scoping too.
        resolved_config = config or get_config()
        library_id = resolved_config.resolve_scoping_id(force_user)

        from zotero_cli.core.services.job_queue_service import JobQueueService

        return JobQueueService(repo, library_id=library_id)

    @staticmethod
    def get_pdf_finder_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "PDFFinderService":
        config = resolve_config(config)

        job_queue = ServiceFactory.get_job_queue_service(config, force_user)
        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)
        att_repo = RepositoryFactory.get_attachment_repository(config, force_user, offline=offline)

        # Build Resolver Chain
        resolvers = [
            ResolverFactory.get_unpaywall_resolver(config),
            ResolverFactory.get_openalex_resolver(),
            ResolverFactory.get_arxiv_resolver(),
            ResolverFactory.get_semantic_scholar_resolver(config),
            ResolverFactory.get_bdtd_resolver(),
        ]
        # Add YAML-configured scrapers
        resolvers.extend(ResolverFactory.get_generic_resolvers())

        from zotero_cli.core.services.pdf_finder_service import PDFFinderService

        return PDFFinderService(job_queue, item_repo, att_repo, resolvers)

    @staticmethod
    def get_verify_service() -> "VerifyService":
        from zotero_cli.core.services.verify_service import VerifyService

        return VerifyService()

    @staticmethod
    def get_diagnostics_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "DiagnosticsService":
        config = resolve_config(config)

        from zotero_cli.core.exceptions import ConfigurationError

        # Unconfigured, `system check` still runs and says what's missing
        # (Issue #376).
        gateway: Optional["ZoteroGateway"] = None
        gateway_error = None
        try:
            gateway = RepositoryFactory.get_zotero_gateway(config, force_user, offline=offline)
        except ConfigurationError as e:
            gateway_error = str(e)
        aggregator = MetadataClientFactory.get_metadata_aggregator(config)

        from zotero_cli.core.services.diagnostics_service import DiagnosticsService

        return DiagnosticsService(gateway, aggregator, config, gateway_error)

    @staticmethod
    def get_sandbox_service(
        config: Optional[ZoteroConfig] = None,
        force_user: bool = False,
        offline: Optional[bool] = None,
    ) -> "SandboxService":
        collection_repo = RepositoryFactory.get_collection_repository(
            config, force_user, offline=offline
        )
        item_repo = RepositoryFactory.get_item_repository(config, force_user, offline=offline)

        from zotero_cli.core.services.sandbox_service import SandboxService

        return SandboxService(collection_repo, item_repo)
