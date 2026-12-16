"""Issue #823: a question that is an AND of OR-groups, written in every provider's dialect."""

from typing import Any, Dict

import pytest

from zotero_cli.core.exceptions import UsageError
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    FIELDS_TITLE_ABSTRACT,
    QuerySpec,
    Unsupported,
    split_limits,
)
from zotero_cli.infra.arxiv_lib import ArxivLibGateway
from zotero_cli.infra.doaj_api import DOAJAPIClient
from zotero_cli.infra.eric_api import ERICAPIClient
from zotero_cli.infra.europepmc_api import EuropePMCAPIClient
from zotero_cli.infra.inspire_hep_api import InspireHEPAPIClient
from zotero_cli.infra.openalex_api import OpenAlexAPIClient
from zotero_cli.infra.pubmed_api import PubMedAPIClient
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient
from zotero_cli.infra.vufind_api import VuFindClient
from zotero_cli.infra.zbmath_api import ZBMathAPIClient

AGILE = "agile"
GROUPS_ARG = "groups"
ALERT = ("security alert", "anomaly report")
TRIAGE = ("alert triage", "alert prioritisation")
SOC = ("security operations center",)
GROUPS = (ALERT, TRIAGE, SOC)


def _build(cls: Any, spec: QuerySpec) -> str:
    # a client made without __init__: build_query reads no connection state
    return str(object.__new__(cls).build_query(spec))


# --- the spec -------------------------------------------------------------------------------------


def test_groups_are_kept_as_given_with_their_spaces_tidied() -> None:
    spec = QuerySpec(groups=(("a  b", "c"), ("d",)))

    assert spec.groups == (("a b", "c"), ("d",))
    assert spec.terms == ()
    assert spec.clauses == (("a b", "c"), ("d",))
    assert spec.term_count == 3


def test_terms_with_any_are_one_group() -> None:
    assert QuerySpec(("a", "b")).clauses == (("a", "b"),)


def test_terms_with_all_are_a_group_for_each_term() -> None:
    assert QuerySpec(("a", "b"), match="all").clauses == (("a",), ("b",))


def test_the_old_form_still_builds_the_same_questions() -> None:
    assert _build(PubMedAPIClient, QuerySpec((AGILE, "scrum"))) == "agile[tiab] OR scrum[tiab]"
    assert (
        _build(PubMedAPIClient, QuerySpec((AGILE, "scrum"), match="all"))
        == "agile[tiab] AND scrum[tiab]"
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {GROUPS_ARG: (("a",),), "terms": ("b",)},
        {GROUPS_ARG: (("a",),), "match": "all"},
    ],
)
def test_terms_and_groups_are_not_mixed(kwargs: Dict[str, Any]) -> None:
    with pytest.raises(UsageError, match="either terms"):
        QuerySpec(**kwargs)


@pytest.mark.parametrize(GROUPS_ARG, [((),), (("a",), ()), (("",),), (("  ",),)])
def test_a_group_needs_a_non_empty_term(groups: Any) -> None:
    with pytest.raises(UsageError):
        QuerySpec(groups=groups)


def test_a_group_term_cannot_carry_query_syntax() -> None:
    with pytest.raises(UsageError, match="query syntax"):
        QuerySpec(groups=(("a OR (b)",),))


def test_groups_must_be_a_list_of_lists() -> None:
    with pytest.raises(UsageError, match="list of groups"):
        QuerySpec(groups=("abc",))  # type: ignore[arg-type]


def test_a_spec_with_nothing_still_fails() -> None:
    with pytest.raises(UsageError, match="at least one"):
        QuerySpec()


# --- every provider that can express it keeps the grouping --------------------------------------


def test_pubmed_groups_with_the_field_inside_each_term() -> None:
    assert _build(PubMedAPIClient, QuerySpec(groups=GROUPS)) == (
        '("security alert"[tiab] OR "anomaly report"[tiab]) AND '
        '("alert triage"[tiab] OR "alert prioritisation"[tiab]) AND '
        '"security operations center"[tiab]'
    )


def test_europepmc_groups_each_term_field_pair() -> None:
    built = _build(EuropePMCAPIClient, QuerySpec(groups=((("a b", "c")), ("d",))))

    assert built == (
        '((TITLE:"a b" OR ABSTRACT:"a b") OR (TITLE:c OR ABSTRACT:c)) AND (TITLE:d OR ABSTRACT:d)'
    )


def test_arxiv_groups() -> None:
    built = _build(ArxivLibGateway, QuerySpec(groups=((("a", "b")), ("c",))))

    assert built == "((ti:a OR abs:a) OR (ti:b OR abs:b)) AND (ti:c OR abs:c)"


def test_inspire_uses_its_lower_case_operators() -> None:
    built = _build(InspireHEPAPIClient, QuerySpec(groups=((("a", "b")), ("c",))))

    assert built == "((t a or ab a) or (t b or ab b)) and (t c or ab c)"


def test_zbmath_uses_its_bars_and_ampersands() -> None:
    built = _build(ZBMathAPIClient, QuerySpec(groups=((("a", "b")), ("c",))))

    assert built == "((ti:a | ab:a) | (ti:b | ab:b)) & (ti:c | ab:c)"


def test_doaj_and_eric_group_their_fields() -> None:
    spec = QuerySpec(groups=((("a", "b")), ("c",)))

    assert _build(DOAJAPIClient, spec) == (
        "((bibjson.title:a OR bibjson.abstract:a) OR (bibjson.title:b OR bibjson.abstract:b)) "
        "AND (bibjson.title:c OR bibjson.abstract:c)"
    )
    assert _build(ERICAPIClient, spec) == (
        "((title:a OR description:a) OR (title:b OR description:b)) AND (title:c OR description:c)"
    )


def test_openalex_puts_the_whole_expression_behind_its_scope_filter() -> None:
    question, limits = split_limits(_build(OpenAlexAPIClient, QuerySpec(groups=GROUPS)))

    assert question == (
        'title_and_abstract.search:("security alert" OR "anomaly report") AND '
        '("alert triage" OR "alert prioritisation") AND "security operations center"'
    )
    assert limits == {}


def test_vufind_takes_the_groups_when_the_scope_is_anywhere() -> None:
    spec = QuerySpec(groups=GROUPS, fields=FIELDS_ANYWHERE)

    question, _ = split_limits(_build(VuFindClient, spec))

    assert question == (
        '("security alert" OR "anomaly report") AND '
        '("alert triage" OR "alert prioritisation") AND "security operations center"'
    )


# --- the limits apply to the whole expression ----------------------------------------------------


def test_the_year_window_and_language_apply_to_all_the_groups() -> None:
    spec = QuerySpec(groups=GROUPS, year_from=2020, year_to=2024, languages=("en",))

    built = _build(PubMedAPIClient, spec)

    assert built.startswith('(("security alert"[tiab] OR "anomaly report"[tiab]) AND ')
    assert built.endswith(") AND 2020:2024[dp] AND english[la]")


def test_openalex_limits_travel_beside_the_groups() -> None:
    spec = QuerySpec(groups=GROUPS, year_from=2020, languages=("en",))

    _, limits = split_limits(_build(OpenAlexAPIClient, spec))

    assert limits["filter"] == "publication_year:>2019,language:en"


# --- a source that cannot, says so ---------------------------------------------------------------


def test_semantic_scholar_cannot_ask_for_groups() -> None:
    spec = QuerySpec(groups=GROUPS)

    with pytest.raises(Unsupported, match="5 terms"):
        _build(SemanticScholarAPIClient, spec)


def test_semantic_scholar_can_still_ask_for_one_term_in_one_group() -> None:
    assert (
        _build(SemanticScholarAPIClient, QuerySpec(groups=((AGILE,),), fields=FIELDS_ANYWHERE))
        == AGILE
    )


def test_a_scope_a_source_lacks_is_still_refused_with_groups() -> None:
    spec = QuerySpec(groups=GROUPS, fields=FIELDS_TITLE_ABSTRACT)

    with pytest.raises(Unsupported, match="title_and_abstract"):
        _build(VuFindClient, spec)
