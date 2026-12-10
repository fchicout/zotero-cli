"""Issue #799: the tables that turn a two-letter language code into each source's word."""

import re

from zotero_cli.core.query_spec import QuerySpec
from zotero_cli.core.utils.languages import ENGLISH_NAME, ISO3_BIBLIOGRAPHIC, LOWER_NAME


def test_the_three_tables_cover_the_same_languages():
    assert set(ISO3_BIBLIOGRAPHIC) == set(ENGLISH_NAME) == set(LOWER_NAME)


def test_every_code_is_one_a_queryspec_accepts():
    for code in ENGLISH_NAME:
        assert QuerySpec(("agile",), languages=(code,)).languages == (code,)


def test_the_words_have_the_expected_shape():
    assert all(re.fullmatch(r"[a-z]{3}", value) for value in ISO3_BIBLIOGRAPHIC.values())
    assert all(re.fullmatch(r"[A-Z][a-z]+", value) for value in ENGLISH_NAME.values())
    assert all(value == ENGLISH_NAME[code].lower() for code, value in LOWER_NAME.items())


def test_the_bibliographic_form_is_used_where_it_differs_from_the_terminologic_one():
    assert ISO3_BIBLIOGRAPHIC["fr"] == "fre"
    assert ISO3_BIBLIOGRAPHIC["de"] == "ger"
    assert ISO3_BIBLIOGRAPHIC["en"] == "eng"


def test_no_two_languages_share_a_three_letter_code():
    assert len(set(ISO3_BIBLIOGRAPHIC.values())) == len(ISO3_BIBLIOGRAPHIC)
