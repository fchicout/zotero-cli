import logging
from typing import Any, Dict, List, Optional, Tuple

from zotero_cli.core.interfaces import MetadataProvider
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    FIELDS_TITLE_ABSTRACT,
    LIMIT_YEARS,
    QuerySpec,
    combine,
    quote,
    with_limits,
)
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)


# The record fields a paper is built from; asking for no more keeps each answer small.
_FIELDS = (
    "titles,abstracts,authors.full_name,arxiv_eprints,dois,publication_info,"
    "collaborations,report_numbers,control_number"
)


class InspireHEPAPIClient(PagedSearchClient, MetadataProvider):
    provider_name = "INSPIRE-HEP"
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    supported_limits = frozenset({LIMIT_YEARS})  # no language field was found (Issue #803)

    def __init__(self) -> None:
        # INSPIRE-HEP base URL
        base_url = "https://inspirehep.net/api/literature"
        super().__init__(base_url=base_url)

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata for the given identifier (DOI, arXiv ID, or INSPIRE ID).
        """

        def fetch() -> Optional[ResearchPaper]:
            # Determine prefix based on identifier format
            query = identifier
            if "/" in identifier and "." in identifier:  # DOI
                query = f"doi {identifier}"
            elif identifier.startswith("hal-"):  # HAL ID (skip)
                return None
            elif "." in identifier and (identifier[0].isdigit() or "/" in identifier):  # arXiv
                query = f"eprint {identifier}"
            elif identifier.replace(".", "").isdigit():  # Likely INSPIRE ID (recid)
                query = f"recid {identifier}"

            params = {"q": query, "format": "json"}

            response = self._get(params=params)
            data = response.json()

            # INSPIRE returns 'hits' -> 'hits'
            hits = data.get("hits", {}).get("hits", [])
            if not hits:
                return None

            # Map the first hit (metadata is inside 'metadata' key of the hit)
            return self._map_to_research_paper(hits[0].get("metadata", {}))

        return self._lookup(identifier, fetch)

    def build_query(self, spec: QuerySpec) -> str:
        """INSPIRE's own query language: `t` is the title, `ab` the abstract, and the operators
        are lower-case (Issue #745). `date 2020->2024` limits the years (`date 2020->` and
        `date ->2024` for an open end; Issue #803). INSPIRE has no language field, so a language
        limit is reported as not applied."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            if spec.fields == FIELDS_TITLE_ABSTRACT:
                return f"t {word} or ab {word}"
            return word

        clauses = []
        if LIMIT_YEARS in self.applied_limits(spec):
            low = "" if spec.year_from is None else spec.year_from
            high = "" if spec.year_to is None else spec.year_to
            clauses.append(f"date {low}->{high}")
        question = combine(spec, term_expression, any_operator="or", all_operator="and")
        return with_limits(question, clauses, "and")

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        # INSPIRE pages by number (from 1) and size, so `offset` is a multiple of `limit`.
        return "", {
            "q": query,
            "size": limit,
            "page": offset // limit + 1,
            "fields": "titles" if count_only else _FIELDS,
        }

    def _total(self, data: Dict[str, Any]) -> int:
        return int((data.get("hits") or {}).get("total") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        """Each hit's `metadata`, which is what a paper is built from."""
        hits = (data.get("hits") or {}).get("hits") or []
        return [hit.get("metadata") or {} for hit in hits]

    def _map_to_research_paper(self, metadata: Dict[str, Any]) -> ResearchPaper:
        # Title
        titles = metadata.get("titles", [])
        title = titles[0].get("title") if titles else ""

        # Abstract
        abstracts = metadata.get("abstracts", [])
        abstract = abstracts[0].get("value") if abstracts else ""

        # Authors
        authors = []
        for author in metadata.get("authors", []):
            if author.get("full_name"):
                authors.append(author["full_name"])

        # Publication info
        pub_info = metadata.get("publication_info", [])
        journal = pub_info[0].get("journal_title") if pub_info else ""
        year = str(pub_info[0].get("year")) if pub_info and pub_info[0].get("year") else None

        # DOI
        dois = metadata.get("dois", [])
        doi = dois[0].get("value") if dois else None

        # arXiv
        arxiv_id = None
        arxiv_list = metadata.get("arxiv_eprints", [])
        if arxiv_list:
            arxiv_id = arxiv_list[0].get("value")

        # Extra HEP fields
        extra_parts = []
        collaborations = metadata.get("collaborations", [])
        if collaborations:
            names = [c.get("value") for c in collaborations if c.get("value")]
            if names:
                extra_parts.append(f"Collaborations: {', '.join(names)}")

        report_numbers = metadata.get("report_numbers", [])
        if report_numbers:
            nums = [r.get("value") for r in report_numbers if r.get("value")]
            if nums:
                extra_parts.append(f"Report Numbers: {', '.join(nums)}")

        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=journal,
            year=year,
            doi=doi,
            arxiv_id=arxiv_id,
            url=f"https://inspirehep.net/literature/{metadata.get('control_number')}"
            if metadata.get("control_number")
            else None,
            extra="\n".join(extra_parts) if extra_parts else None,
        )
