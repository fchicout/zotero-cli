"""Issue #799: a QuerySpec can limit the publication years and the languages."""

from typing import Any, ClassVar, FrozenSet, Iterator, Mapping, Optional

import pytest

from zotero_cli.core.exceptions import UsageError
from zotero_cli.core.interfaces import SearchableMetadataProvider
from zotero_cli.core.query_spec import (
    FIELDS_ANYWHERE,
    LIMIT_LANGUAGES,
    LIMIT_YEARS,
    QuerySpec,
    Unsupported,
    attach_limits,
    split_limits,
    with_limits,
)

TERMS = ("agile",)
FOUR_DIGITS = "four-digit year"


def spec(**limits: Any) -> QuerySpec:
    return QuerySpec(TERMS, **limits)


class Source(SearchableMetadataProvider):
    """A provider with settable capabilities, to exercise the shared rules."""

    supported_limits: ClassVar[FrozenSet[str]] = frozenset({LIMIT_YEARS, LIMIT_LANGUAGES})
    language_codes: ClassVar[Optional[Mapping[str, str]]] = {"en": "eng", "pt": "por"}

    def search(self, *args: Any, **kwargs: Any) -> Iterator[Any]:
        return iter(())


class YearsOnly(Source):
    supported_limits = frozenset({LIMIT_YEARS})
    language_codes = None


class Nothing(Source):
    supported_limits = frozenset()


# --- the question -------------------------------------------------------------------------------


def test_a_spec_without_limits_asks_for_none():
    assert spec().requested_limits == frozenset()
    assert (spec().year_from, spec().year_to, spec().languages, spec().strict_limits) == (
        None,
        None,
        (),
        False,
    )


@pytest.mark.parametrize(
    ("limits", "asked"),
    [
        ({"year_from": 2020}, {LIMIT_YEARS}),
        ({"year_to": 2024}, {LIMIT_YEARS}),
        ({"year_from": 2020, "year_to": 2024}, {LIMIT_YEARS}),
        ({"languages": ("en",)}, {LIMIT_LANGUAGES}),
        ({"year_from": 2020, "languages": ("en", "pt")}, {LIMIT_YEARS, LIMIT_LANGUAGES}),
    ],
)
def test_the_requested_limits_name_what_was_asked(limits, asked):
    assert spec(**limits).requested_limits == frozenset(asked)


def test_one_year_is_a_window_of_one_year():
    assert spec(year_from=2021, year_to=2021).year_from == 2021


@pytest.mark.parametrize("year", [999, 10000, 0, -2020, 20])
def test_a_year_must_have_four_digits(year):
    with pytest.raises(UsageError, match=FOUR_DIGITS):
        spec(year_from=year)
    with pytest.raises(UsageError, match=FOUR_DIGITS):
        spec(year_to=year)


@pytest.mark.parametrize("year", ["2020", 2020.0, True])
def test_a_year_must_be_an_integer(year):
    with pytest.raises(UsageError, match=FOUR_DIGITS):
        spec(year_from=year)


def test_an_empty_window_is_refused():
    with pytest.raises(UsageError, match="after year_to"):
        spec(year_from=2025, year_to=2020)


@pytest.mark.parametrize("code", ["EN", "eng", "e", "", "e1", "en ", None, 5])
def test_a_language_is_a_lower_case_two_letter_code(code):
    with pytest.raises(UsageError, match="ISO 639-1"):
        spec(languages=(code,))


def test_a_bare_string_is_not_a_list_of_languages():
    with pytest.raises(UsageError, match="two-letter codes"):
        spec(languages="en")


def test_languages_are_deduplicated_in_order_and_may_be_given_as_a_list():
    assert spec(languages=["pt", "en", "pt"]).languages == ("pt", "en")


def test_strict_limits_is_a_flag():
    with pytest.raises(UsageError, match="True or False"):
        spec(strict_limits="yes")


def test_a_spec_with_limits_is_still_hashable_and_equal():
    from_tuple = spec(year_from=2020, languages=("en",))
    from_list = spec(year_from=2020, languages=["en"])

    assert from_tuple == from_list
    assert hash(from_tuple) == hash(from_list)


# --- what a provider applies --------------------------------------------------------------------


def test_a_provider_applies_what_it_supports():
    asked = spec(year_from=2020, languages=("en",))

    assert Source().applied_limits(asked) == {LIMIT_YEARS, LIMIT_LANGUAGES}
    assert YearsOnly().applied_limits(asked) == {LIMIT_YEARS}
    assert Nothing().applied_limits(asked) == frozenset()


def test_nothing_is_applied_when_nothing_is_asked():
    assert Source().applied_limits(spec()) == frozenset()


def test_a_language_the_source_has_no_word_for_is_not_applied_at_all():
    asked = spec(languages=("en", "xx"))

    assert Source().applied_limits(asked) == frozenset()


def test_language_values_are_written_the_way_the_source_does():
    assert Source().language_values(spec(languages=("pt", "en"))) == ["por", "eng"]
    assert YearsOnly().language_values(spec(languages=("pt", "en"))) == ["pt", "en"]


# --- strict_limits ------------------------------------------------------------------------------


def test_lenient_is_the_default_and_builds_the_question_without_the_limit():
    assert (
        Nothing().build_query(spec(year_from=2020, languages=("en",), fields=FIELDS_ANYWHERE))
        == "agile"
    )


def test_strict_refuses_a_limit_the_source_cannot_apply():
    source = YearsOnly()
    asked = spec(year_from=2020, languages=("en",), strict_limits=True)

    with pytest.raises(Unsupported, match="languages"):
        source.enforce_limits(asked)


def test_strict_names_every_limit_that_is_missing():
    source = Nothing()
    asked = spec(year_from=2020, languages=("en",), strict_limits=True)

    with pytest.raises(Unsupported, match="languages and years"):
        source.enforce_limits(asked)


def test_strict_is_quiet_when_every_limit_can_be_applied():
    Source().enforce_limits(spec(year_from=2020, languages=("en",), strict_limits=True))


def test_strict_applies_through_the_default_build_query():
    source = Nothing()
    asked = spec(languages=("en",), strict_limits=True, fields=FIELDS_ANYWHERE)

    with pytest.raises(Unsupported):
        source.build_query(asked)


def test_unsupported_is_a_usage_error():
    assert issubclass(Unsupported, UsageError)


# --- helpers for the dialects ---------------------------------------------------------------------


def test_with_limits_adds_each_clause_with_the_sources_and():
    assert with_limits("agile", ["y:2020", "l:en"]) == "agile AND y:2020 AND l:en"
    assert with_limits("agile", ["y:2020"], "and") == "agile and y:2020"


def test_with_limits_groups_an_expression_that_is_an_or():
    assert (
        with_limits("t agile or ab agile", ["date 2020->"], "and")
        == "(t agile or ab agile) and date 2020->"
    )
    assert with_limits("ti:a | ab:a", ["py:2020"], "&") == "(ti:a | ab:a) & py:2020"


def test_with_limits_without_clauses_leaves_the_expression_alone():
    assert with_limits("a OR b", []) == "a OR b"
    assert with_limits("a OR b", [""]) == "a OR b"


# --- the carrier for sources that take limits as parameters ---------------------------------------------


def test_limits_travel_after_the_words_and_come_back():
    carried = attach_limits("agile OR scrum", years="2020-2024", languages="por|eng")

    question, limits = split_limits(carried)

    assert question == "agile OR scrum"
    assert limits == {"years": "2020-2024", "languages": "por|eng"}


def test_a_question_without_limits_is_unchanged():
    assert attach_limits("agile") == "agile"
    assert attach_limits("agile", years="") == "agile"
    assert split_limits("agile") == ("agile", {})


@pytest.mark.parametrize("value", ["a;b", "a=b", "a\x1eb"])
def test_a_reserved_character_in_a_limit_is_refused(value):
    with pytest.raises(UsageError, match="reserved"):
        attach_limits("agile", years=value)
