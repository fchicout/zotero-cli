import re
from contextlib import contextmanager
from typing import Iterator, List, Tuple

import arxiv

from zotero_cli.core.exceptions import RateLimited, Unavailable
from zotero_cli.core.interfaces import ArxivGateway, CountedSearchProvider, QueryLimits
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
from zotero_cli.core.utils.host_throttle import HOST_THROTTLE
from zotero_cli.core.utils.rate_policies import policy_for

DOI_REGEX = r"10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+"

# arXiv asks API clients for at most one request every three seconds. The library waits
# `delay_seconds` between requests and retries a failed one `num_retries` times, so a
# service that is rejecting us (HTTP 429) costs a few seconds, not minutes of hammering
# it (it used to be ten retries five seconds apart).
ARXIV_DELAY_SECONDS = policy_for("export.arxiv.org").interval
ARXIV_RETRIES = 2


_ARXIV_HOST = "export.arxiv.org"
_POLICY = policy_for(_ARXIV_HOST)
# How long a place in arXiv's queue outlives one request (its retries and the waits between
# them), and one listing that reads several pages; a place nobody releases expires by itself.
_REQUEST_TTL = (ARXIV_RETRIES + 1) * _POLICY.timeout + ARXIV_RETRIES * ARXIV_DELAY_SECONDS + 5
_LISTING_TTL = 180.0


@contextmanager
def _turn(ttl: float = _REQUEST_TTL) -> Iterator[arxiv.Client]:
    """arXiv's turn, and a client for the call that takes it.

    Every call builds its own `arxiv.Client`, which spaces only the requests of that client: a
    loop of `count()` calls went out as fast as arXiv answered, against its "one request every
    three seconds". The calls of every process on this machine now share the host throttle
    (Issues #753, #756), and the place held while the request runs keeps them one at a time
    ("one connection at a time"), and after a refusal any of them met (Issue #828)."""
    with HOST_THROTTLE.acquire(
        _ARXIV_HOST,
        ARXIV_DELAY_SECONDS,
        max_concurrent=_POLICY.max_concurrent,
        lease_ttl=ttl,
    ):
        yield arxiv.Client(num_retries=ARXIV_RETRIES, delay_seconds=ARXIV_DELAY_SECONDS)


def _unavailable(error: arxiv.HTTPError) -> Unavailable:
    """A failed arXiv request as the CLI's own error (exit 5) with a message that says what
    to do, instead of the library's traceback."""
    if error.status == 429:
        HOST_THROTTLE.cool(_ARXIV_HOST, _POLICY.cooldown)  # every caller leaves arXiv alone
        return RateLimited(
            "arXiv is rate limiting requests from this address (HTTP 429). Wait a while "
            "(often an hour) and try again; the API allows one request every 3 seconds."
        )
    return Unavailable(f"arXiv could not be reached (HTTP {error.status}); try again later.")


# arXiv's API returns at most this many entries for one request.
_MAX_PAGE = 2000


class ArxivLibGateway(ArxivGateway, CountedSearchProvider, QueryLimits):
    query_scopes = frozenset({FIELDS_TITLE_ABSTRACT, FIELDS_ANYWHERE})
    # arXiv has no language metadata (Issue #806), and its date is the submission date.
    supported_limits = frozenset({LIMIT_YEARS})
    limit_notes = {LIMIT_YEARS: "the submission date"}

    def build_query(self, spec: QuerySpec) -> str:
        """arXiv's own dialect: `ti:` and `abs:` limit a term to the title and abstract, `all:`
        searches every field (Issue #751). The years are `submittedDate:[202001010000 TO
        202412312359]`, an open end being `000001010000` or `999912312359` (Issue #806)."""
        self.enforce_limits(spec)

        def term_expression(term: str) -> str:
            word = quote(term)
            if spec.fields == FIELDS_TITLE_ABSTRACT:
                return f"ti:{word} OR abs:{word}"
            return f"all:{word}"

        clauses = []
        if LIMIT_YEARS in self.applied_limits(spec):
            low = "000001010000" if spec.year_from is None else f"{spec.year_from}01010000"
            high = "999912312359" if spec.year_to is None else f"{spec.year_to}12312359"
            clauses.append(f"submittedDate:[{low} TO {high}]")
        return with_limits(combine(spec, term_expression), clauses)

    def search(
        self,
        query: str,
        max_results: int = 100,
        sort_by: str = "relevance",
        sort_order: str = "descending",
    ) -> Iterator[ResearchPaper]:
        """
        Searches arXiv using the `arxiv` python library.
        """

        criterion_map = {
            "relevance": arxiv.SortCriterion.Relevance,
            "lastUpdatedDate": arxiv.SortCriterion.LastUpdatedDate,
            "submittedDate": arxiv.SortCriterion.SubmittedDate,
        }

        order_map = {
            "ascending": arxiv.SortOrder.Ascending,
            "descending": arxiv.SortOrder.Descending,
        }

        criterion = criterion_map.get(sort_by, arxiv.SortCriterion.Relevance)
        order = order_map.get(sort_order, arxiv.SortOrder.Descending)

        # Construct the arXiv search object
        search = arxiv.Search(
            query=query, max_results=max_results, sort_by=criterion, sort_order=order
        )

        with _turn(_LISTING_TTL) as client:
            try:
                yield from self._map_results(client.results(search))
            except arxiv.HTTPError as error:
                raise _unavailable(error) from error

    @staticmethod
    def _map_results(results: Iterator[arxiv.Result]) -> Iterator[ResearchPaper]:
        for result in results:
            # Extract DOI with fallback
            doi = result.doi
            if not doi:
                # Secondary Target: Regex search on comment or journal_ref
                text_to_search = f"{result.comment or ''} {result.journal_ref or ''}"
                match = re.search(DOI_REGEX, text_to_search)
                if match:
                    doi = match.group(0)

            if doi:
                doi = doi.strip()

            # Map external library object to our internal Domain Model
            yield ResearchPaper(
                arxiv_id=result.get_short_id(),
                title=result.title,
                abstract=result.summary,
                authors=[a.name for a in result.authors],
                year=str(result.published.year) if result.published else None,
                doi=doi,
                url=result.pdf_url,
                pdf_url=result.pdf_url,
                publication=result.journal_ref,
            )

    def search_page(self, query: str, max_results: int = 10) -> Tuple[int, List[ResearchPaper]]:
        """The total and the first `max_results` papers from one request: the feed carries
        `opensearch:totalResults` with its entries, so a count and a first page cost one
        request of arXiv's one-every-3-seconds allowance, not two (Issue #752)."""
        size = max(1, min(max_results, _MAX_PAGE))
        search = arxiv.Search(query=query, max_results=size)
        with _turn() as client:
            url = client._format_url(search, 0, size)
            try:
                feed = client._parse_feed(url, first_page=True)
            except arxiv.HTTPError as error:
                raise _unavailable(error) from error
        return int(feed.header.total_results), list(self._map_results(iter(feed.results)))

    def count(self, query: str) -> int:
        """
        Returns the total result count for a query, reading it straight off
        the Atom feed's <opensearch:totalResults> from a single-item page
        request rather than fetching/discarding up to max_results full
        results just to count them (Issue #181).

        `arxiv.Client.results()`/`._results()` already fetches this same
        total as part of the first page's feed metadata
        (`feed.header.total_results`) - it's just not surfaced through the
        public API, so this reaches one layer down to `_format_url`/
        `_parse_feed` (both are the library's own internal helpers, not
        third-party-private state we're guessing at).
        """
        search = arxiv.Search(query=query, max_results=1)
        with _turn() as client:
            url = client._format_url(search, 0, 1)
            try:
                feed = client._parse_feed(url, first_page=True)
            except arxiv.HTTPError as error:
                raise _unavailable(error) from error
        return int(feed.header.total_results)
