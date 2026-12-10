"""Issues #746-#748: the VuFind repositories (the shared paging checks are in the contract test)."""

import pytest

from zotero_cli.core.query_spec import FIELDS_ANYWHERE, QuerySpec, Unsupported
from zotero_cli.infra.bdtd_api import BDTDAPIClient
from zotero_cli.infra.vufind_api import FIELD_PARAM, RECORD_FIELDS
from zotero_cli.infra.vufind_repositories import LaReferenciaAPIClient, OasisBRAPIClient

REPOSITORIES = [
    (BDTDAPIClient, "https://bdtd.ibict.br/vufind/api/v1"),
    (OasisBRAPIClient, "https://oasisbr.ibict.br/vufind/api/v1"),
    (LaReferenciaAPIClient, "https://buscador.lareferencia.info/api/v1"),
]


class _Answer:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def _record(**extra):
    record = {
        "id": "RCAP_1",
        "title": " agileTask ",
        "authors": {"primary": {"Rodrigues, J.": []}, "secondary": {}},
        "urls": [{"url": "https://hdl.handle.net/10216/80433"}],
        "summary": ["A module."],
        "publicationDates": ["2015"],
        "institutions": ["RCAAP"],
        "formats": ["masterThesis"],
        "languages": ["por"],
        "subjects": [["agile"]],
    }
    record.update(extra)
    return record


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_each_repository_is_asked_at_its_own_address(cls, base_url):
    assert cls().base_url == base_url


def test_la_referencia_is_asked_at_the_host_the_old_address_redirects_to():
    assert "www.lareferencia.info" not in LaReferenciaAPIClient().base_url


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_a_count_asks_for_one_record_with_only_its_id(cls, base_url, monkeypatch):
    client = cls()
    seen = []

    def get(endpoint="", params=None, deadline=None):
        seen.append((endpoint, params))
        return _Answer({"resultCount": 4580, "records": [{"id": "R1"}]})

    monkeypatch.setattr(client, "_get", get)

    assert client.count("agile OR scrum") == 4580
    assert seen == [
        (
            "search",
            {
                "lookfor": "agile OR scrum",
                "type": "AllFields",
                FIELD_PARAM: ["id"],
                "limit": 1,
                "page": 1,
            },
        )
    ]


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_a_page_asks_for_the_record_fields(cls, base_url, monkeypatch):
    client = cls()
    seen = []

    def get(endpoint="", params=None, deadline=None):
        seen.append(params)
        return _Answer({"resultCount": 1, "records": [_record()]})

    monkeypatch.setattr(client, "_get", get)

    total, [paper] = client.search_page("agile", max_results=5)

    assert total == 1
    assert seen[0][FIELD_PARAM] == RECORD_FIELDS
    assert paper.title == "agileTask"
    assert paper.authors == ["Rodrigues, J."]
    assert (paper.year, paper.publication) == ("2015", "RCAAP")
    assert paper.url == "https://hdl.handle.net/10216/80433"
    assert "Degree Level: masterThesis" in (paper.extra or "")


def test_a_bdtd_search_resolves_no_pdf(monkeypatch):
    client = BDTDAPIClient()
    monkeypatch.setattr(
        client, "_get", lambda **kw: _Answer({"resultCount": 1, "records": [_record()]})
    )

    def resolve(url):
        raise AssertionError("a search must not scrape landing pages")

    monkeypatch.setattr(client, "_resolve_pdf_url_sync", resolve)

    _, [paper] = client.search_page("agile")

    assert paper.pdf_url is None


def test_a_bdtd_lookup_still_resolves_the_pdf(monkeypatch):
    client = BDTDAPIClient()
    monkeypatch.setattr(client, "_resolve_pdf_url_sync", lambda url: "https://x.example/a.pdf")

    paper = client._map_to_research_paper(_record())

    assert paper.pdf_url == "https://x.example/a.pdf"


def test_a_doi_in_a_listed_url_is_found():
    client = OasisBRAPIClient()

    paper = client._map_to_research_paper(
        _record(urls=[{"url": "https://repo.example/1"}, {"url": "https://doi.org/10.1000/abc"}])
    )

    assert paper.doi == "10.1000/abc"


# --- Issue #807: year window and language limits, sent as `filter[]` parameters -----------------------

LIMITED = QuerySpec(
    ("agile",), fields=FIELDS_ANYWHERE, year_from=2020, year_to=2024, languages=("pt",)
)


def _params(client, spec, monkeypatch):
    seen = []

    def get(endpoint="", params=None, deadline=None):
        seen.append(params)
        return _Answer({"resultCount": 0, "records": []})

    monkeypatch.setattr(client, "_get", get)
    client.count(client.build_query(spec))
    return seen[0]


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_a_vufind_repository_applies_both_limits(cls, base_url):
    assert cls().applied_limits(LIMITED) == {"years", "languages"}


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_the_limits_are_filter_parameters_and_the_question_stays_clean(cls, base_url, monkeypatch):
    params = _params(cls(), LIMITED, monkeypatch)

    assert params["lookfor"] == "agile"
    assert params["filter[]"] == ["publishDate:[2020 TO 2024]", "language:por"]


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_an_open_end_is_a_star(cls, base_url, monkeypatch):
    spec = QuerySpec(("agile",), fields=FIELDS_ANYWHERE, year_from=2020)

    assert _params(cls(), spec, monkeypatch)["filter[]"] == ["publishDate:[2020 TO *]"]


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_several_languages_are_one_or_group(cls, base_url, monkeypatch):
    spec = QuerySpec(("agile",), fields=FIELDS_ANYWHERE, languages=("pt", "en"))

    assert _params(cls(), spec, monkeypatch)["filter[]"] == ["~language:por", "~language:eng"]


@pytest.mark.parametrize(("cls", "base_url"), REPOSITORIES)
def test_without_limits_there_is_no_filter_parameter(cls, base_url, monkeypatch):
    params = _params(cls(), QuerySpec(("agile",), fields=FIELDS_ANYWHERE), monkeypatch)

    assert "filter[]" not in params


def test_a_language_it_has_no_code_for_is_left_out_and_strict_refuses():
    client = BDTDAPIClient()
    lenient = QuerySpec(("agile",), fields=FIELDS_ANYWHERE, languages=("xx",))
    strict = QuerySpec(("agile",), fields=FIELDS_ANYWHERE, languages=("xx",), strict_limits=True)

    assert client.build_query(lenient) == "agile"
    with pytest.raises(Unsupported, match="languages"):
        client.build_query(strict)
