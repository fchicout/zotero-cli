import logging
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

from zotero_cli.core.interfaces import (
    MetadataProvider,
)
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
from zotero_cli.infra.base_api_client import is_not_found
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)

# DOAJ's search endpoint's max results per page (doaj.org/api/v2/docs).


class DOAJAPIClient(PagedSearchClient, MetadataProvider):
    """
    Client for the Directory of Open Access Journals (doaj.org) search API.
    No API key required (Issue #190).
    """

    def __init__(self) -> None:
        super().__init__(base_url="https://doaj.org/api/v2/search/articles")

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves article metadata from DOAJ. DOAJ's search API has no
        dedicated by-ID lookup endpoint, so - same approach as BDTD's
        get_paper_metadata for DOIs/handle URLs - this searches for the
        identifier (typically a DOI) as free text and takes the best match.
        """
        try:
            data = self._search_page(identifier, page=1, page_size=1)
            results = data.get("results", [])
            if not results:
                return None
            return self._map_to_research_paper(results[0])
        except requests.exceptions.HTTPError as e:
            if is_not_found(e):
                return None
            logger.exception(f"DOAJAPIClient: Error fetching metadata for {identifier}")
            return None
        except Exception:
            logger.exception(f"DOAJAPIClient: Error fetching metadata for {identifier}")
            return None

    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    # DOAJ stores no language per article: the language limit is the journal's (Issue #805).
    limit_notes = {LIMIT_LANGUAGES: "the journal's language, not the article's"}

    def language_values(self, spec: QuerySpec) -> List[str]:
        """`bibjson.journal.language` takes upper-case ISO 639-1 codes."""
        return [code.upper() for code in spec.languages]

    def build_query(self, spec: QuerySpec) -> str:
        """DOAJ's search syntax: `bibjson.title:` and `bibjson.abstract:` (Issue #751). The
        limits are fielded terms ANDed to the question (Issue #805): `bibjson.year:[2020 TO 2024]`
        (`*` for an open end) and `bibjson.journal.language:EN`."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            if spec.fields == FIELDS_TITLE_ABSTRACT:
                return f"bibjson.title:{word} OR bibjson.abstract:{word}"
            return word

        applied = self.applied_limits(spec)
        clauses = []
        if LIMIT_YEARS in applied:
            low = "*" if spec.year_from is None else spec.year_from
            high = "*" if spec.year_to is None else spec.year_to
            clauses.append(f"bibjson.year:[{low} TO {high}]")
        if LIMIT_LANGUAGES in applied:
            codes = [f"bibjson.journal.language:{code}" for code in self.language_values(spec)]
            clauses.append(codes[0] if len(codes) == 1 else f"({' OR '.join(codes)})")
        return with_limits(combine(spec, term_expression), clauses)

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        # DOAJ pages by number; the query is part of the path (see _search_page).
        return urllib.parse.quote(query, safe=""), {
            "page": offset // limit + 1,
            "pageSize": limit,
        }

    def _total(self, data: Dict[str, Any]) -> int:
        return int(data.get("total") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list(data.get("results") or [])

    def _search_page(self, query: str, page: int, page_size: int) -> Dict[str, Any]:
        # DOAJ's search endpoint embeds the query in the URL path, not a
        # query-string param.
        encoded_query = urllib.parse.quote(query, safe="")
        response = self._get(
            endpoint=encoded_query,
            params={"page": page, "pageSize": page_size},
        )
        return dict(response.json())

    def _map_to_research_paper(self, item: Dict[str, Any]) -> ResearchPaper:
        bibjson = item.get("bibjson", {})

        title = bibjson.get("title") or ""
        abstract = bibjson.get("abstract") or ""

        authors: List[str] = [
            str(a["name"])
            for a in bibjson.get("author", [])
            if isinstance(a, dict) and a.get("name")
        ]

        year = str(bibjson.get("year")) if bibjson.get("year") else None

        journal = bibjson.get("journal") or {}
        publication = journal.get("title")

        doi = None
        for identifier in bibjson.get("identifier", []):
            if identifier.get("type", "").lower() == "doi":
                doi = identifier.get("id")
                break

        url = None
        for link in bibjson.get("link", []):
            if link.get("type") == "fulltext":
                url = link.get("url")
                break

        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=publication,
            year=year,
            doi=doi,
            url=url,
        )
