"""Issue #772: a refused Semantic Scholar key says it may have been removed for inactivity."""

import logging

import pytest
import requests

from zotero_cli.core.exceptions import Unavailable
from zotero_cli.core.utils.provider_notes import SEMANTIC_SCHOLAR_KEY_EXPIRY
from zotero_cli.infra import semantic_scholar_api
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient


def _refused(status):
    response = requests.Response()
    response.status_code = status
    return requests.exceptions.HTTPError(f"{status} error", response=response)


@pytest.fixture(autouse=True)
def _not_yet_reported(monkeypatch):
    monkeypatch.setattr(semantic_scholar_api, "_refusal_reported", False)
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)


def test_the_note_names_the_60_days_and_where_to_ask_for_a_new_key():
    assert "60 days" in SEMANTIC_SCHOLAR_KEY_EXPIRY
    assert "https://www.semanticscholar.org/product/api" in SEMANTIC_SCHOLAR_KEY_EXPIRY


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_in_a_search_says_it_may_have_lapsed(status, monkeypatch):
    client = SemanticScholarAPIClient(api_key="k")
    failure = _refused(status)
    monkeypatch.setattr(client, "_get", lambda *a, **k: (_ for _ in ()).throw(failure))

    with pytest.raises(Unavailable) as raised:
        client.count("agile")

    assert f"(HTTP {status})" in str(raised.value)
    assert SEMANTIC_SCHOLAR_KEY_EXPIRY in str(raised.value)


def test_a_refused_request_without_a_key_does_not_talk_about_a_lapsed_key(monkeypatch):
    client = SemanticScholarAPIClient()
    failure = _refused(403)
    monkeypatch.setattr(client, "_get", lambda *a, **k: (_ for _ in ()).throw(failure))

    with pytest.raises(Unavailable) as raised:
        client.count("agile")

    assert "60 days" not in str(raised.value)


def test_the_lookup_warning_carries_the_note_once(monkeypatch, caplog):
    client = SemanticScholarAPIClient(api_key="k")
    failure = _refused(403)
    monkeypatch.setattr(client, "_get", lambda *a, **k: (_ for _ in ()).throw(failure))

    with caplog.at_level(logging.WARNING):
        client.get_paper_metadata("10.1000/1")
        client.get_paper_metadata("10.1000/2")

    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert SEMANTIC_SCHOLAR_KEY_EXPIRY in warnings[0]
