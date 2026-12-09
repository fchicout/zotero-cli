import argparse
import os

from zotero_cli.cli.base import BaseCommand, CommandRegistry
from zotero_cli.cli.flags import add_details_flag, user_flag
from zotero_cli.core.exceptions import UsageError, ZoteroCliError
from zotero_cli.core.services.arxiv_query_parser import ArxivQueryParser
from zotero_cli.core.services.import_service import ImportService
from zotero_cli.core.utils.terminal_safety import strip_controls
from zotero_cli.infra.factory import GatewayFactory

# Repeated across the file's import subcommands (Issue #387).
COLLECTION_HELP = "Target collection name or key"
VERBOSE_HELP = "Print each imported item"


def _add_file_verb(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:

    # File
    file_p = sub.add_parser(
        "file",
        help="Import .bib, .ris, .csv",
        description="Bulk-imports research items from external bibliographic files (.bib, .ris, .csv) directly into a specified Zotero collection.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: Importing search results from IEEE Xplore
Problem: I've downloaded a results.ris file from IEEE and I want to import all 50 papers into my "Primary Search" folder (Key: PRI_01).
Action:  zotero-cli import file "results.ris" --collection "PRI_01"
Result:  All 50 items are uploaded to Zotero and linked to that collection.

Notes
-----
• Common Failure Modes: Attempting to import files with malformed syntax or missing mandatory fields (like Title). Large files may hit Zotero API rate limits.
• Safety Tips: Always verify your .bib or .ris encoding (UTF-8 preferred) to prevent character corruption.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/import_file.md
""",
    )
    file_p.add_argument("file", help="Path to input file")
    file_p.add_argument("--collection", required=True, help=COLLECTION_HELP)
    add_details_flag(file_p, VERBOSE_HELP)


def _add_arxiv_verb(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:

    # ArXiv
    arxiv_p = sub.add_parser(
        "arxiv",
        help="Import from ArXiv",
        description="Directly imports research papers from the arXiv repository into a Zotero collection using a powerful Domain Specific Language (DSL) query.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: Automated tracking of new papers on a topic
Problem: I want to import all recent papers by "Vaswani" in the category "cs.LG" into my "Deep Learning Tracking" (Key: DL_01) folder.
Action:  zotero-cli import arxiv --query "au:Vaswani AND cat:cs.LG" --collection "DL_01" --limit 10
Result:  The CLI finds the 10 most relevant matches and imports them into Zotero.

Notes
-----
• Common Failure Modes: Providing an invalid DSL syntax causing API errors. arXiv API rate limits can trigger failures if multiple imports run in quick succession.
• Safety Tips: Use the --limit flag wisely. arXiv search results can be vast; importing thousands may lead to library clutter and API throttling.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/import_arxiv.md
""",
    )
    arxiv_p.add_argument("--query", required=True, help="DSL Search Query")
    arxiv_p.add_argument("--file", help="Path to file containing DSL query")
    arxiv_p.add_argument("--collection", required=True, help=COLLECTION_HELP)
    arxiv_p.add_argument("--limit", type=int, default=100, help="Max results to import")
    add_details_flag(arxiv_p, VERBOSE_HELP)


def _add_doi_verb(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:

    # DOI
    doi_p = sub.add_parser(
        "doi",
        help="Import via DOI",
        description="Imports a single research item directly into a Zotero collection using its unique Digital Object Identifier (DOI).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: Adding a specific paper from a journal website
Problem: I've found a critical paper on a journal website (DOI: 10.1038/nature12373) and want to add it to my "Climate Studies" folder (Key: CLIM_01).
Action:  zotero-cli import doi "10.1038/nature12373" --collection "CLIM_01"
Result:  The item is automatically created in Zotero with its full verified metadata.

Notes
-----
• Common Failure Modes: Attempting to import an invalid DOI or one not yet indexed by primary providers.
• Safety Tips: If import fails with "DOI not found", verify on doi.org. Some DOIs take a few days to propagate through major APIs.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/import_doi.md
""",
    )
    doi_p.add_argument("doi", help="Digital Object Identifier")
    doi_p.add_argument("--collection", required=True, help=COLLECTION_HELP)
    add_details_flag(doi_p, VERBOSE_HELP)


def _add_bdtd_verb(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:

    # BDTD
    bdtd_p = sub.add_parser(
        "bdtd",
        help="Import thesis/dissertation from Brazilian BDTD",
        description="Imports thesis/dissertation metadata from the Brazilian Biblioteca Digital de Teses e Dissertações (BDTD) into a Zotero collection. Accepts a single BDTD record ID, institutional repository handle URL, or DOI, or a free-text --query to bulk-import multiple matching theses/dissertations.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario 1: Importing a UFPE doctoral thesis by handle URL
Problem: I've found a UFPE thesis on AI accountability and want to add it to my "Brazilian Theses" folder (Key: BR_THESES).
Action:  zotero-cli import bdtd "https://repositorio.ufpe.br/handle/123456789/51746" --collection "BR_THESES"
Result:  The thesis is created in Zotero as itemType "thesis" with University, Degree Level, and full metadata.

Scenario 2: Importing by BDTD internal ID
Problem: I know the BDTD record ID from a previous search.
Action:  zotero-cli import bdtd "UFPE_7b608eaa5ba57bf5bbf9b98f3bbce938" --collection "BR_THESES"
Result:  Same result — full metadata extraction from BDTD's VuFind API.

Scenario 3: Harvesting Brazilian theses on a topic in bulk
Problem: I want every BDTD thesis about "aprendizado de maquina" (machine learning) I can find, up to 20.
Action:  zotero-cli import bdtd --query "aprendizado de maquina" --collection "Brazilian_ML" --limit 20
Result:  Up to 20 matching theses/dissertations are imported. Use `item pdf fetch` afterward to attach PDFs — search results don't resolve them (too slow to scrape per-record during a bulk search).

Notes
-----
• Supported identifiers: BDTD record IDs (e.g. UFPE_xxx), handle URLs (e.g. https://repositorio.ufpe.br/handle/...), and DOIs. Exactly one of the identifier or --query must be given, not both.
• The thesis PDF is automatically resolved from the institutional repository when importing a single identifier; --query bulk imports skip PDF resolution (run `item pdf fetch` afterward).
• Items are created as Zotero "thesis" type with university and degree level fields.
""",
    )
    bdtd_p.add_argument(
        "identifier", nargs="?", help="BDTD record ID, repository handle URL, or DOI"
    )
    bdtd_p.add_argument("--query", help="Free-text search query (bulk import)")
    bdtd_p.add_argument("--limit", type=int, default=20, help="Max results to import for --query")
    bdtd_p.add_argument("--collection", required=True, help=COLLECTION_HELP)
    add_details_flag(bdtd_p, VERBOSE_HELP)


def _add_semanticscholar_verb(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    s2_p = sub.add_parser(
        "semanticscholar",
        help="Bulk-import the results of a Semantic Scholar search",
        description="Searches Semantic Scholar for a free-text --query and imports up to --limit of the matching papers into a Zotero collection. Uses the semantic_scholar_api_key from the configuration (or SEMANTIC_SCHOLAR_API_KEY) when one is set.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: Harvesting the papers on a topic
Problem: I want the first 20 Semantic Scholar results for "agile scrum" in my "Agile" collection.
Action:  zotero-cli import semanticscholar --query "agile scrum" --collection "Agile" --limit 20
Result:  Up to 20 matching papers are imported. Use `item pdf fetch` afterward to attach PDFs.

Notes
-----
• Semantic Scholar's plain search has no OR operator: the query is free text.
• Common Failure Modes: a refused API key (HTTP 403) or a rate limit (HTTP 429) stops the import with a message that says what to do (exit 5); nothing is imported. Check or remove semantic_scholar_api_key.
• Search results carry no PDF; run `item pdf fetch` afterward.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/import_semanticscholar.md
""",
    )
    s2_p.add_argument("--query", required=True, help="Free-text search query")
    s2_p.add_argument("--limit", type=int, default=20, help="Max results to import")
    s2_p.add_argument("--collection", required=True, help=COLLECTION_HELP)
    add_details_flag(s2_p, VERBOSE_HELP)


def _add_man_verb(sub: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:

    # Manual
    man_p = sub.add_parser(
        "manual",
        help="Manual metadata entry",
        description="Allows for manual creation of a research item in Zotero by providing key metadata fields like Title, ArXiv ID, and Abstract from the terminal.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: Adding a pre-print discovered on social media
Problem: I've found an interesting paper title ("Beyond GPT-4") and its ArXiv ID (2301.12345) on X and want to save it to my "AI Trends" folder (Key: AI_TRENDS).
Action:  zotero-cli import manual --title "Beyond GPT-4" --arxiv-id "2301.12345" --collection "AI_TRENDS"
Result:  The item is created in Zotero with the provided information.

Notes
-----
• Common Failure Modes: Attempting to run without providing mandatory --title or --arxiv-id flags.
• Safety Tips: This command is best for single items. For multiple items, prefer import file or import arxiv for efficiency.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/import_manual.md
""",
    )
    man_p.add_argument("--arxiv-id", required=True, help="The arXiv ID, e.g. 2401.01234")
    man_p.add_argument("--title", required=True, help="Paper title")
    man_p.add_argument("--abstract", default="", help="Paper abstract (optional)")
    man_p.add_argument("--collection", required=True, help=COLLECTION_HELP)


@CommandRegistry.register
class ImportCommand(BaseCommand):
    """
    CLI Command handler for importing research papers from various sources.
    Supports importing from local files (RIS, BibTeX, CSV), arXiv queries, BDTD Brazil database, DOIs, and manual entry.
    """

    name = "import"
    help = "Import papers from various sources"

    def register_args(self, parser: argparse.ArgumentParser) -> None:
        """
        Registers argument subparsers for files, arXiv, DOI, BDTD, and manual imports.
        """
        sub = parser.add_subparsers(dest="import_type", required=True)
        _add_file_verb(sub)
        _add_arxiv_verb(sub)
        _add_doi_verb(sub)
        _add_bdtd_verb(sub)
        _add_semanticscholar_verb(sub)
        _add_man_verb(sub)

    def execute(self, args: argparse.Namespace) -> None:
        """
        Routes and executes the import logic based on the user-selected import source type.
        """
        import_service = GatewayFactory.get_import_service(force_user=user_flag(args))

        if args.import_type == "file":
            self._handle_file(import_service, args)
        elif args.import_type == "arxiv":
            self._handle_arxiv(import_service, args)
        elif args.import_type == "doi":
            self._handle_doi(import_service, args)
        elif args.import_type == "bdtd":
            self._handle_bdtd(import_service, args)
        elif args.import_type == "semanticscholar":
            self._handle_semanticscholar(import_service, args)
        elif args.import_type == "manual":
            self._handle_manual(import_service, args)

    def _handle_file(self, service: ImportService, args: argparse.Namespace) -> None:
        ext = os.path.splitext(args.file)[1].lower()
        header = ""
        if ext == ".csv":
            # Peek at header to determine source
            with open(args.file, "r", encoding="utf-8") as f:
                header = f.readline().lower()
        strategy = GatewayFactory.get_file_import_strategy(ext, header)
        if strategy is None:
            if ext == ".csv":
                raise UsageError(f"Unknown CSV format. Headers: {header}")
            print(f"Unsupported: {ext}")
            return

        papers = strategy.fetch_papers(args.file)
        count = service.import_papers(papers, args.collection, args.details)
        print(f"Imported {count} items.")

    def _handle_arxiv(self, service: ImportService, args: argparse.Namespace) -> None:
        from zotero_cli.core.strategies import ArxivImportStrategy

        q = args.query
        if args.file:
            with open(args.file) as f:
                q = f.read().strip()

        # DSL Logic
        if ";" in q:
            p = ArxivQueryParser().parse(q)
            q, limit, sort = p.query, p.max_results, p.sort_by
        else:
            limit, sort = args.limit, "relevance"

        strategy = ArxivImportStrategy(GatewayFactory.get_arxiv_gateway())
        papers = strategy.fetch_papers(q, limit=limit, sort_by=sort)
        count = service.import_papers(papers, args.collection, args.details)
        print(f"Imported {count} items.")

    def _handle_doi(self, service: ImportService, args: argparse.Namespace) -> None:
        from zotero_cli.core.strategies import DoiImportStrategy

        aggregator = GatewayFactory.get_metadata_aggregator()
        strategy = DoiImportStrategy(aggregator)
        papers = strategy.fetch_papers(args.doi)
        count = service.import_papers(papers, args.collection, args.details)
        print(f"Imported {count} items.")

    def _handle_semanticscholar(self, service: ImportService, args: argparse.Namespace) -> None:
        from zotero_cli.core.strategies import SearchableProviderImportStrategy

        if args.limit < 1:
            raise UsageError("--limit must be at least 1.")
        strategy = SearchableProviderImportStrategy(GatewayFactory.get_semantic_scholar_client())
        papers = strategy.fetch_papers(args.query, limit=args.limit)
        count = service.import_papers(papers, args.collection, args.details)
        print(f"Imported {count} items.")

    def _handle_bdtd(self, service: ImportService, args: argparse.Namespace) -> None:
        if bool(args.query) == bool(args.identifier):
            raise UsageError("Provide exactly one of an identifier or --query, not both/neither.")

        bdtd_client = GatewayFactory.get_bdtd_client()

        if args.query:
            from zotero_cli.core.strategies import SearchableProviderImportStrategy

            strategy = SearchableProviderImportStrategy(bdtd_client)
            papers = strategy.fetch_papers(args.query, limit=args.limit)
            count = service.import_papers(papers, args.collection, args.details)
            print(f"Imported {count} thesis item(s).")
            return

        paper = bdtd_client.get_paper_metadata(args.identifier)

        if not paper:
            raise ZoteroCliError(f"No thesis found in BDTD for identifier: {args.identifier}")

        if args.details:
            # Harvested repository metadata: untrusted text.
            print(strip_controls(f"Title: {paper.title}"))
            print(strip_controls(f"Authors: {', '.join(paper.authors)}"))
            print(strip_controls(f"University: {paper.publication or 'N/A'}"))
            print(strip_controls(f"Year: {paper.year or 'N/A'}"))
            if paper.extra:
                for line in paper.extra.split("\n"):
                    print(strip_controls(f"  {line}"))
            if paper.pdf_url:
                print(strip_controls(f"PDF URL: {paper.pdf_url}"))
            print("---")

        count = service.import_papers(iter([paper]), args.collection, args.details)
        print(f"Imported {count} thesis item(s).")

    def _handle_manual(self, service: ImportService, args: argparse.Namespace) -> None:
        from zotero_cli.core.models import ResearchPaper

        paper = ResearchPaper(arxiv_id=args.arxiv_id, abstract=args.abstract, title=args.title)
        service.add_manual_paper(paper, args.collection)
        print("Added.")
