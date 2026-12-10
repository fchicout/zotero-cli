import html
import logging
from typing import Any, Dict, List, Optional, Tuple

from zotero_cli.core.interfaces import MetadataProvider
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    FIELDS_TITLE_ABSTRACT,
    LIMIT_LANGUAGES,
    LIMIT_YEARS,
    QuerySpec,
    combine,
    quote,
    with_limits,
)
from zotero_cli.core.utils.languages import ENGLISH_NAME
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)


class ERICAPIClient(PagedSearchClient, MetadataProvider):
    provider_name = "ERIC"
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    language_codes = ENGLISH_NAME  # `language:` takes English names; ERIC is mostly English

    def __init__(self) -> None:
        # ERIC base URL (IES)
        base_url = "https://api.ies.ed.gov/eric"
        super().__init__(base_url=base_url)

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata for the given identifier (ERIC Accession Number).
        Supports lookups like EJxxxxxx or EDxxxxxx.
        """
        # Validate ERIC ID format (EJ or ED followed by digits)
        if not (identifier.lower().startswith("ej") or identifier.lower().startswith("ed")):
            return None

        def fetch() -> Optional[ResearchPaper]:
            params = {"search": f"id:{identifier}", "format": "json"}

            response = self._get(params=params)
            data = response.json()

            # ERIC returns a list of results in 'response' -> 'docs'
            results = data.get("response", {}).get("docs", [])
            if not results:
                return None

            return self._map_to_research_paper(results[0])

        return self._lookup(identifier, fetch)

    def build_query(self, spec: QuerySpec) -> str:
        """ERIC's dialect: `title:` and `description:` (its abstract) limit a term (Issue #744).
        The limits are fielded terms ANDed to the question (Issue #802):
        `publicationdateyear:[2020 TO 2024]` (`*` for an open end) and `language:English`,
        several as `(language:English OR language:Spanish)`."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            if spec.fields == FIELDS_TITLE_ABSTRACT:
                return f"title:{word} OR description:{word}"
            return word

        applied = self.applied_limits(spec)
        clauses = []
        if LIMIT_YEARS in applied:
            low = "*" if spec.year_from is None else spec.year_from
            high = "*" if spec.year_to is None else spec.year_to
            clauses.append(f"publicationdateyear:[{low} TO {high}]")
        if LIMIT_LANGUAGES in applied:
            names = [f"language:{name}" for name in self.language_values(spec)]
            clauses.append(names[0] if len(names) == 1 else f"({' OR '.join(names)})")
        return with_limits(combine(spec, term_expression), clauses)

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        return "", {"search": query, "format": "json", "rows": limit, "start": offset}

    def _total(self, data: Dict[str, Any]) -> int:
        return int((data.get("response") or {}).get("numFound") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list((data.get("response") or {}).get("docs") or [])

    def _map_to_research_paper(self, item: Dict[str, Any]) -> ResearchPaper:
        # Title (ERIC sends HTML entities: Agile Mind&apos;s)
        title = html.unescape(item.get("title") or "")

        # Abstract
        abstract = html.unescape(item.get("description") or "")

        # Authors
        authors = item.get("author") or []
        if isinstance(authors, str):
            authors = [authors]

        # Publication
        source = item.get("source") or ""

        # Year
        year_value = item.get("publicationdateyear") or item.get("pubyear")
        year = str(year_value) if year_value else None

        # DOI
        doi = item.get("doi")

        # Peer Reviewed & Subjects
        extra_parts = []
        if item.get("peerreviewed") == "T":
            extra_parts.append("Peer Reviewed: Yes")

        subjects = item.get("subject") or []
        if isinstance(subjects, str):
            subjects = [subjects]

        if subjects:
            extra_parts.append(f"Subjects: {', '.join(subjects)}")

        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=source,
            year=year,
            doi=doi,
            url=f"https://eric.ed.gov/?id={item.get('id')}" if item.get("id") else None,
            extra="\n".join(extra_parts) if extra_parts else None,
        )
