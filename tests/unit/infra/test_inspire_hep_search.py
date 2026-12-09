"""Issue #745: INSPIRE-HEP search and count (the shared checks are in the contract test)."""

from zotero_cli.core.query_spec import FIELDS_ANYWHERE, MATCH_ALL, QuerySpec
from zotero_cli.infra.inspire_hep_api import InspireHEPAPIClient


class _Answer:
    def json(self):
        return {"hits": {"total": 0, "hits": []}}


def test_the_dialect_uses_its_own_lower_case_operators():
    client = InspireHEPAPIClient()

    assert client.build_query(QuerySpec(("agile", "scrum"))) == (
        "(t agile or ab agile) or (t scrum or ab scrum)"
    )
    assert client.build_query(QuerySpec(("machine learning",))) == (
        't "machine learning" or ab "machine learning"'
    )
    assert client.build_query(QuerySpec(("a", "b"), match=MATCH_ALL)) == (
        "(t a or ab a) and (t b or ab b)"
    )
    assert client.build_query(QuerySpec(("a", "b"), fields=FIELDS_ANYWHERE)) == "a or b"


def test_a_count_asks_for_one_hit_with_only_its_title(monkeypatch):
    client = InspireHEPAPIClient()
    seen: dict = {}

    def get(endpoint="", params=None, deadline=None):
        seen.update(endpoint=endpoint, params=params)
        return _Answer()

    monkeypatch.setattr(client, "_get", get)

    client.count("(t agile or ab agile)")

    assert seen["endpoint"] == ""
    assert seen["params"] == {
        "q": "(t agile or ab agile)",
        "size": 1,
        "page": 1,
        "fields": "titles",
    }


def test_a_page_asks_for_the_fields_a_paper_is_built_from(monkeypatch):
    client = InspireHEPAPIClient()
    seen: dict = {}

    def get(endpoint="", params=None, deadline=None):
        seen.update(params=params)
        return _Answer()

    monkeypatch.setattr(client, "_get", get)

    client.search_page("agile", max_results=5)

    fields = seen["params"]["fields"].split(",")
    assert {"titles", "abstracts", "authors.full_name", "dois", "control_number"} <= set(fields)


def test_a_hit_becomes_a_paper_from_its_metadata(monkeypatch):
    client = InspireHEPAPIClient()
    hit = {
        "id": "1242737",
        "metadata": {
            "titles": [{"title": "The AGILE mission"}],
            "abstracts": [{"value": "Gamma rays."}],
            "authors": [{"full_name": "Pittori, C."}],
            "publication_info": [{"journal_title": "Nucl.Phys.B", "year": 2013}],
            "control_number": 1242737,
        },
    }
    monkeypatch.setattr(
        client,
        "_get",
        lambda **kwargs: type(
            "A", (), {"json": lambda self: {"hits": {"total": 1, "hits": [hit]}}}
        )(),
    )

    total, [paper] = client.search_page("agile")

    assert total == 1
    assert (paper.title, paper.authors, paper.year) == (
        "The AGILE mission",
        ["Pittori, C."],
        "2013",
    )
    assert paper.url == "https://inspirehep.net/literature/1242737"
