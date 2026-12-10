"""Issue #808: the year range for Semantic Scholar (a request parameter; no language filter)."""

import pytest

from zotero_cli.core.query_spec import FIELDS_ANYWHERE, QuerySpec, Unsupported, split_limits
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient


@pytest.fixture
def client():
    return SemanticScholarAPIClient()


def test_it_applies_the_years_but_not_the_languages(client):
    spec = QuerySpec(
        ("agile",), fields=FIELDS_ANYWHERE, year_from=2020, year_to=2024, languages=("en",)
    )

    assert client.applied_limits(spec) == {"years"}


def test_the_range_travels_with_the_question_and_becomes_the_year_parameter(client):
    query = client.build_query(
        QuerySpec(("agile",), fields=FIELDS_ANYWHERE, year_from=2020, year_to=2024)
    )

    assert split_limits(query) == ("agile", {"year": "2020-2024"})
    endpoint, params = client._page_request(query, 0, 10)
    assert endpoint == "search"
    assert (params["query"], params["year"]) == ("agile", "2020-2024")


@pytest.mark.parametrize(
    ("spec", "year"),
    [
        (QuerySpec(("agile",), fields=FIELDS_ANYWHERE, year_from=2020), "2020-"),
        (QuerySpec(("agile",), fields=FIELDS_ANYWHERE, year_to=2024), "-2024"),
        (QuerySpec(("agile",), fields=FIELDS_ANYWHERE, year_from=2022, year_to=2022), "2022"),
    ],
)
def test_an_open_end_and_a_single_year(client, spec, year):
    _, params = client._page_request(client.build_query(spec), 0, 10)

    assert params["year"] == year


def test_without_a_window_there_is_no_year_parameter(client):
    query = client.build_query(QuerySpec(("agile",), fields=FIELDS_ANYWHERE))
    _, params = client._page_request(query, 0, 10)

    assert query == "agile"
    assert "year" not in params


def test_strict_refuses_a_language_limit(client):
    with pytest.raises(Unsupported, match="languages"):
        client.build_query(
            QuerySpec(("agile",), fields=FIELDS_ANYWHERE, languages=("en",), strict_limits=True)
        )
