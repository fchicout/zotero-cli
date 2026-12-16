import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import requests

from zotero_cli.core.interfaces import (
    MetadataProvider,
)
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.query_spec import (
    LIMIT_YEARS,
    QuerySpec,
    Unsupported,
    attach_limits,
    split_limits,
)
from zotero_cli.core.utils.provider_notes import SEMANTIC_SCHOLAR_KEY_EXPIRY
from zotero_cli.infra.base_api_client import is_not_found
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)

# Semantic Scholar's max results per page for /paper/search

_SEARCH_FIELDS = (
    "title,abstract,authors,year,venue,externalIds,url,references.externalIds,openAccessPdf"
)

# A refused key is refused on every request: said once per run (Issue #732). So is a rate limit,
# which a batch of lookups meets again and again (Issue #780).
_refusal_reported = False
_rate_limit_reported = False


def _report_failure(error: Exception, doing: str, has_key: bool) -> None:
    """Logs a failed request: a 401/403 or a 429 as one warning without a traceback (that is
    logged at debug level, so `-v` shows it), anything else with its traceback."""
    global _refusal_reported, _rate_limit_reported
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if status == 429:
        logger.debug(f"SemanticScholarAPIClient: rate limited while {doing}", exc_info=error)
        if not _rate_limit_reported:
            _rate_limit_reported = True
            logger.warning(
                "Semantic Scholar is rate limiting requests (429); continuing without its "
                "results for the lookups it refuses. It allows about one request a second: "
                "try again in a moment."
            )
        return
    if status not in (401, 403):
        logger.error(f"SemanticScholarAPIClient: Error {doing}", exc_info=error)
        return
    logger.debug(f"SemanticScholarAPIClient: refused while {doing}", exc_info=error)
    if _refusal_reported:
        return
    _refusal_reported = True
    refused, advice = (
        (
            "the API key",
            f"Check semantic_scholar_api_key, or remove it. {SEMANTIC_SCHOLAR_KEY_EXPIRY}",
        )
        if has_key
        else ("the request", "Try again later, or set semantic_scholar_api_key.")
    )
    logger.warning(
        f"Semantic Scholar refused {refused} ({status}); continuing without its results. {advice}"
    )


class SemanticScholarAPIClient(PagedSearchClient, MetadataProvider):
    provider_name = "Semantic Scholar"
    refused_key_advice = f"Check the API key, or remove it. {SEMANTIC_SCHOLAR_KEY_EXPIRY}"

    def __init__(self, api_key: Optional[str] = None):
        # 1 request per second, kept polite (see rate_policies); the base client paces every
        # request (and each retry after a 429) through the process-wide host throttle (#715).
        super().__init__(base_url="https://api.semanticscholar.org/graph/v1/paper")
        self.api_key = api_key or os.environ.get("SEMANTIC_SCHOLAR_API_KEY")
        if self.api_key:
            self.session.headers["x-api-key"] = self.api_key

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata from Semantic Scholar.
        Identifier can be a DOI, arXiv ID, or S2 Paper ID.
        """
        # Semantic Scholar ID format: DOI:10.xxx or ARXIV:xxxx
        s2_id = identifier
        if "10." in identifier and not identifier.startswith("DOI:"):
            s2_id = f"DOI:{identifier}"
        elif "arxiv" in identifier.lower() and not identifier.upper().startswith("ARXIV:"):
            # Basic handling, might need more robust parsing if identifier is a URL
            pass

        fields = _SEARCH_FIELDS

        try:
            response = self._get(endpoint=s2_id, params={"fields": fields})

            data = response.json()
            return self._map_to_research_paper(data)

        except requests.exceptions.HTTPError as e:
            if not is_not_found(e):
                self._report(e, f"fetching metadata for {identifier}")
            return None
        except Exception as e:
            self._report(e, f"fetching metadata for {identifier}")
            return None

    # The year range is a request parameter (`year=2020-2024`); there is no language filter
    # (Issue #808). The range travels with the question (attach_limits) to _page_request.
    supported_limits = frozenset({LIMIT_YEARS})

    def build_query(self, spec: QuerySpec) -> str:
        """Its plain search has no OR operator: only a single term can be asked (Issue #751)."""
        self.enforce_limits(spec)
        if len(spec.terms) > 1:
            raise Unsupported(
                "Semantic Scholar's plain search has no OR operator, so it cannot be asked "
                f"for {len(spec.terms)} terms at once; ask for one term, or use another source."
            )
        question = super().build_query(spec)
        if LIMIT_YEARS not in self.applied_limits(spec):
            return question
        low = "" if spec.year_from is None else str(spec.year_from)
        high = "" if spec.year_to is None else str(spec.year_to)
        window = low if low == high else f"{low}-{high}"
        return attach_limits(question, year=window)

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        fields = "title" if count_only else _SEARCH_FIELDS
        question, limits = split_limits(query)
        params: Dict[str, Any] = {
            "query": question,
            "fields": fields,
            "limit": limit,
            "offset": offset,
        }
        if limits.get("year"):
            params["year"] = limits["year"]
        return "search", params

    def _total(self, data: Dict[str, Any]) -> int:
        return int(data.get("total") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list(data.get("data") or [])

    def _report(self, error: Exception, doing: str) -> None:
        _report_failure(error, doing, has_key=bool(self.api_key))

    def _map_to_research_paper(self, data: dict) -> ResearchPaper:
        # Extract authors
        authors = [a["name"] for a in data.get("authors", []) if "name" in a]

        # Extract Identifiers
        external_ids = data.get("externalIds", {})
        doi = external_ids.get("DOI")
        arxiv_id = external_ids.get("ArXiv")

        # Extract PDF URL
        pdf_url = data.get("openAccessPdf", {}).get("url") if data.get("openAccessPdf") else None

        # Extract References (DOIs only for now)
        references = []
        for ref in data.get("references") or []:
            if ref.get("externalIds") and "DOI" in ref["externalIds"]:
                references.append(ref["externalIds"]["DOI"])

        return ResearchPaper(
            title=data.get("title", ""),
            abstract=data.get("abstract", ""),
            arxiv_id=arxiv_id,
            authors=authors,
            publication=data.get("venue", ""),
            year=str(data.get("year")) if data.get("year") else None,
            doi=doi,
            url=data.get("url"),
            pdf_url=pdf_url,
            references=references,
            citation_count=len(references),  # Approximate based on fetched refs
        )
