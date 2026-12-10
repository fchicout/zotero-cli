"""Europe PMC (Issue #743): search and count over its REST API, which also indexes preprints
(bioRxiv, medRxiv, SSRN and others, `SRC:PPR`) that have no keyword search of their own."""

import html
import re
from typing import Any, Dict, Iterator, List, Optional, Tuple

from zotero_cli.core.exceptions import Unavailable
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
from zotero_cli.core.utils.languages import ISO3_BIBLIOGRAPHIC
from zotero_cli.infra.base_api_client import REQUEST_ERRORS
from zotero_cli.infra.paged_search import PagedSearchClient

_TAGS = re.compile(r"<[^>]+>")


class EuropePMCAPIClient(PagedSearchClient, MetadataProvider):
    provider_name = "Europe PMC"
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    language_codes = ISO3_BIBLIOGRAPHIC  # `LANG:` takes ISO 639-2/B ("eng", "fre", "ger")
    # Its `pageSize` allows 1,000, but a smaller page keeps each answer light.
    max_per_page = 100

    def __init__(self) -> None:
        super().__init__(base_url="https://www.ebi.ac.uk/europepmc/webservices/rest")

    def build_query(self, spec: QuerySpec) -> str:
        """Europe PMC's dialect: `TITLE:` and `ABSTRACT:` limit a term to those fields, and the
        limits are fielded terms ANDed to the question (Issue #809): `PUB_YEAR:[2020 TO 2024]`
        (`*` for an open end) and `LANG:eng`, several languages as `(LANG:eng OR LANG:por)`."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            if spec.fields == FIELDS_TITLE_ABSTRACT:
                return f"TITLE:{word} OR ABSTRACT:{word}"
            return word

        applied = self.applied_limits(spec)
        clauses = []
        if LIMIT_YEARS in applied:
            low = "*" if spec.year_from is None else spec.year_from
            high = "*" if spec.year_to is None else spec.year_to
            clauses.append(f"PUB_YEAR:[{low} TO {high}]")
        if LIMIT_LANGUAGES in applied:
            codes = [f"LANG:{code}" for code in self.language_values(spec)]
            clauses.append(codes[0] if len(codes) == 1 else f"({' OR '.join(codes)})")
        return with_limits(combine(spec, term_expression), clauses)

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """The record for a DOI (or a PMID), or None when Europe PMC has none."""
        identifier = identifier.strip()
        if identifier.isdigit():
            query = f"EXT_ID:{identifier} AND SRC:MED"
        elif identifier.startswith("10.") and '"' not in identifier:
            query = f'DOI:"{identifier}"'
        else:
            return None
        try:
            _, papers = self.search_page(query, max_results=1)
        except Unavailable:  # a failed lookup is "no result", like the other providers' lookups
            return None
        return papers[0] if papers else None

    # --- paging: Europe PMC ignores `page`; it pages by cursor ---

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        # "lite" has no abstract and is lighter: enough for a total.
        result_type = "lite" if count_only else "core"
        return "search", {
            "query": query,
            "format": "json",
            "resultType": result_type,
            "pageSize": limit,
        }

    def _total(self, data: Dict[str, Any]) -> int:
        return int(data.get("hitCount") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list((data.get("resultList") or {}).get("result") or [])

    def search(
        self,
        query: str,
        max_results: int = 100,
        sort_by: str = "relevance",
        sort_order: str = "descending",
    ) -> Iterator[ResearchPaper]:
        """Pages through the matches with the cursor each answer carries."""
        limit = max(1, min(max_results, self.max_per_page))
        cursor, fetched = "*", 0
        while fetched < max_results:
            endpoint, params = self._page_request(query, 0, limit)
            try:
                data = self._get(endpoint=endpoint, params={**params, "cursorMark": cursor}).json()
                records = self._records(data)
                following = data.get("nextCursorMark")
            except REQUEST_ERRORS + (AttributeError, TypeError) as error:
                raise self._failure(error, f"searching for {query!r}") from error
            for record in records:
                yield self._map_to_research_paper(record)
                fetched += 1
                if fetched >= max_results:
                    return
            if not records or not following or following == cursor:
                return
            cursor = str(following)

    # --- a record as a paper ---

    def _map_to_research_paper(self, record: Dict[str, Any]) -> ResearchPaper:
        journal = ((record.get("journalInfo") or {}).get("journal") or {}).get("title")
        return ResearchPaper(
            title=_text(record.get("title")),
            abstract=_text(record.get("abstractText")),
            authors=_authors(record),
            publication=journal or record.get("journalTitle") or "",
            year=str(record["pubYear"]) if record.get("pubYear") else None,
            doi=record.get("doi"),
            url=_url(record),
            pdf_url=_pdf_url(record),
        )


def _text(value: Any) -> str:
    """Titles and abstracts carry HTML markup (`<h4>`, `<i>`) and entities."""
    return html.unescape(_TAGS.sub("", str(value or ""))).strip()


def _authors(record: Dict[str, Any]) -> List[str]:
    listed = (record.get("authorList") or {}).get("author") or []
    names = [a.get("fullName") for a in listed if isinstance(a, dict) and a.get("fullName")]
    if names:
        return [str(name) for name in names]
    return [
        a.strip() for a in str(record.get("authorString") or "").rstrip(".").split(",") if a.strip()
    ]


def _url(record: Dict[str, Any]) -> Optional[str]:
    source, ident = record.get("source"), record.get("id")
    if not source or not ident:
        return None
    return f"https://europepmc.org/article/{source}/{ident}"


def _pdf_url(record: Dict[str, Any]) -> Optional[str]:
    for link in (record.get("fullTextUrlList") or {}).get("fullTextUrl") or []:
        if link.get("documentStyle") == "pdf" and link.get("availabilityCode") in ("OA", "F"):
            url = link.get("url")
            return str(url) if url else None
    return None
