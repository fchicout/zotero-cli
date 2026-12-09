"""Issue #752: search, count and search_page from one description of a provider's request."""

from typing import Any, Dict, List, Tuple

import pytest
import requests

from zotero_cli.core.exceptions import RateLimited, Unavailable
from zotero_cli.core.interfaces import (
    CountableMetadataProvider,
    CountedSearchProvider,
    SearchableMetadataProvider,
)
from zotero_cli.core.models import ResearchPaper
from zotero_cli.infra.core_api import CoreAPIClient
from zotero_cli.infra.doaj_api import DOAJAPIClient
from zotero_cli.infra.paged_search import PagedSearchClient
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient


class _Answer:
    def __init__(self, data):
        self.data = data

    def json(self):
        return self.data


class _Fake(PagedSearchClient):
    """A provider with 25 matches that pages with offset and limit."""

    max_per_page = 10
    TOTAL = 25

    def __init__(self):
        super().__init__(base_url="https://example.test", min_request_interval=0)
        self.requests: List[Dict[str, Any]] = []
        self.failure: Exception | None = None

    def _page_request(
        self, query: str, offset: int, limit: int, count_only: bool = False
    ) -> Tuple[str, Dict[str, Any]]:
        return "search", {"q": query, "offset": offset, "limit": limit, "count_only": count_only}

    def _total(self, data):
        return data["total"]

    def _records(self, data):
        return data["records"]

    def _map_to_research_paper(self, record):
        return ResearchPaper(title=f"paper {record}", abstract="")

    def _get(self, endpoint="", params=None, deadline=None):
        self.requests.append(dict(params or {}))
        if self.failure:
            raise self.failure
        offset, limit = params["offset"], params["limit"]
        ids = list(range(offset, min(offset + limit, self.TOTAL)))
        return _Answer({"total": self.TOTAL, "records": ids})


def test_the_capabilities_are_all_there():
    client = _Fake()

    assert isinstance(client, SearchableMetadataProvider)
    assert isinstance(client, CountableMetadataProvider)
    assert isinstance(client, CountedSearchProvider)


def test_count_is_one_one_item_request_that_asks_for_no_records():
    client = _Fake()

    assert client.count("agile") == 25
    assert client.requests == [{"q": "agile", "offset": 0, "limit": 1, "count_only": True}]


def test_search_page_is_one_request_with_the_total_and_the_first_papers():
    client = _Fake()

    total, papers = client.search_page("agile", max_results=4)

    assert total == 25
    assert [p.title for p in papers] == ["paper 0", "paper 1", "paper 2", "paper 3"]
    assert len(client.requests) == 1


def test_search_page_never_asks_for_more_than_a_request_may():
    client = _Fake()

    total, papers = client.search_page("agile", max_results=500)

    assert (total, len(papers)) == (25, 10)
    assert client.requests[0]["limit"] == 10


def test_search_pages_until_the_matches_or_max_results_run_out():
    client = _Fake()

    assert len(list(client.search("agile", max_results=100))) == 25
    assert [r["offset"] for r in client.requests] == [0, 10, 20]

    client.requests.clear()
    assert len(list(client.search("agile", max_results=12))) == 12
    assert [r["limit"] for r in client.requests] == [10, 10]


def test_search_with_a_small_max_asks_for_just_that_many():
    client = _Fake()

    assert len(list(client.search("agile", max_results=3))) == 3
    assert [r["limit"] for r in client.requests] == [3]


@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_failed_request_raises_for_every_call(call):
    client = _Fake()
    client.failure = requests.exceptions.ConnectionError("down")

    with pytest.raises(Unavailable, match="agile"):
        _drive(client, call)


@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_rate_limit_is_rate_limited_for_every_call(call):
    client = _Fake()
    response = requests.Response()
    response.status_code = 429
    client.failure = requests.exceptions.HTTPError("429", response=response)

    with pytest.raises(RateLimited):
        _drive(client, call)


def test_an_answer_that_is_not_an_object_is_unavailable():
    client = _Fake()
    client._get = lambda **kwargs: _Answer([1, 2])  # type: ignore[method-assign]

    with pytest.raises(Unavailable, match="could not be read"):
        client.count("agile")


def _drive(client, call):
    if call == "search":
        return list(client.search("agile"))
    return getattr(client, call)("agile")


@pytest.mark.parametrize(
    ("cls", "answer", "records_key", "total_key"),
    [
        (
            CoreAPIClient,
            {"results": [{"title": "A", "id": 1}], "totalHits": 77},
            "results",
            "totalHits",
        ),
        (
            DOAJAPIClient,
            {"results": [{"bibjson": {"title": "A"}}], "total": 77},
            "results",
            "total",
        ),
        (SemanticScholarAPIClient, {"data": [{"title": "A"}], "total": 77}, "data", "total"),
    ],
)
def test_the_existing_providers_answer_with_a_total_and_a_page(
    cls, answer, records_key, total_key, monkeypatch
):
    client = cls()
    seen = []

    def fake_get(endpoint="", params=None, deadline=None):
        seen.append(params)
        return _Answer(answer)

    monkeypatch.setattr(client, "_get", fake_get)

    total, papers = client.search_page("agile", max_results=5)

    assert (total, [p.title for p in papers]) == (77, ["A"])
    assert len(seen) == 1


def test_a_provider_that_cannot_sort_adds_nothing_and_says_so(caplog):
    client = _Fake()

    with caplog.at_level("DEBUG"):
        assert client._search_extras("relevance", "descending") == {}
        assert client._search_extras("submittedDate", "ascending") == {}

    assert "does not sort by submittedDate" in caplog.text
