"""Issue #742: PubMed search and count through ESearch and EFetch."""

import pytest
import requests

from zotero_cli.core.exceptions import RateLimited, Unavailable
from zotero_cli.core.interfaces import (
    CountableMetadataProvider,
    CountedSearchProvider,
    SearchableMetadataProvider,
)
from zotero_cli.core.query_spec import FIELDS_ANYWHERE, MATCH_ALL, QuerySpec
from zotero_cli.infra.pubmed_api import PubMedAPIClient


def _article(pmid, title):
    return f"""<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>
<Journal><Title>Journal of Tests</Title><JournalIssue><PubDate><Year>2023</Year></PubDate></JournalIssue></Journal>
<ArticleTitle>{title}</ArticleTitle><Abstract><AbstractText>About {title}.</AbstractText></Abstract>
<AuthorList><Author><LastName>Doe</LastName><ForeName>Jane</ForeName></Author></AuthorList>
</Article></MedlineCitation></PubmedArticle>"""


class _Answer:
    def __init__(self, payload=None, text=""):
        self._payload, self.text = payload, text

    def json(self):
        return self._payload


class _FakePubMed(PubMedAPIClient):
    """NCBI with 250 matching records whose PMIDs are 1000..1249."""

    TOTAL = 250

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.min_request_interval = 0
        self.calls = []
        self.failure = None
        self.esearch_answer = None

    def _get(self, endpoint="", params=None, deadline=None):
        self.calls.append((endpoint, dict(params or {})))
        if self.failure:
            raise self.failure
        if endpoint == "esearch.fcgi":
            if self.esearch_answer is not None:
                return _Answer(self.esearch_answer)
            start, size = params["retstart"], params["retmax"]
            ids = [str(1000 + i) for i in range(start, min(start + size, self.TOTAL))]
            return _Answer({"esearchresult": {"count": str(self.TOTAL), "idlist": ids}})
        ids = params["id"].split(",")
        body = "".join(_article(pmid, f"paper {pmid}") for pmid in reversed(ids))
        return _Answer(text=f"<PubmedArticleSet>{body}</PubmedArticleSet>")


def test_it_is_searchable_countable_and_counted():
    client = PubMedAPIClient()

    assert isinstance(client, SearchableMetadataProvider)
    assert isinstance(client, CountableMetadataProvider)
    assert isinstance(client, CountedSearchProvider)


def test_count_asks_for_no_records():
    client = _FakePubMed()

    assert client.count("agile[tiab] OR scrum[tiab]") == 250
    [(endpoint, params)] = client.calls
    assert (endpoint, params["retmax"], params["db"], params["term"]) == (
        "esearch.fcgi",
        0,
        "pubmed",
        "agile[tiab] OR scrum[tiab]",
    )
    assert params["tool"] == "zotero-cli"


def test_search_page_is_a_search_and_one_fetch_in_the_order_of_the_ids():
    client = _FakePubMed()

    total, papers = client.search_page("agile", max_results=3)

    assert total == 250
    assert [p.title for p in papers] == ["paper 1000", "paper 1001", "paper 1002"]
    assert [c[0] for c in client.calls] == ["esearch.fcgi", "efetch.fcgi"]
    assert client.calls[1][1]["id"] == "1000,1001,1002"
    assert papers[0].authors == ["Jane Doe"]
    assert papers[0].url == "https://pubmed.ncbi.nlm.nih.gov/1000/"


def test_search_page_with_no_matches_does_not_fetch():
    client = _FakePubMed()
    client.esearch_answer = {"esearchresult": {"count": "0", "idlist": []}}

    assert client.search_page("nothing") == (0, [])
    assert [c[0] for c in client.calls] == ["esearch.fcgi"]


def test_search_pages_with_a_search_and_a_fetch_per_page():
    client = _FakePubMed()

    papers = list(client.search("agile", max_results=150))

    assert len(papers) == 150
    assert [c[0] for c in client.calls] == ["esearch.fcgi", "efetch.fcgi"] * 2
    assert [c[1]["retstart"] for c in client.calls if c[0] == "esearch.fcgi"] == [0, 100]
    assert [c[1]["retmax"] for c in client.calls if c[0] == "esearch.fcgi"] == [100, 50]


def test_search_stops_when_the_matches_run_out():
    client = _FakePubMed()

    assert len(list(client.search("agile", max_results=1000))) == 250


def test_the_key_and_the_contact_go_with_every_request():
    client = _FakePubMed(api_key="k", contact_email="me@example.org")

    client.search_page("agile", max_results=1)

    for _, params in client.calls:
        assert (params["api_key"], params["email"]) == ("k", "me@example.org")


@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_failed_request_raises_for_every_call(call):
    client = _FakePubMed()
    client.failure = requests.exceptions.ConnectionError("down")

    with pytest.raises(Unavailable, match="PubMed"):
        _drive(client, call)


@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_429_is_rate_limited(call):
    client = _FakePubMed()
    response = requests.Response()
    response.status_code = 429
    client.failure = requests.exceptions.HTTPError("429", response=response)

    with pytest.raises(RateLimited):
        _drive(client, call)


def test_a_query_that_pubmed_rejects_raises_with_its_reason():
    client = _FakePubMed()
    client.esearch_answer = {"esearchresult": {"ERROR": "Invalid query"}}

    with pytest.raises(Unavailable, match="Invalid query"):
        client.count("agile[")


def test_an_answer_without_a_count_is_unreadable_not_zero():
    client = _FakePubMed()
    client.esearch_answer = {"error": "API rate limit exceeded"}

    with pytest.raises(Unavailable, match="could not be read"):
        client.count("agile")


def test_a_fetch_that_is_not_xml_raises():
    client = _FakePubMed()
    client._get = lambda endpoint="", params=None, deadline=None: (  # type: ignore[method-assign]
        _Answer({"esearchresult": {"count": "1", "idlist": ["1"]}})
        if endpoint == "esearch.fcgi"
        else _Answer(text="<html>")
    )

    with pytest.raises(Unavailable, match="could not be read"):
        client.search_page("agile")


def test_the_dialect():
    client = PubMedAPIClient()

    assert client.build_query(QuerySpec(("agile", "scrum"))) == "agile[tiab] OR scrum[tiab]"
    assert client.build_query(QuerySpec(("machine learning",))) == '"machine learning"[tiab]'
    assert client.build_query(QuerySpec(("a", "b"), match=MATCH_ALL)) == "a[tiab] AND b[tiab]"
    assert (
        client.build_query(QuerySpec(("agile", "scrum"), fields=FIELDS_ANYWHERE))
        == "agile OR scrum"
    )


def _drive(client, call):
    if call == "search":
        return list(client.search("agile"))
    return getattr(client, call)("agile")


# --- Issue #801: year window and language limits ----------------------------------------------------

LIMITED = QuerySpec(("agile",), year_from=2020, year_to=2024, languages=("en",))


def test_pubmed_applies_both_limits():
    assert PubMedAPIClient().applied_limits(LIMITED) == {"years", "languages"}


def test_the_limits_are_field_tags_anded_to_the_question():
    assert PubMedAPIClient().build_query(LIMITED) == "agile[tiab] AND 2020:2024[dp] AND english[la]"


def test_an_open_end_is_a_year_far_outside_any_record():
    client = PubMedAPIClient()

    assert client.build_query(QuerySpec(("agile",), year_from=2020)).endswith("2020:3000[dp]")
    assert client.build_query(QuerySpec(("agile",), year_to=2024)).endswith("1000:2024[dp]")


def test_several_languages_are_an_or_group_of_pubmeds_names():
    query = PubMedAPIClient().build_query(QuerySpec(("agile",), languages=("pt", "es")))

    assert query.endswith("AND (portuguese[la] OR spanish[la])")


def test_an_or_of_terms_is_grouped_before_the_limits_are_added():
    query = PubMedAPIClient().build_query(QuerySpec(("agile", "scrum"), year_from=2020))

    assert query == "(agile[tiab] OR scrum[tiab]) AND 2020:3000[dp]"


def test_the_limited_question_is_what_esearch_receives():
    client = _FakePubMed()

    client.count(client.build_query(LIMITED))

    assert client.calls[0][1]["term"] == "agile[tiab] AND 2020:2024[dp] AND english[la]"


def test_a_language_it_has_no_name_for_is_left_out_and_strict_refuses():
    from zotero_cli.core.query_spec import Unsupported

    lenient = QuerySpec(("agile",), languages=("xx",))
    strict = QuerySpec(("agile",), languages=("xx",), strict_limits=True)
    client = PubMedAPIClient()

    assert client.build_query(lenient) == "agile[tiab]"
    with pytest.raises(Unsupported, match="languages"):
        client.build_query(strict)
