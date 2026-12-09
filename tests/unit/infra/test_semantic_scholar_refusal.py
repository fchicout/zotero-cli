"""Issue #732: a refused request is one warning, not a traceback per DOI."""

import logging

import pytest
import requests

from zotero_cli.infra import semantic_scholar_api
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient


@pytest.fixture(autouse=True)
def _not_yet_reported(monkeypatch):
    monkeypatch.setattr(semantic_scholar_api, "_refusal_reported", False)
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)


def _refusing_client(monkeypatch, status, api_key="k"):
    client = SemanticScholarAPIClient(api_key=api_key)
    response = requests.Response()
    response.status_code = status

    def refuse(*args, **kwargs):
        raise requests.exceptions.HTTPError(f"{status} Client Error", response=response)

    monkeypatch.setattr(client, "_get", refuse)
    return client


def _shown(caplog):
    """What reaches the terminal without -v."""
    return [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize("status", [401, 403])
def test_a_batch_gets_one_warning_and_no_traceback(monkeypatch, caplog, status):
    caplog.set_level(logging.DEBUG)
    client = _refusing_client(monkeypatch, status)

    for number in range(3):
        assert client.get_paper_metadata(f"10.1000/{number}") is None

    [warning] = _shown(caplog)
    assert warning.levelno == logging.WARNING
    assert warning.exc_info is None
    assert f"refused the API key ({status})" in warning.getMessage()
    assert "semantic_scholar_api_key" in warning.getMessage()


def test_the_traceback_is_kept_for_verbose_runs(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    _refusing_client(monkeypatch, 403).get_paper_metadata("10.1000/x")

    assert any(r.levelno == logging.DEBUG and r.exc_info for r in caplog.records)


def test_without_a_key_the_advice_differs(monkeypatch, caplog):
    _refusing_client(monkeypatch, 403, api_key=None).get_paper_metadata("10.1000/x")

    [warning] = _shown(caplog)
    assert "refused the request (403)" in warning.getMessage()


def test_other_failures_keep_their_traceback(monkeypatch, caplog):
    _refusing_client(monkeypatch, 500).get_paper_metadata("10.1000/x")

    [error] = _shown(caplog)
    assert error.levelno == logging.ERROR
    assert error.exc_info


def test_a_missing_paper_is_still_silent(monkeypatch, caplog):
    assert _refusing_client(monkeypatch, 404).get_paper_metadata("10.1000/x") is None

    assert _shown(caplog) == []


def _rate_limited(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(semantic_scholar_api, "_rate_limit_reported", False)
    return _refusing_client(monkeypatch, 429)


def test_a_429_on_a_batch_of_lookups_is_one_warning_and_no_traceback(monkeypatch, caplog):
    client = _rate_limited(monkeypatch, caplog)

    for number in range(3):
        assert client.get_paper_metadata(f"10.1000/{number}") is None

    [warning] = _shown(caplog)
    assert warning.levelno == logging.WARNING
    assert warning.exc_info is None
    assert "rate limiting requests (429)" in warning.getMessage()


def test_the_429_traceback_is_kept_for_verbose_runs(monkeypatch, caplog):
    client = _rate_limited(monkeypatch, caplog)

    client.get_paper_metadata("10.1000/x")

    assert any(r.levelno == logging.DEBUG and r.exc_info for r in caplog.records)


def test_a_429_and_a_refused_key_are_reported_separately(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(semantic_scholar_api, "_rate_limit_reported", False)

    _refusing_client(monkeypatch, 429).get_paper_metadata("10.1000/a")
    _refusing_client(monkeypatch, 403).get_paper_metadata("10.1000/b")

    assert len(_shown(caplog)) == 2
