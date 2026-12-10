import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

import requests

from zotero_cli.core.interfaces import MetadataProvider
from zotero_cli.core.models import ProviderUsage, ResearchPaper
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    FIELDS_TITLE_ABSTRACT,
    LIMIT_LANGUAGES,
    LIMIT_YEARS,
    QuerySpec,
    attach_limits,
    combine,
    quote,
    split_limits,
)
from zotero_cli.core.utils.normalization import strip_doi_prefix
from zotero_cli.infra.base_api_client import is_not_found
from zotero_cli.infra.paged_search import PagedSearchClient

logger = logging.getLogger(__name__)

# A query that starts with this is sent as OpenAlex's title-and-abstract filter.
_TITLE_ABSTRACT_FILTER = "title_and_abstract.search:"


def _year_range(spec: QuerySpec) -> str:
    """OpenAlex's `publication_year` filter: `2020-2024`, `>2019` or `<2025` (a bound is
    exclusive in the open forms)."""
    if spec.year_from is not None and spec.year_to is not None:
        return f"{spec.year_from}-{spec.year_to}"
    if spec.year_from is not None:
        return f">{spec.year_from - 1}"
    return f"<{(spec.year_to or 0) + 1}"


class OpenAlexAPIClient(PagedSearchClient, MetadataProvider):
    provider_name = "OpenAlex"
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    # Both are `filter` expressions (Issue #800). The language is detected by OpenAlex from the
    # text and some works have none, so a language limit leaves those out.
    supported_limits = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    limit_notes = {LIMIT_LANGUAGES: "detected from the text; works with none are left out"}
    # OpenAlex's max results per page (https://api.openalex.org/works?per-page=N)
    max_per_page = 200

    def __init__(self, email: Optional[str] = None, api_key: Optional[str] = None):
        # OpenAlex's "polite pool" wants a contact address in the User-Agent.
        super().__init__(base_url="https://api.openalex.org/works", contact_email=email)
        # Issue #420: a free OpenAlex account gets a key with a daily usage
        # allowance; sent as `api_key=` on every request (the session merges
        # it into each call's own params).
        self.api_key = api_key
        if api_key:
            self.session.params = {"api_key": api_key}  # type: ignore[assignment]

    def get_paper_metadata(self, identifier: str) -> Optional[ResearchPaper]:
        """
        Retrieves full paper metadata for the given identifier (DOI or OpenAlex ID).
        """
        try:
            # Handle DOI if it starts with https://doi.org/
            clean_id = identifier
            if identifier.startswith("https://doi.org/"):
                clean_id = identifier.replace("https://doi.org/", "")

            # OpenAlex endpoint for DOI is works/https://doi.org/DOI
            # But the BaseAPIClient joins base_url/endpoint.
            # OpenAlex works best if we use the canonical DOI URL as the ID.
            if "/" in clean_id and "." in clean_id:  # Likely a DOI
                endpoint = f"https://doi.org/{clean_id}"
            else:
                endpoint = clean_id

            response = self._get(endpoint=endpoint)
            data = response.json()
            return self._map_to_research_paper(data)

        except requests.exceptions.HTTPError as e:
            if is_not_found(e):
                return None
            logger.exception(f"OpenAlexAPIClient: Error fetching metadata for {identifier}")
            return None
        except Exception:
            logger.exception(f"OpenAlexAPIClient: Error fetching metadata for {identifier}")
            return None

    def _note_usage(self, response: requests.Response) -> None:
        """OpenAlex sends its daily budget (in USD) with every answer: the limit, what is left
        and the seconds until it resets (Issue #755)."""
        headers: Mapping[str, str] = response.headers or {}
        try:
            limit = float(headers["x-ratelimit-limit-usd"])
            remaining = float(headers["x-ratelimit-remaining-usd"])
        except (KeyError, ValueError):
            return
        try:
            resets_at: Optional[datetime] = datetime.now(timezone.utc) + timedelta(
                seconds=float(headers["x-ratelimit-reset"])
            )
        except (KeyError, ValueError):
            resets_at = None
        self.last_usage = ProviderUsage(limit, remaining, "USD", resets_at)

    def _quota_spent(
        self, response: Optional[requests.Response], retry_after: Optional[float]
    ) -> bool:
        """A 429 whose answer says `daily_budget` is the day's allowance spent."""
        if response is not None:
            try:
                if response.json().get("reason") == "daily_budget":
                    return True
            except ValueError:
                pass
        return super()._quota_spent(response, retry_after)

    def _quota_resets_at(self, retry_after: Optional[float]) -> Optional[datetime]:
        """The budget resets at midnight UTC when the answer gives no wait."""
        if retry_after is not None:
            return super()._quota_resets_at(retry_after)
        tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
        return datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=timezone.utc)

    def build_query(self, spec: QuerySpec) -> str:
        """OpenAlex's plain `search` also looks in the full text, which arXiv and most sources
        do not. `title_and_abstract.search:` is a filter that limits it (Issue #753): a query
        that starts with it is sent as that filter, the rest as a plain search."""
        self.enforce_limits(spec)
        words = combine(spec, quote)
        question = (
            f"{_TITLE_ABSTRACT_FILTER}{words}" if spec.fields == FIELDS_TITLE_ABSTRACT else words
        )
        applied = self.applied_limits(spec)
        filters = []
        if LIMIT_YEARS in applied:
            filters.append(f"publication_year:{_year_range(spec)}")
        if LIMIT_LANGUAGES in applied:
            filters.append(f"language:{'|'.join(self.language_values(spec))}")
        # The limits are filters whatever the scope, so they travel beside the question (#799).
        return attach_limits(question, filter=",".join(filters))

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        question, limits = split_limits(query)
        params: Dict[str, Any] = (
            {"filter": question}
            if question.startswith(_TITLE_ABSTRACT_FILTER)
            else {"search": question}
        )
        if limits.get("filter"):
            params["filter"] = ",".join(filter(None, [params.get("filter"), limits["filter"]]))
        params["per-page"] = limit
        params["page"] = offset // limit + 1
        if count_only:
            params["select"] = "id"  # the total is in `meta`, whatever the records carry
        return "", params

    def _total(self, data: Dict[str, Any]) -> int:
        return int((data.get("meta") or {}).get("count") or 0)

    def _records(self, data: Dict[str, Any]) -> List[Any]:
        return list(data.get("results") or [])

    def _search_extras(self, sort_by: str, sort_order: str) -> Dict[str, Any]:
        """Relevance order is OpenAlex's own, and applies only to a `search`; any other
        `sort_by` sorts by publication date."""
        if sort_by == "relevance":
            return {}
        direction = "asc" if sort_order == "ascending" else "desc"
        return {"sort": f"publication_date:{direction}"}

    def _map_to_research_paper(self, data: Dict[str, Any]) -> ResearchPaper:
        # Title
        title = data.get("display_name") or ""

        # Abstract (Reconstruct from inverted index)
        abstract = self._reconstruct_abstract(data.get("abstract_inverted_index"))

        # Authors
        authors = []
        for authorship in data.get("authorships", []):
            author = authorship.get("author", {})
            if author.get("display_name"):
                authors.append(author["display_name"])

        # Publication (Journal)
        publication = ""
        primary_location = data.get("primary_location") or {}
        source = primary_location.get("source") or {}
        if source.get("display_name"):
            publication = source["display_name"]

        # PDF URL
        pdf_url = None
        best_oa_location = data.get("best_oa_location") or {}
        if best_oa_location.get("pdf_url"):
            pdf_url = best_oa_location["pdf_url"]

        return ResearchPaper(
            title=title,
            abstract=abstract,
            authors=authors,
            publication=publication,
            year=str(data.get("publication_year")) if data.get("publication_year") else None,
            doi=strip_doi_prefix(data.get("doi") or "") or None,  # a URL there (#731)
            url=data.get("id"),  # OpenAlex ID is a URL
            pdf_url=pdf_url,
        )

    def _reconstruct_abstract(self, inverted_index: Optional[Dict[str, List[int]]]) -> str:
        """
        OpenAlex stores abstracts as an inverted index for legal reasons.
        We must reconstruct it.
        """
        if not inverted_index:
            return ""

        # Determine the length of the abstract
        max_index = 0
        for indices in inverted_index.values():
            if indices:
                max_index = max(max_index, max(indices))

        # Create a list of words in the correct positions
        word_list = [""] * (max_index + 1)
        for word, indices in inverted_index.items():
            for idx in indices:
                word_list[idx] = word

        return " ".join(word_list)
