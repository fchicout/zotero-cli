"""A client for a provider whose search answers with a page of records and the total matches
(Issue #752): `search`, `count` and `search_page` from five small hooks, so that each new source
is a description of its request and its answer, not another copy of the paging loop."""

import logging
from abc import abstractmethod
from typing import Any, Dict, Iterator, List, Optional, Tuple

from zotero_cli.core.interfaces import (
    CountableMetadataProvider,
    CountedSearchProvider,
    SearchableMetadataProvider,
)
from zotero_cli.core.models import ResearchPaper
from zotero_cli.infra.base_api_client import REQUEST_ERRORS, BaseAPIClient

logger = logging.getLogger(__name__)


class PagedSearchClient(
    BaseAPIClient, SearchableMetadataProvider, CountableMetadataProvider, CountedSearchProvider
):
    # The most records one request may ask for.
    max_per_page = 100

    @abstractmethod
    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        """The endpoint and parameters that ask for `limit` records from `offset`;
        `count_only` says the records are not wanted, so a provider may ask for less of each."""

    @abstractmethod
    def _total(self, data: Dict[str, Any]) -> int:
        """The number of matches an answer reports."""

    @abstractmethod
    def _records(self, data: Dict[str, Any]) -> List[Any]:
        """The records an answer carries."""

    @abstractmethod
    def _map_to_research_paper(self, record: Any) -> ResearchPaper:
        """One record as a paper."""

    def _map_hit(self, record: Any) -> ResearchPaper:
        """A search result as a paper; by default the same as any record."""
        return self._map_to_research_paper(record)

    def _search_extras(self, sort_by: str, sort_order: str) -> Dict[str, Any]:
        """Extra request parameters for a `search` (a provider that can sort adds them). By
        default none: the provider's relevance order is used, and a request to sort says so."""
        if sort_by != "relevance":
            logger.debug(
                "%s does not sort by %s (%s); its relevance order is used.",
                self._provider_label(),
                sort_by,
                sort_order,
            )
        return {}

    def _fetch_page(
        self,
        query: str,
        offset: int,
        limit: int,
        doing: str,
        count_only: bool = False,
        extras: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        endpoint, params = self._page_request(query, offset, limit, count_only)
        params = {**params, **(extras or {})}
        try:
            data = self._get(endpoint=endpoint, params=params).json()
            if not isinstance(data, dict):
                raise ValueError("the answer is not a JSON object")
            return data
        except REQUEST_ERRORS as error:
            raise self._failure(error, f"{doing} {query!r}") from error

    def count(self, query: str) -> int:
        """The total matches, from a one-item request (never 0 for a failed one)."""
        data = self._fetch_page(query, 0, 1, "counting results for", count_only=True)
        return self._number(self._total(data))

    def search_page(self, query: str, max_results: int = 10) -> Tuple[int, List[ResearchPaper]]:
        data = self._fetch_page(
            query, 0, max(1, min(max_results, self.max_per_page)), "searching for"
        )
        papers = [self._map_hit(r) for r in self._records(data)[:max_results]]
        return self._number(self._total(data)), papers

    def search(
        self,
        query: str,
        max_results: int = 100,
        sort_by: str = "relevance",
        sort_order: str = "descending",
    ) -> Iterator[ResearchPaper]:
        """Pages through the matches. `sort_by` and `sort_order` are accepted for parity with
        the other sources and not honoured: the provider's relevance order is used."""
        limit = max(1, min(max_results, self.max_per_page))
        extras = self._search_extras(sort_by, sort_order)
        offset = fetched = 0
        while fetched < max_results:
            data = self._fetch_page(query, offset, limit, "searching for", extras=extras)
            records = self._records(data)
            if not records:
                return
            for record in records:
                yield self._map_hit(record)
                fetched += 1
                if fetched >= max_results:
                    return
            offset += len(records)
            total = self._number(self._total(data))
            if total and offset >= total:
                return

    @staticmethod
    def _number(value: Any) -> int:
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0
