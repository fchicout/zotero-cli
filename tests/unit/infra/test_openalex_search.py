"""Issue #753: OpenAlex count and search_page, with a title-and-abstract scope; arXiv pacing."""

from typing import Any, Dict

import pytest

from zotero_cli.core.exceptions import RateLimited
from zotero_cli.core.query_spec import QuerySpec
from zotero_cli.core.utils.host_throttle import HOST_THROTTLE
from zotero_cli.infra import arxiv_lib
from zotero_cli.infra.openalex_api import OpenAlexAPIClient


class _Answer:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


@pytest.fixture
def seen(monkeypatch):
    calls = []
    client = OpenAlexAPIClient()

    def get(endpoint="", params=None, deadline=None):
        calls.append(dict(params or {}))
        return _Answer({"meta": {"count": 194526}, "results": [{"display_name": "A"}]})

    monkeypatch.setattr(client, "_get", get)
    return client, calls


def test_a_count_is_one_one_item_request_that_selects_only_the_id(seen):
    client, calls = seen

    assert client.count("agile OR scrum") == 194526
    assert calls == [{"search": "agile OR scrum", "per-page": 1, "page": 1, "select": "id"}]


def test_a_title_and_abstract_query_is_sent_as_the_filter(seen):
    client, calls = seen
    query = client.build_query(QuerySpec(("agile", "scrum")))

    client.count(query)

    assert calls[0]["filter"] == "title_and_abstract.search:agile OR scrum"
    assert "search" not in calls[0]


def test_search_page_returns_the_total_and_the_first_papers_from_one_request(seen):
    client, calls = seen

    total, papers = client.search_page("agile", max_results=5)

    assert total == 194526
    assert [p.title for p in papers] == ["A"]
    assert len(calls) == 1
    assert calls[0]["per-page"] == 5


def test_a_search_sorted_by_date_asks_for_it(seen):
    client, calls = seen

    list(client.search("agile", max_results=1, sort_by="publicationDate", sort_order="ascending"))
    list(client.search("agile", max_results=1))

    assert calls[0]["sort"] == "publication_date:asc"
    assert "sort" not in calls[1]


def test_a_search_pages_by_number_with_a_constant_size(monkeypatch):
    client = OpenAlexAPIClient()
    calls = []

    def get(endpoint="", params=None, deadline=None):
        calls.append((params["page"], params["per-page"]))
        records = [{"display_name": "x"}] * params["per-page"]
        return _Answer({"meta": {"count": 1000}, "results": records})

    monkeypatch.setattr(client, "_get", get)

    assert len(list(client.search("agile", max_results=250))) == 250
    assert calls == [(1, 200), (2, 200)]


def test_a_spent_daily_budget_is_a_quota_error_on_count(monkeypatch):
    import requests

    from zotero_cli.core.exceptions import QuotaExhausted

    client = OpenAlexAPIClient()
    response = requests.Response()
    response.status_code = 429
    response._content = b'{"reason": "daily_budget"}'
    failure = requests.exceptions.HTTPError("429", response=response)
    monkeypatch.setattr(client, "_get", lambda **kw: (_ for _ in ()).throw(failure))

    with pytest.raises(QuotaExhausted):
        client.count("agile")


class _FakeFeed:
    class header:  # noqa: N801 - mirrors the library's feed object
        total_results = 1

    results: list = []


class _FakeArxivClient:
    def _format_url(self, search, offset, page_size):
        return "https://export.arxiv.org/api/query?x"

    def _parse_feed(self, url, first_page=False):
        return _FakeFeed


def test_arxiv_calls_wait_for_their_turn_on_the_shared_throttle(monkeypatch):
    waits: list = []
    monkeypatch.setattr(HOST_THROTTLE, "_sleep", waits.append)
    monkeypatch.setattr(arxiv_lib.arxiv, "Client", lambda **kwargs: _FakeArxivClient())
    gateway = arxiv_lib.ArxivLibGateway()

    for _ in range(3):
        gateway.count("agile")

    # nothing really slept, so the second and third calls queue three and six seconds out
    assert waits == pytest.approx([3.0, 6.0], abs=0.1)


def test_arxiv_search_and_search_page_are_paced_too(monkeypatch):
    waits: list = []
    monkeypatch.setattr(HOST_THROTTLE, "_sleep", waits.append)
    monkeypatch.setattr(arxiv_lib.arxiv, "Client", lambda **kwargs: _FakeArxivClient())
    gateway = arxiv_lib.ArxivLibGateway()

    gateway.search_page("agile")
    gateway.search_page("agile")

    assert waits == pytest.approx([3.0], abs=0.1)


def test_an_arxiv_429_is_rate_limited():
    import arxiv

    error = arxiv.HTTPError("https://export.arxiv.org", 0, 429)

    assert isinstance(arxiv_lib._unavailable(error), RateLimited)


# --- Issue #800: year window and language limits ---------------------------------------------------

from zotero_cli.core.query_spec import FIELDS_ANYWHERE, LIMIT_LANGUAGES, LIMIT_YEARS  # noqa: E402

WINDOW: Dict[str, Any] = {"year_from": 2020, "year_to": 2024}


def test_openalex_applies_both_limits():
    spec = QuerySpec(("agile",), languages=("en",), **WINDOW)

    assert OpenAlexAPIClient().applied_limits(spec) == {LIMIT_YEARS, LIMIT_LANGUAGES}


def test_the_years_and_the_language_are_filters_beside_the_scope(seen):
    client, calls = seen
    query = client.build_query(QuerySpec(("agile",), languages=("en",), **WINDOW))

    client.count(query)

    assert calls[0]["filter"] == (
        "title_and_abstract.search:agile,publication_year:2020-2024,language:en"
    )
    assert "search" not in calls[0]


def test_several_languages_are_an_or_inside_the_filter(seen):
    client, calls = seen

    client.count(client.build_query(QuerySpec(("agile",), languages=("en", "pt"))))

    assert calls[0]["filter"].endswith(",language:en|pt")


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        ({"year_from": 2020}, "publication_year:>2019"),
        ({"year_to": 2024}, "publication_year:<2025"),
        ({"year_from": 2021, "year_to": 2021}, "publication_year:2021-2021"),
    ],
)
def test_an_open_end_uses_openalexs_comparison_form(seen, limits, expected):
    client, calls = seen

    client.count(client.build_query(QuerySpec(("agile",), **limits)))

    assert calls[0]["filter"].endswith(expected)


def test_limits_beside_an_anywhere_search_keep_it_a_plain_search_with_a_filter(seen):
    client, calls = seen
    query = client.build_query(QuerySpec(("agile",), fields=FIELDS_ANYWHERE, **WINDOW))

    client.count(query)

    assert calls[0]["search"] == "agile"
    assert calls[0]["filter"] == "publication_year:2020-2024"


def test_a_question_without_limits_is_built_as_before(seen):
    client, _ = seen

    assert client.build_query(QuerySpec(("agile",))) == "title_and_abstract.search:agile"


def test_the_limits_reach_search_and_search_page_too(seen):
    client, calls = seen
    query = client.build_query(QuerySpec(("agile",), **WINDOW))

    list(client.search(query, max_results=1))
    client.search_page(query, max_results=1)

    assert [c["filter"] for c in calls] == [
        "title_and_abstract.search:agile,publication_year:2020-2024"
    ] * 2


def test_the_language_note_says_works_without_one_are_left_out():
    assert "left out" in OpenAlexAPIClient.limit_notes[LIMIT_LANGUAGES]


def test_a_raw_string_still_works_unchanged(seen):
    client, calls = seen

    client.count("agile")

    assert calls[0] == {"search": "agile", "per-page": 1, "page": 1, "select": "id"}
