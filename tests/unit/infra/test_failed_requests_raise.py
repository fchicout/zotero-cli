"""Issue #750: a failed request is an error, never a count of 0 or a silently empty search."""

import pytest
import requests

from zotero_cli.core.exceptions import QuotaExhausted, RateLimited, Unavailable
from zotero_cli.infra.bdtd_api import BDTDAPIClient
from zotero_cli.infra.core_api import CoreAPIClient
from zotero_cli.infra.doaj_api import DOAJAPIClient
from zotero_cli.infra.openalex_api import OpenAlexAPIClient
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient

COUNTING = [CoreAPIClient, DOAJAPIClient, SemanticScholarAPIClient]
SEARCHING = [*COUNTING, OpenAlexAPIClient, BDTDAPIClient]


def _http_error(status):
    response = requests.Response()
    response.status_code = status
    return requests.exceptions.HTTPError(f"{status} error", response=response)


def _client(cls, monkeypatch, failure):
    client = cls()

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(client, "_get", fail)
    return client


def _ask(client, what):
    if what == "count":
        return client.count("agile")
    return list(client.search("agile"))


CASES = [
    pytest.param(cls, what, id=f"{cls.__name__}-{what}")
    for cls in SEARCHING
    for what in ("search", "count")
    if what == "search" or cls in COUNTING
]


@pytest.mark.parametrize(("cls", "what"), CASES)
def test_a_rate_limit_is_rate_limited(cls, what, monkeypatch):
    client = _client(cls, monkeypatch, _http_error(429))

    with pytest.raises(RateLimited, match="rate limiting"):
        _ask(client, what)


@pytest.mark.parametrize(("cls", "what"), CASES)
@pytest.mark.parametrize(
    "failure",
    [
        _http_error(500),
        _http_error(404),
        requests.exceptions.ConnectionError("down"),
        requests.exceptions.ReadTimeout("slow"),
        ValueError("not json"),
    ],
    ids=["500", "404", "connection", "timeout", "unreadable"],
)
def test_any_other_failure_is_unavailable(cls, what, failure, monkeypatch):
    client = _client(cls, monkeypatch, failure)

    with pytest.raises(Unavailable) as raised:
        _ask(client, what)

    assert raised.value.exit_code == 5
    assert "agile" in str(raised.value)


@pytest.mark.parametrize("what", ["search", "count"])
def test_a_refused_key_says_what_to_do(what, monkeypatch):
    client = SemanticScholarAPIClient(api_key="k")
    monkeypatch.setattr(client, "_get", lambda *a, **k: (_ for _ in ()).throw(_http_error(403)))

    with pytest.raises(Unavailable, match=r"Semantic Scholar refused.*\(HTTP 403\).*API key"):
        _ask(client, what)


def test_the_original_error_is_kept(monkeypatch):
    failure = requests.exceptions.ConnectionError("down")

    client = _client(CoreAPIClient, monkeypatch, failure)

    with pytest.raises(Unavailable) as raised:
        client.count("agile")

    assert raised.value.__cause__ is failure


def test_a_spent_allowance_is_a_rate_limit_too():
    assert issubclass(QuotaExhausted, RateLimited)
    assert issubclass(RateLimited, Unavailable)


def test_no_results_is_still_zero(monkeypatch):
    client = CoreAPIClient()
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"totalHits": 0, "results": []}'
    monkeypatch.setattr(client, "_get", lambda *a, **k: response)

    assert client.count("nothing matches") == 0
    assert list(client.search("nothing matches")) == []
