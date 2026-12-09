"""Issue #751: one question, written in each provider's dialect."""

from pathlib import Path
from typing import Any

import pytest

from zotero_cli.core.exceptions import UsageError
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    FIELDS_TITLE_ABSTRACT,
    MATCH_ALL,
    MATCH_ANY,
    QuerySpec,
    Unsupported,
    combine,
    quote,
)
from zotero_cli.infra.arxiv_lib import ArxivLibGateway
from zotero_cli.infra.bdtd_api import BDTDAPIClient
from zotero_cli.infra.core_api import CoreAPIClient
from zotero_cli.infra.doaj_api import DOAJAPIClient
from zotero_cli.infra.eric_api import ERICAPIClient
from zotero_cli.infra.europepmc_api import EuropePMCAPIClient
from zotero_cli.infra.inspire_hep_api import InspireHEPAPIClient
from zotero_cli.infra.openalex_api import OpenAlexAPIClient
from zotero_cli.infra.pubmed_api import PubMedAPIClient
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient
from zotero_cli.infra.vufind_repositories import LaReferenciaAPIClient, OasisBRAPIClient
from zotero_cli.infra.zbmath_api import ZBMathAPIClient

DOCS = Path(__file__).resolve().parents[3] / "docs" / "DATA_SOURCES.md"
BEGIN, END = "<!-- query-dialects:begin -->", "<!-- query-dialects:end -->"

TWO = QuerySpec(("agile", "scrum"))  # any, in the title and abstract
TWO_ANYWHERE = QuerySpec(("agile", "scrum"), fields=FIELDS_ANYWHERE)

# (provider label, how to get its builder). Each source added to the project registers here.
PROVIDERS = [
    ("arXiv", ArxivLibGateway),
    ("OpenAlex", OpenAlexAPIClient),
    ("PubMed", PubMedAPIClient),
    ("Europe PMC", EuropePMCAPIClient),
    ("ERIC", ERICAPIClient),
    ("INSPIRE-HEP", InspireHEPAPIClient),
    ("zbMATH Open", ZBMathAPIClient),
    ("CORE", CoreAPIClient),
    ("DOAJ", DOAJAPIClient),
    ("Semantic Scholar", SemanticScholarAPIClient),
    ("BDTD (VuFind)", BDTDAPIClient),
    ("OASIS.BR (VuFind)", OasisBRAPIClient),
    ("La Referencia (VuFind)", LaReferenciaAPIClient),
]


def _expression(factory) -> str:
    builder: Any = factory()
    spec = TWO if FIELDS_TITLE_ABSTRACT in builder.query_scopes else TWO_ANYWHERE
    try:
        return str(builder.build_query(spec))
    except Unsupported:
        return "not supported (no OR operator)"


def _table() -> str:
    lines = [
        "| Source | Limits to | `agile` or `scrum` |",
        "| :--- | :--- | :--- |",
    ]
    for label, factory in PROVIDERS:
        scopes = factory().query_scopes
        limit = "title and abstract" if FIELDS_TITLE_ABSTRACT in scopes else "anywhere only"
        lines.append(f"| {label} | {limit} | `{_expression(factory)}` |")
    return "\n".join(lines)


def test_terms_are_trimmed_and_checked():
    assert QuerySpec(("  machine   learning ", "agile")).terms == ("machine learning", "agile")


@pytest.mark.parametrize(
    "terms", [(), ("",), ("  ",), ("a", "")], ids=["none", "empty", "blank", "one blank"]
)
def test_a_query_needs_real_terms(terms):
    with pytest.raises(UsageError, match="at least one"):
        QuerySpec(terms)


@pytest.mark.parametrize(
    "term", ["ti:agile", 'agile"', "agile)", "a|b", "agile[tiab]", "a*", "x\\y"]
)
def test_query_syntax_in_a_term_is_refused(term):
    with pytest.raises(UsageError, match="query syntax"):
        QuerySpec((term,))


def test_match_and_fields_are_checked():
    with pytest.raises(UsageError, match="match"):
        QuerySpec(("a",), match="some")
    with pytest.raises(UsageError, match="fields"):
        QuerySpec(("a",), fields="body")


def test_a_phrase_is_quoted_and_a_word_is_not():
    assert (quote("machine learning"), quote("agile")) == ('"machine learning"', "agile")


def test_combine_groups_each_term_only_when_there_are_several():
    one = QuerySpec(("agile",))
    assert combine(one, lambda t: f"a:{t} OR b:{t}") == "a:agile OR b:agile"
    assert (
        combine(TWO, lambda t: f"a:{t} OR b:{t}") == "(a:agile OR b:agile) OR (a:scrum OR b:scrum)"
    )
    both = QuerySpec(("agile", "scrum"), match=MATCH_ALL)
    assert (
        combine(both, lambda t: f"a:{t} OR b:{t}")
        == "(a:agile OR b:agile) AND (a:scrum OR b:scrum)"
    )


def test_arxiv_dialect():
    gateway = ArxivLibGateway()

    assert gateway.build_query(TWO) == "(ti:agile OR abs:agile) OR (ti:scrum OR abs:scrum)"
    assert gateway.build_query(TWO_ANYWHERE) == "all:agile OR all:scrum"
    assert gateway.build_query(QuerySpec(("machine learning",))) == (
        'ti:"machine learning" OR abs:"machine learning"'
    )
    assert gateway.build_query(QuerySpec(("a", "b"), match=MATCH_ALL, fields=FIELDS_ANYWHERE)) == (
        "all:a AND all:b"
    )


def test_doaj_dialect():
    client = DOAJAPIClient()

    assert client.build_query(TWO) == (
        "(bibjson.title:agile OR bibjson.abstract:agile) "
        "OR (bibjson.title:scrum OR bibjson.abstract:scrum)"
    )
    assert client.build_query(TWO_ANYWHERE) == "agile OR scrum"


@pytest.mark.parametrize("factory", [CoreAPIClient, BDTDAPIClient])
def test_a_source_without_field_syntax_searches_everywhere_and_says_so(factory):
    client = factory()

    assert client.query_scopes == {FIELDS_ANYWHERE}
    assert client.build_query(TWO_ANYWHERE) == "agile OR scrum"
    assert client.build_query(QuerySpec(("a", "b"), match=MATCH_ALL, fields=FIELDS_ANYWHERE)) == (
        "a AND b"
    )
    with pytest.raises(Unsupported, match="title_and_abstract|cannot limit"):
        client.build_query(TWO)


def test_openalex_limits_to_title_and_abstract_with_a_filter():
    client = OpenAlexAPIClient()

    assert client.build_query(TWO) == "title_and_abstract.search:agile OR scrum"
    assert client.build_query(QuerySpec(("machine learning", "agile"), match=MATCH_ALL)) == (
        'title_and_abstract.search:"machine learning" AND agile'
    )
    assert client.build_query(TWO_ANYWHERE) == "agile OR scrum"


def test_semantic_scholar_can_only_be_asked_one_term():
    client = SemanticScholarAPIClient()

    assert client.build_query(QuerySpec(("agile",), fields=FIELDS_ANYWHERE)) == "agile"
    with pytest.raises(Unsupported, match="no OR operator"):
        client.build_query(TWO_ANYWHERE)


def test_unsupported_is_a_usage_error_with_exit_2():
    assert issubclass(Unsupported, UsageError)
    assert Unsupported.exit_code == 2


def test_any_and_all_are_the_only_matches():
    assert {MATCH_ANY, MATCH_ALL} == {"any", "all"}


@pytest.mark.skipif(not DOCS.exists(), reason="docs not shipped")
def test_the_docs_show_the_same_dialects():
    text = DOCS.read_text(encoding="utf-8")

    assert BEGIN in text
    assert END in text
    assert text.split(BEGIN)[1].split(END)[0].strip() == _table()
