import logging
from typing import Any, Dict, List, Optional, Tuple

import requests

from zotero_cli.core.interfaces import (
    MetadataProvider,
)
from zotero_cli.core.models import ResearchPaper
from zotero_cli.infra.base_api_client import is_not_found
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)

# CORE's search endpoint's max results per page (api.core.ac.uk/docs/v3).

_SEARCH_ENDPOINT = "search/works"


class CoreAPIClient(PagedSearchClient, MetadataProvider):
    """
    Client for the CORE (core.ac.uk) open-access aggregator's search API v3
    (Issue #190). Requires a free API key (registration at core.ac.uk); the
    free tier is rate-limited to 3,000 requests/month, 3 req/s.
    """

    def __init__(self, api_key: Optional[str] = None) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        super().__init__(base_url="https://api.core.ac.uk/v3", headers=headers)
        self.api_key = api_key

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves paper metadata from CORE. Supports a numeric CORE work ID
        (direct GET /works/{id}) or a DOI (search by `doi:"<doi>"`, taking
        the best match - CORE's v3 API has no separate DOI-lookup endpoint).
        """
        try:
            clean_id = identifier.strip()
            if clean_id.isdigit():
                response = self._get(endpoint=f"works/{clean_id}")
                data = response.json()
                return self._map_to_research_paper(data)

            response = self._get(
                endpoint=_SEARCH_ENDPOINT,
                params={"q": f'doi:"{clean_id}"', "limit": 1},
            )
            data = response.json()
            results = data.get("results", [])
            if not results:
                return None
            return self._map_to_research_paper(results[0])
        except requests.exceptions.HTTPError as e:
            if is_not_found(e):
                return None
            logger.exception(f"CoreAPIClient: Error fetching metadata for {identifier}")
            return None
        except Exception:
            logger.exception(f"CoreAPIClient: Error fetching metadata for {identifier}")
            return None

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        return _SEARCH_ENDPOINT, {"q": query, "limit": limit, "offset": offset}

    def _total(self, data: Dict[str, Any]) -> int:
        return int(data.get("totalHits") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list(data.get("results") or [])

    def _map_to_research_paper(self, item: Dict[str, Any]) -> ResearchPaper:
        title = item.get("title") or ""
        abstract = item.get("abstract") or ""

        authors: List[str] = [
            str(a["name"]) for a in item.get("authors", []) if isinstance(a, dict) and a.get("name")
        ]

        year = str(item.get("yearPublished")) if item.get("yearPublished") else None
        doi = item.get("doi")
        publication = item.get("publisher")
        url = item.get("downloadUrl") or item.get("sourceFulltextUrls", [None])[0]

        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=publication,
            year=year,
            doi=doi,
            url=url,
            pdf_url=item.get("downloadUrl"),
        )
