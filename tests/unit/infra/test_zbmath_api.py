"""zbMATH Open: lookup, search and count (Issue #749). The shared paging checks are in
test_search_provider_contract; the response shape here is what the live service sends."""

import pytest

from zotero_cli.core.query_spec import FIELDS_ANYWHERE, MATCH_ALL, QuerySpec
from zotero_cli.infra.zbmath_api import ZBMathAPIClient


class _Answer:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def _document(**overrides):
    document = {
        "id": 1929892,
        "title": {"title": "Empirical findings in agile methods", "subtitle": None},
        "year": "2002",
        "identifier": "1020.68771",
        "zbmath_url": "https://zbmath.org/1929892",
        "contributors": {
            "authors": [
                {"name": "Lindvall, Mikael", "codes": ["lindvall.mikael"]},
                {"name": "Basili, Vic"},
            ]
        },
        "links": [
            {"type": "pdf", "identifier": "x", "url": "https://example.org/x.pdf"},
            {"type": "doi", "identifier": "10.1007/3-540-45672-4_19", "url": "https://doi.org/x"},
        ],
        "source": {"source": "Wells, Don (ed.) et al., Extreme programming and Agile methods"},
        "editorial_contributions": [
            {"contribution_type": "summary", "text": "The authors report agile findings."}
        ],
    }
    document.update(overrides)
    return document


@pytest.fixture
def client():
    return ZBMathAPIClient()


def test_a_document_becomes_a_paper(client):
    paper = client._map_to_research_paper(_document())

    assert paper.title == "Empirical findings in agile methods"
    assert paper.authors == ["Lindvall, Mikael", "Basili, Vic"]
    assert (paper.year, paper.doi) == ("2002", "10.1007/3-540-45672-4_19")
    assert paper.publication.startswith("Wells, Don")
    assert paper.abstract == "The authors report agile findings."
    assert paper.url == "https://zbmath.org/1929892"


def test_a_review_zbmath_may_not_show_is_no_abstract(client):
    withheld = {
        "contribution_type": "summary",
        "text": "zbMATH Open Web Interface contents unavailable due to conflicting licenses.",
    }

    paper = client._map_to_research_paper(_document(editorial_contributions=[withheld]))

    assert paper.abstract == ""


def test_a_sparse_document_does_not_fail(client):
    paper = client._map_to_research_paper({"id": 7})

    assert (paper.title, paper.authors, paper.doi, paper.year) == ("", [], None, None)
    assert paper.url == "https://zbmath.org/7"


def test_the_search_is_asked_with_a_page_number_from_zero(client, monkeypatch):
    seen = []

    def get(endpoint="", params=None, deadline=None):
        seen.append((endpoint, params))
        return _Answer({"status": {"nr_total_results": 396}, "result": [_document()]})

    monkeypatch.setattr(client, "_get", get)

    assert client.count("(ti:agile | ab:agile)") == 396
    assert seen == [
        (
            "document/_search",
            {"search_string": "(ti:agile | ab:agile)", "page": 0, "results_per_page": 1},
        )
    ]


@pytest.mark.parametrize(
    ("identifier", "query"),
    [("10.1007/3-540-45672-4_19", "doi:10.1007/3-540-45672-4_19"), ("1020.68771", "an:1020.68771")],
)
def test_a_lookup_is_a_one_record_search(client, monkeypatch, identifier, query):
    seen = []

    def get(endpoint="", params=None, deadline=None):
        seen.append(params)
        return _Answer({"status": {"nr_total_results": 1}, "result": [_document()]})

    monkeypatch.setattr(client, "_get", get)

    paper = client.get_paper_metadata(identifier)

    assert paper is not None
    assert paper.title == "Empirical findings in agile methods"
    assert seen[0]["search_string"] == query
    assert seen[0]["results_per_page"] == 1


def test_a_lookup_that_finds_nothing_or_is_no_identifier_is_none(client, monkeypatch):
    monkeypatch.setattr(
        client, "_get", lambda **kw: _Answer({"status": {"nr_total_results": 0}, "result": []})
    )

    assert client.get_paper_metadata("10.1/none") is None
    assert client.get_paper_metadata("not an identifier") is None


def test_the_dialect_uses_pipes_and_ampersands(client):
    assert client.build_query(QuerySpec(("agile", "scrum"))) == (
        "(ti:agile | ab:agile) | (ti:scrum | ab:scrum)"
    )
    assert client.build_query(QuerySpec(("a", "b"), match=MATCH_ALL)) == (
        "(ti:a | ab:a) & (ti:b | ab:b)"
    )
    assert client.build_query(QuerySpec(("a", "b"), fields=FIELDS_ANYWHERE)) == "a | b"


# --- Issue #804: year window and language limits ----------------------------------------------------

LIMITED = QuerySpec(("agile",), year_from=2020, year_to=2024, languages=("en",))


def test_zbmath_applies_both_limits(client):
    assert client.applied_limits(LIMITED) == {"years", "languages"}


def test_the_limits_are_fielded_terms_anded_with_an_ampersand(client):
    assert client.build_query(LIMITED) == ("(ti:agile | ab:agile) & py:2020-2024 & la:English")


def test_an_open_end_leaves_that_side_of_the_dash_empty(client):
    assert client.build_query(QuerySpec(("agile",), year_from=2020)).endswith("& py:2020-")
    assert client.build_query(QuerySpec(("agile",), year_to=2024)).endswith("& py:-2024")


def test_several_languages_are_an_or_group_of_english_names(client):
    query = client.build_query(QuerySpec(("agile",), languages=("en", "de")))

    assert query.endswith("& (la:English | la:German)")


def test_a_language_it_has_no_name_for_is_left_out_and_strict_refuses(client):
    from zotero_cli.core.query_spec import Unsupported

    strict = QuerySpec(("agile",), languages=("xx",), strict_limits=True)

    assert client.build_query(QuerySpec(("agile",), languages=("xx",))) == "ti:agile | ab:agile"
    with pytest.raises(Unsupported, match="languages"):
        client.build_query(strict)


def test_the_limited_question_is_the_search_string(client, monkeypatch):
    seen: dict = {}

    def get(endpoint="", params=None, deadline=None):
        seen.update(params=params)
        return _Answer({"status": {"nr_total_results": 0}, "result": []})

    monkeypatch.setattr(client, "_get", get)

    client.count(client.build_query(LIMITED))

    assert seen["params"]["search_string"].endswith("& la:English")
