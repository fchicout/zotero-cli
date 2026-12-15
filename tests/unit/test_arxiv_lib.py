from unittest.mock import MagicMock, Mock, patch

import arxiv
import pytest

from zotero_cli.core.exceptions import Unavailable
from zotero_cli.core.models import ResearchPaper
from zotero_cli.core.query_spec import QuerySpec, Unsupported
from zotero_cli.infra.arxiv_lib import ArxivLibGateway


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
@patch("zotero_cli.infra.arxiv_lib.arxiv.Search")
def test_search_returns_papers(MockSearch, MockClient):
    # Setup mocks
    mock_client_instance = MockClient.return_value

    # Create mock result objects that mimic arxiv.Result
    mock_result1 = MagicMock()
    mock_result1.get_short_id.return_value = "2301.00001v1"
    mock_result1.title = "Title 1"
    mock_result1.summary = "Abstract 1"
    mock_result1.authors = [Mock(), Mock()]
    mock_result1.authors[0].name = "Author 1"
    mock_result1.authors[1].name = "Author 2"
    mock_result1.published.year = 2023
    mock_result1.doi = "10.1234/doi1"
    mock_result1.pdf_url = "http://pdf1"
    mock_result1.journal_ref = "Journal 1"

    mock_result2 = MagicMock()
    mock_result2.get_short_id.return_value = "2301.00002v1"
    mock_result2.title = "Title 2"
    mock_result2.summary = "Abstract 2"
    mock_result2.authors = []
    mock_result2.published = None
    mock_result2.doi = None
    mock_result2.pdf_url = None
    mock_result2.journal_ref = None

    # The client.results() returns an iterator
    mock_client_instance.results.return_value = iter([mock_result1, mock_result2])

    # Action
    gateway = ArxivLibGateway()
    papers = list(gateway.search("test query", max_results=2))

    # Assertion
    assert len(papers) == 2

    assert isinstance(papers[0], ResearchPaper)
    assert papers[0].arxiv_id == "2301.00001v1"
    assert papers[0].title == "Title 1"
    assert papers[0].abstract == "Abstract 1"
    assert papers[0].authors == ["Author 1", "Author 2"]
    assert papers[0].year == "2023"
    assert papers[0].doi == "10.1234/doi1"
    assert papers[0].url == "http://pdf1"
    assert papers[0].publication == "Journal 1"

    assert isinstance(papers[1], ResearchPaper)
    assert papers[1].arxiv_id == "2301.00002v1"
    assert papers[1].year is None

    # Verify arguments to arxiv.Search
    MockSearch.assert_called_once_with(
        query="test query",
        max_results=2,
        sort_by=arxiv.SortCriterion.Relevance,
        sort_order=arxiv.SortOrder.Descending,
    )


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
@patch("zotero_cli.infra.arxiv_lib.arxiv.Search")
def test_search_extracts_doi_from_comment(MockSearch, MockClient):
    mock_client_instance = MockClient.return_value

    mock_result = MagicMock()
    mock_result.get_short_id.return_value = "2103.10433"
    mock_result.title = "Title"
    mock_result.summary = "Summary"
    mock_result.authors = []
    mock_result.published = None
    mock_result.doi = None  # Missing DOI field
    mock_result.comment = "Accepted at NeurIPS 2021. DOI: 10.1145/3442188.3445922"
    mock_result.journal_ref = None
    mock_result.pdf_url = "http://pdf"

    mock_client_instance.results.return_value = iter([mock_result])

    gateway = ArxivLibGateway()
    papers = list(gateway.search("query", max_results=1))

    assert len(papers) == 1
    assert papers[0].doi == "10.1145/3442188.3445922"


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
@patch("zotero_cli.infra.arxiv_lib.arxiv.Search")
def test_search_extracts_doi_from_journal_ref(MockSearch, MockClient):
    mock_client_instance = MockClient.return_value

    mock_result = MagicMock()
    mock_result.get_short_id.return_value = "2103.10433"
    mock_result.title = "Title"
    mock_result.summary = "Summary"
    mock_result.authors = []
    mock_result.published = None
    mock_result.doi = None
    mock_result.comment = None
    mock_result.journal_ref = "Nature 2021, doi:10.1038/s41586-021-03354-4"
    mock_result.pdf_url = "http://pdf"

    mock_client_instance.results.return_value = iter([mock_result])

    gateway = ArxivLibGateway()
    papers = list(gateway.search("query", max_results=1))

    assert len(papers) == 1
    assert papers[0].doi == "10.1038/s41586-021-03354-4"


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
@patch("zotero_cli.infra.arxiv_lib.arxiv.Search")
def test_count_returns_total_results_without_fetching_papers(MockSearch, MockClient):
    mock_client_instance = MockClient.return_value
    mock_feed = MagicMock()
    mock_feed.header.total_results = 4321
    mock_client_instance._parse_feed.return_value = mock_feed
    mock_client_instance._format_url.return_value = "https://export.arxiv.org/api/query?..."

    gateway = ArxivLibGateway()
    total = gateway.count("transformers")

    assert total == 4321
    MockSearch.assert_called_once_with(query="transformers", max_results=1)
    mock_client_instance._format_url.assert_called_once_with(MockSearch.return_value, 0, 1)
    mock_client_instance._parse_feed.assert_called_once_with(
        mock_client_instance._format_url.return_value, first_page=True
    )
    # The whole point: results() (which fetches full Result objects) is
    # never called for a count-only query.
    mock_client_instance.results.assert_not_called()


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
@patch("zotero_cli.infra.arxiv_lib.arxiv.Search")
def test_count_zero_results(MockSearch, MockClient):
    mock_client_instance = MockClient.return_value
    mock_feed = MagicMock()
    mock_feed.header.total_results = 0
    mock_client_instance._parse_feed.return_value = mock_feed

    gateway = ArxivLibGateway()
    assert gateway.count("no such papers exist xyz123") == 0


# ---- a service that rejects us fails fast and says why --------------------------------------


def _http_error(status: int) -> arxiv.HTTPError:
    return arxiv.HTTPError("https://export.arxiv.org/api/query", 0, status)


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
def test_the_client_is_paced_and_retries_only_a_little(MockClient):
    MockClient.return_value.results.return_value = iter([])

    list(ArxivLibGateway().search("anything"))

    MockClient.assert_called_once_with(num_retries=2, delay_seconds=3.0)


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
def test_a_429_while_searching_is_a_clear_unavailable_error(MockClient):
    def rejected():
        raise _http_error(429)
        yield  # pragma: no cover - makes this a generator like client.results()

    MockClient.return_value.results.return_value = rejected()
    papers = ArxivLibGateway().search("anything")

    with pytest.raises(Unavailable, match="rate limiting.*HTTP 429.*3 seconds"):
        list(papers)


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
def test_a_server_error_while_searching_names_the_status(MockClient):
    def broken():
        raise _http_error(503)
        yield  # pragma: no cover

    MockClient.return_value.results.return_value = broken()
    papers = ArxivLibGateway().search("anything")

    with pytest.raises(Unavailable, match="HTTP 503"):
        list(papers)


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
def test_a_429_while_counting_is_a_clear_unavailable_error(MockClient):
    MockClient.return_value._parse_feed.side_effect = _http_error(429)
    gateway = ArxivLibGateway()

    with pytest.raises(Unavailable, match="rate limiting"):
        gateway.count("anything")


class _FakeFeed:
    class header:  # noqa: N801 - mirrors the library's feed object
        total_results = 4321

    results: list = []


class _FakeArxivClient:
    def __init__(self, failure=None):
        self.failure = failure
        self.calls = []

    def _format_url(self, search, offset, page_size):
        self.calls.append(("url", search.max_results, offset, page_size))
        return "https://export.arxiv.org/api/query?x"

    def _parse_feed(self, url, first_page=False):
        self.calls.append(("feed", url, first_page))
        if self.failure:
            raise self.failure
        return _FakeFeed


def _result(title):
    return arxiv.Result(
        entry_id=f"http://arxiv.org/abs/2101.0000{len(title)}v1",
        title=title,
        summary="s",
        authors=[arxiv.Result.Author("Ann")],
    )


def test_search_page_is_one_request_with_the_total_and_the_papers(monkeypatch):
    from zotero_cli.infra import arxiv_lib

    fake = _FakeArxivClient()
    monkeypatch.setattr(arxiv_lib.arxiv, "Client", lambda **kwargs: fake)
    monkeypatch.setattr(_FakeFeed, "results", [_result("One"), _result("Three")])

    total, papers = ArxivLibGateway().search_page("agile", max_results=2)

    assert total == 4321
    assert [p.title for p in papers] == ["One", "Three"]
    assert [call[0] for call in fake.calls] == ["url", "feed"]
    assert fake.calls[0][1:] == (2, 0, 2)


def test_a_429_while_fetching_a_page_is_a_clear_unavailable_error(monkeypatch):
    from zotero_cli.infra import arxiv_lib

    monkeypatch.setattr(
        arxiv_lib.arxiv, "Client", lambda **kwargs: _FakeArxivClient(_http_error(429))
    )

    gateway = ArxivLibGateway()

    with pytest.raises(Unavailable, match="rate limiting"):
        gateway.search_page("agile")


# --- Issue #806: year window (by submission date); arXiv has no language field -----------------------

LIMITED = QuerySpec(("agile",), year_from=2020, year_to=2024, languages=("en",))


def test_arxiv_applies_the_years_but_not_the_languages():
    assert ArxivLibGateway().applied_limits(LIMITED) == {"years"}
    assert "submission" in ArxivLibGateway.limit_notes["years"]


def test_the_window_is_a_submission_date_range_anded_to_the_question():
    query = ArxivLibGateway().build_query(LIMITED)

    assert query == "(ti:agile OR abs:agile) AND submittedDate:[202001010000 TO 202412312359]"


def test_an_open_end_uses_the_extreme_dates():
    gateway = ArxivLibGateway()

    assert gateway.build_query(QuerySpec(("agile",), year_from=2020)).endswith(
        "[202001010000 TO 999912312359]"
    )
    assert gateway.build_query(QuerySpec(("agile",), year_to=2024)).endswith(
        "[000001010000 TO 202412312359]"
    )


def test_languages_are_left_out_and_strict_refuses():
    gateway = ArxivLibGateway()
    strict = QuerySpec(("agile",), languages=("en",), strict_limits=True)

    assert gateway.build_query(QuerySpec(("agile",), languages=("en",))) == "ti:agile OR abs:agile"
    with pytest.raises(Unsupported, match="languages"):
        gateway.build_query(strict)


# --- Issue #828: one request at a time, and a refusal is every caller's -----------------------------


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
def test_a_429_from_arxiv_leaves_it_alone_for_every_caller(MockClient):
    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE
    from zotero_cli.core.utils.rate_policies import policy_for

    MockClient.return_value._parse_feed.side_effect = _http_error(429)

    gateway = ArxivLibGateway()
    with pytest.raises(Unavailable):
        gateway.count("agile")

    assert (
        HOST_THROTTLE.cooldown_left("export.arxiv.org")
        > policy_for("export.arxiv.org").cooldown - 5
    )


@patch("zotero_cli.infra.arxiv_lib.arxiv.Client")
def test_arxiv_is_asked_one_request_at_a_time_and_the_place_is_given_back(MockClient):
    from zotero_cli.core.utils.host_throttle import HOST_THROTTLE

    MockClient.return_value._parse_feed.side_effect = _http_error(500)

    gateway = ArxivLibGateway()
    with pytest.raises(Unavailable):
        gateway.count("agile")

    # nobody holds arXiv's one place any more
    held = HOST_THROTTLE._records().transact("export.arxiv.org", lambda s, now: s.get("leases"))
    assert not held


def test_arxiv_allows_one_request_at_a_time_in_the_policy():
    from zotero_cli.core.utils.rate_policies import policy_for

    assert policy_for("export.arxiv.org").max_concurrent == 1
