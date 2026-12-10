"""Issue #743: Europe PMC search and count."""

import pytest
import requests

from zotero_cli.core.exceptions import RateLimited, Unavailable
from zotero_cli.core.interfaces import (
    CountableMetadataProvider,
    CountedSearchProvider,
    SearchableMetadataProvider,
)
from zotero_cli.core.query_spec import FIELDS_ANYWHERE, MATCH_ALL, QuerySpec
from zotero_cli.infra.europepmc_api import EuropePMCAPIClient


def _record(ident, title="A <i>fine</i> paper &amp; more", **extra):
    base = {
        "id": ident,
        "source": "MED",
        "pmid": ident,
        "doi": f"10.1000/{ident}",
        "title": title,
        "abstractText": "<h4>Background</h4> Text &lt;here&gt;.",
        "authorString": "Doe J, Roe R.",
        "journalTitle": "Journal of Tests",
        "pubYear": "2024",
    }
    base.update(extra)
    return base


class _Answer:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


class _Fake(EuropePMCAPIClient):
    """Europe PMC with 250 matches, paged by cursor: cursor "*" is page 0, "c<n>" page n."""

    TOTAL = 250

    def __init__(self):
        super().__init__()
        self.min_request_interval = 0
        self.calls = []
        self.failure = None
        self.payload = None

    def _get(self, endpoint="", params=None, deadline=None):
        self.calls.append((endpoint, dict(params or {})))
        if self.failure:
            raise self.failure
        if self.payload is not None:
            return _Answer(self.payload)
        size = params["pageSize"]
        cursor = params.get("cursorMark", "*")
        page = 0 if cursor == "*" else int(cursor[1:])
        start = page * size
        ids = [str(100 + i) for i in range(start, min(start + size, self.TOTAL))]
        more = start + size < self.TOTAL
        return _Answer(
            {
                "hitCount": self.TOTAL,
                "nextCursorMark": f"c{page + 1}" if more else cursor,
                "resultList": {"result": [_record(i) for i in ids]},
            }
        )


def test_it_has_all_the_capabilities():
    client = EuropePMCAPIClient()

    assert isinstance(client, SearchableMetadataProvider)
    assert isinstance(client, CountableMetadataProvider)
    assert isinstance(client, CountedSearchProvider)


def test_count_is_one_lite_one_item_request():
    client = _Fake()

    assert client.count("(TITLE:agile OR ABSTRACT:agile)") == 250
    [(endpoint, params)] = client.calls
    assert endpoint == "search"
    assert (params["pageSize"], params["resultType"], params["format"]) == (1, "lite", "json")


def test_search_page_is_one_core_request_with_the_total_and_the_papers():
    client = _Fake()

    total, papers = client.search_page("agile", max_results=3)

    assert total == 250
    assert len(papers) == 3
    assert len(client.calls) == 1
    assert client.calls[0][1]["resultType"] == "core"


def test_a_record_becomes_a_paper_without_markup():
    client = _Fake()
    client.payload = {
        "hitCount": 1,
        "resultList": {
            "result": [
                _record(
                    "9",
                    authorList={"author": [{"fullName": "Doe J"}, {"fullName": "Roe R"}]},
                    journalInfo={"journal": {"title": "Nature Tests"}},
                    fullTextUrlList={
                        "fullTextUrl": [
                            {"documentStyle": "html", "availabilityCode": "OA", "url": "http://h"},
                            {"documentStyle": "pdf", "availabilityCode": "S", "url": "http://s"},
                            {"documentStyle": "pdf", "availabilityCode": "OA", "url": "http://pdf"},
                        ]
                    },
                )
            ]
        },
    }

    _, [paper] = client.search_page("x")

    assert paper.title == "A fine paper & more"
    assert paper.abstract == "Background Text <here>."
    assert paper.authors == ["Doe J", "Roe R"]
    assert paper.publication == "Nature Tests"
    assert (paper.year, paper.doi) == ("2024", "10.1000/9")
    assert paper.url == "https://europepmc.org/article/MED/9"
    assert paper.pdf_url == "http://pdf"


def test_a_lite_record_falls_back_to_the_author_string_and_journal_title():
    client = _Fake()
    client.payload = {"hitCount": 1, "resultList": {"result": [_record("7")]}}

    _, [paper] = client.search_page("x")

    assert paper.authors == ["Doe J", "Roe R"]
    assert paper.publication == "Journal of Tests"
    assert paper.pdf_url is None


def test_a_preprint_links_to_its_europe_pmc_page():
    client = _Fake()
    client.payload = {
        "hitCount": 1,
        "resultList": {"result": [_record("PPR1", source="PPR", pmid=None)]},
    }

    _, [paper] = client.search_page("x")

    assert paper.url == "https://europepmc.org/article/PPR/PPR1"


def test_search_follows_the_cursor_until_the_matches_run_out():
    client = _Fake()

    papers = list(client.search("agile", max_results=1000))

    assert len(papers) == 250
    assert [c[1].get("cursorMark") for c in client.calls] == ["*", "c1", "c2"]
    assert all("page" not in c[1] for c in client.calls)


def test_search_stops_at_max_results():
    client = _Fake()

    assert len(list(client.search("agile", max_results=150))) == 150
    assert len(client.calls) == 2


@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_failed_request_raises(call):
    client = _Fake()
    client.failure = requests.exceptions.ConnectionError("down")

    with pytest.raises(Unavailable, match="Europe PMC"):
        _drive(client, call)


@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_429_is_rate_limited(call):
    client = _Fake()
    response = requests.Response()
    response.status_code = 429
    client.failure = requests.exceptions.HTTPError("429", response=response)

    with pytest.raises(RateLimited):
        _drive(client, call)


def test_an_answer_that_is_not_a_search_result_is_unreadable_not_zero():
    client = _Fake()
    client.payload = ["unexpected"]

    with pytest.raises(Unavailable, match="could not be read"):
        client.count("agile")


def test_a_lookup_by_doi_or_pmid_is_a_one_item_search():
    client = _Fake()

    paper = client.get_paper_metadata("10.1000/100")

    assert paper is not None
    assert paper.doi == "10.1000/100"
    assert client.calls[0][1]["query"] == 'DOI:"10.1000/100"'
    assert client.calls[0][1]["pageSize"] == 1
    client.get_paper_metadata("12345")
    assert client.calls[1][1]["query"] == "EXT_ID:12345 AND SRC:MED"


def test_a_lookup_of_anything_else_asks_nothing_and_a_failure_is_no_result():
    client = _Fake()

    assert client.get_paper_metadata("not an id") is None
    assert client.calls == []
    client.failure = requests.exceptions.ConnectionError("down")
    assert client.get_paper_metadata("10.1000/1") is None


def test_the_dialect():
    client = EuropePMCAPIClient()

    assert client.build_query(QuerySpec(("agile", "scrum"))) == (
        "(TITLE:agile OR ABSTRACT:agile) OR (TITLE:scrum OR ABSTRACT:scrum)"
    )
    assert client.build_query(QuerySpec(("machine learning",))) == (
        'TITLE:"machine learning" OR ABSTRACT:"machine learning"'
    )
    assert client.build_query(QuerySpec(("a", "b"), match=MATCH_ALL, fields=FIELDS_ANYWHERE)) == (
        "a AND b"
    )


def _drive(client, call):
    if call == "search":
        return list(client.search("agile"))
    return getattr(client, call)("agile")


# --- Issue #809: year window and language limits ----------------------------------------------------

LIMITED = QuerySpec(("agile",), year_from=2020, year_to=2024, languages=("en",))


def test_europe_pmc_applies_both_limits():
    assert EuropePMCAPIClient().applied_limits(LIMITED) == {"years", "languages"}


def test_the_limits_are_fielded_terms_anded_to_the_question():
    query = EuropePMCAPIClient().build_query(LIMITED)

    assert query == "(TITLE:agile OR ABSTRACT:agile) AND PUB_YEAR:[2020 TO 2024] AND LANG:eng"


def test_an_open_end_is_a_star():
    client = EuropePMCAPIClient()

    assert client.build_query(QuerySpec(("agile",), year_from=2020)).endswith(
        "PUB_YEAR:[2020 TO *]"
    )
    assert client.build_query(QuerySpec(("agile",), year_to=2024)).endswith("PUB_YEAR:[* TO 2024]")


def test_several_languages_are_an_or_group_in_iso_639_2_b():
    query = EuropePMCAPIClient().build_query(QuerySpec(("agile",), languages=("pt", "fr")))

    assert query.endswith("AND (LANG:por OR LANG:fre)")


def test_a_single_term_anywhere_search_is_not_grouped():
    spec = QuerySpec(("agile",), fields=FIELDS_ANYWHERE, year_from=2020)

    assert EuropePMCAPIClient().build_query(spec) == "agile AND PUB_YEAR:[2020 TO *]"


def test_the_limited_question_is_what_count_sends():
    client = _Fake()

    client.count(client.build_query(LIMITED))

    assert client.calls[0][1]["query"].endswith("PUB_YEAR:[2020 TO 2024] AND LANG:eng")


def test_a_language_it_has_no_code_for_is_left_out_and_strict_refuses():
    from zotero_cli.core.query_spec import Unsupported

    lenient = QuerySpec(("agile",), languages=("xx",))
    strict = QuerySpec(("agile",), languages=("xx",), strict_limits=True)
    client = EuropePMCAPIClient()

    assert client.applied_limits(lenient) == frozenset()
    assert client.build_query(lenient) == "TITLE:agile OR ABSTRACT:agile"
    with pytest.raises(Unsupported, match="languages"):
        client.build_query(strict)
