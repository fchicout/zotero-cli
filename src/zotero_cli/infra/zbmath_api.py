import logging
import re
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

_ZBL_NUMBER = re.compile(r"^\d+\.\d+$")
# What zbMATH puts where a review it may not show would be.
_WITHHELD = "conflicting licenses"
_SEARCH_ENDPOINT = "document/_search"


class ZBMathAPIClient(PagedSearchClient, MetadataProvider):
    provider_name = "zbMATH Open"
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})

    def __init__(self) -> None:
        # zbMATH base URL
        base_url = "https://api.zbmath.org/v1"
        super().__init__(base_url=base_url)

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata for the given identifier (a Zbl number such as 1020.68771, or
        a DOI): a one-record search on `an:` or `doi:`.
        """
        identifier = identifier.strip()
        if "/" in identifier and "." in identifier:  # Likely a DOI
            query = f"doi:{identifier}"
        elif _ZBL_NUMBER.match(identifier):
            query = f"an:{identifier}"
        else:
            return None

        def fetch() -> Optional[ResearchPaper]:
            endpoint, params = self._page_request(query, 0, 1)
            records = self._records(self._get(endpoint=endpoint, params=params).json())
            return self._map_to_research_paper(records[0]) if records else None

        return self._lookup(identifier, fetch)

    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    language_codes = ENGLISH_NAME  # `la:` takes English names: English, Portuguese, German

    def build_query(self, spec: QuerySpec) -> str:
        """zbMATH's dialect: `ti:` and `ab:` limit a term, `|` is OR and `&` is AND. The limits
        are fielded terms ANDed to the question (Issue #804): `py:2020-2024` (`py:2020-` and
        `py:-2024` for an open end) and `la:English`, several as `(la:English | la:German)`."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            if spec.fields == FIELDS_TITLE_ABSTRACT:
                return f"ti:{word} | ab:{word}"
            return word

        applied = self.applied_limits(spec)
        clauses = []
        if LIMIT_YEARS in applied:
            low = "" if spec.year_from is None else spec.year_from
            high = "" if spec.year_to is None else spec.year_to
            clauses.append(f"py:{low}-{high}")
        if LIMIT_LANGUAGES in applied:
            names = [f"la:{name}" for name in self.language_values(spec)]
            clauses.append(names[0] if len(names) == 1 else f"({' | '.join(names)})")
        question = combine(spec, term_expression, any_operator="|", all_operator="&")
        return with_limits(question, clauses, "&")

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        # Pages are numbered from 0.
        return _SEARCH_ENDPOINT, {
            "search_string": query,
            "page": offset // limit,
            "results_per_page": limit,
        }

    def _total(self, data: Dict[str, Any]) -> int:
        return int((data.get("status") or {}).get("nr_total_results") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list(data.get("result") or [])

    def _map_to_research_paper(self, item: Dict[str, Any]) -> ResearchPaper:
        title = (item.get("title") or {}).get("title") or ""
        authors = [
            str(author["name"])
            for author in (item.get("contributors") or {}).get("authors") or []
            if isinstance(author, dict) and author.get("name")
        ]
        doi = next(
            (
                link.get("identifier")
                for link in item.get("links") or []
                if isinstance(link, dict) and link.get("type") == "doi"
            ),
            None,
        )
        year = str(item.get("year")) if item.get("year") else None
        return ResearchPaper(
            title=title,
            abstract=_review(item),
            authors=authors,
            publication=(item.get("source") or {}).get("source") or "",
            year=year,
            doi=doi,
            url=item.get("zbmath_url")
            or (f"https://zbmath.org/{item['id']}" if item.get("id") else None),
        )


def _review(item: Dict[str, Any]) -> str:
    """The review or summary zbMATH shows, unless it says it may not show it."""
    for contribution in item.get("editorial_contributions") or []:
        text = contribution.get("text") or ""
        if contribution.get("contribution_type") in ("review", "summary") and text:
            return "" if _WITHHELD in text else str(text)
    return ""
