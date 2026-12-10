"""Issue #744: ERIC search and count (the shared checks are in test_search_provider_contract)."""

import pytest

from zotero_cli.core.query_spec import FIELDS_ANYWHERE, MATCH_ALL, QuerySpec
from zotero_cli.infra.eric_api import ERICAPIClient


def test_the_dialect():
    client = ERICAPIClient()

    assert client.build_query(QuerySpec(("agile", "scrum"))) == (
        "(title:agile OR description:agile) OR (title:scrum OR description:scrum)"
    )
    assert client.build_query(QuerySpec(("machine learning",))) == (
        'title:"machine learning" OR description:"machine learning"'
    )
    assert client.build_query(QuerySpec(("a", "b"), match=MATCH_ALL, fields=FIELDS_ANYWHERE)) == (
        "a AND b"
    )


def test_a_record_is_unescaped_and_reads_the_year_it_is_given():
    client = ERICAPIClient()

    paper = client._map_to_research_paper(
        {
            "id": "ED607319",
            "title": "Agile Mind&apos;s &quot;Agile Assessment&quot;",
            "description": "A &amp; B",
            "publicationdateyear": 2020,
            "source": "Empirical Education",
            "author": ["Doe, Jane"],
        }
    )

    assert paper.title == 'Agile Mind\'s "Agile Assessment"'
    assert paper.abstract == "A & B"
    assert (paper.year, paper.publication, paper.authors) == (
        "2020",
        "Empirical Education",
        ["Doe, Jane"],
    )
    assert paper.url == "https://eric.ed.gov/?id=ED607319"


def test_the_older_year_field_still_works():
    client = ERICAPIClient()

    assert client._map_to_research_paper({"id": "EJ1", "pubyear": 1999}).year == "1999"


def test_the_service_is_asked_with_search_format_rows_and_start(monkeypatch):
    client = ERICAPIClient()
    seen: dict = {}

    class Answer:
        def json(self):
            return {"response": {"numFound": 0, "docs": []}}

    def get(endpoint="", params=None, deadline=None):
        seen.update(endpoint=endpoint, params=params)
        return Answer()

    monkeypatch.setattr(client, "_get", get)

    client.count("(title:agile OR description:agile)")

    assert seen["endpoint"] == ""
    assert seen["params"] == {
        "search": "(title:agile OR description:agile)",
        "format": "json",
        "rows": 1,
        "start": 0,
    }


# --- Issue #802: year window and language limits ----------------------------------------------------

LIMITED = QuerySpec(("agile",), year_from=2020, year_to=2024, languages=("en",))


def test_eric_applies_both_limits():
    assert ERICAPIClient().applied_limits(LIMITED) == {"years", "languages"}


def test_the_limits_are_fielded_terms_anded_to_the_question():
    assert ERICAPIClient().build_query(LIMITED) == (
        "(title:agile OR description:agile) AND publicationdateyear:[2020 TO 2024]"
        " AND language:English"
    )


def test_an_open_end_is_a_star():
    client = ERICAPIClient()

    assert client.build_query(QuerySpec(("agile",), year_from=2020)).endswith("[2020 TO *]")
    assert client.build_query(QuerySpec(("agile",), year_to=2024)).endswith("[* TO 2024]")


def test_several_languages_are_an_or_group_of_english_names():
    query = ERICAPIClient().build_query(QuerySpec(("agile",), languages=("es", "pt")))

    assert query.endswith("AND (language:Spanish OR language:Portuguese)")


def test_a_language_it_has_no_name_for_is_left_out_and_strict_refuses():
    from zotero_cli.core.query_spec import Unsupported

    client = ERICAPIClient()
    strict = QuerySpec(("agile",), languages=("xx",), strict_limits=True)

    assert client.build_query(QuerySpec(("agile",), languages=("xx",))) == (
        "title:agile OR description:agile"
    )
    with pytest.raises(Unsupported, match="languages"):
        client.build_query(strict)


def test_the_limited_question_is_the_search_parameter(monkeypatch):
    client = ERICAPIClient()
    seen: dict = {}

    class Answer:
        def json(self):
            return {"response": {"numFound": 0, "docs": []}}

    def get(endpoint="", params=None, deadline=None):
        seen.update(params=params)
        return Answer()

    monkeypatch.setattr(client, "_get", get)

    client.count(client.build_query(LIMITED))

    assert seen["params"]["search"].endswith("AND language:English")
