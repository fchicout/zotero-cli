"""What every search-and-count provider built on PagedSearchClient must do (Issues #744-#749).

Each provider is described by how its service answers: the JSON for `total` matches of which a
page of `ids` is returned. The same checks then run against every one of them."""

from typing import Any, Dict, List

import pytest
import requests

from zotero_cli.core.exceptions import RateLimited, Unavailable
from zotero_cli.core.interfaces import (
    CountableMetadataProvider,
    CountedSearchProvider,
    SearchableMetadataProvider,
)
from zotero_cli.infra.bdtd_api import BDTDAPIClient
from zotero_cli.infra.eric_api import ERICAPIClient
from zotero_cli.infra.inspire_hep_api import InspireHEPAPIClient
from zotero_cli.infra.openalex_api import OpenAlexAPIClient
from zotero_cli.infra.vufind_repositories import LaReferenciaAPIClient, OasisBRAPIClient
from zotero_cli.infra.zbmath_api import ZBMathAPIClient


def _eric(total: int, ids: List[int]) -> Dict[str, Any]:
    return {
        "response": {
            "numFound": total,
            "docs": [{"id": f"EJ{i}", "title": f"paper {i}", "description": "d"} for i in ids],
        }
    }


def _inspire(total: int, ids: List[int]) -> Dict[str, Any]:
    return {
        "hits": {
            "total": total,
            "hits": [
                {"id": str(i), "metadata": {"titles": [{"title": f"paper {i}"}]}} for i in ids
            ],
        }
    }


def _zbmath(total: int, ids: List[int]) -> Dict[str, Any]:
    return {
        "status": {"nr_total_results": total},
        "result": [{"id": i, "title": {"title": f"paper {i}"}} for i in ids],
    }


def _vufind(total: int, ids: List[int]) -> Dict[str, Any]:
    return {
        "resultCount": total,
        "status": "OK",
        "records": [{"id": f"R{i}", "title": f"paper {i}"} for i in ids],
    }


def _vufind_offset(params: Dict[str, Any]) -> int:
    return (int(params["page"]) - 1) * int(params["limit"])


def _openalex(total: int, ids: List[int]) -> Dict[str, Any]:
    return {
        "meta": {"count": total},
        "results": [
            {"id": f"https://openalex.org/W{i}", "display_name": f"paper {i}"} for i in ids
        ],
    }


# name -> (client class, answer builder, the request parameter that carries the page size, and
# how to read the offset of the first record asked for from the request's parameters)
PROVIDERS: Dict[str, Any] = {
    "BDTD": (BDTDAPIClient, _vufind, "limit", _vufind_offset),
    "OASIS.BR": (OasisBRAPIClient, _vufind, "limit", _vufind_offset),
    "La Referencia": (LaReferenciaAPIClient, _vufind, "limit", _vufind_offset),
    "OpenAlex": (
        OpenAlexAPIClient,
        _openalex,
        "per-page",
        lambda p: (int(p["page"]) - 1) * int(p["per-page"]),
    ),
    "ERIC": (ERICAPIClient, _eric, "rows", lambda p: int(p["start"])),
    "zbMATH Open": (
        ZBMathAPIClient,
        _zbmath,
        "results_per_page",
        lambda p: int(p["page"]) * int(p["results_per_page"]),
    ),
    "INSPIRE-HEP": (
        InspireHEPAPIClient,
        _inspire,
        "size",
        lambda p: (int(p["page"]) - 1) * int(p["size"]),
    ),
}
TOTAL = 250


class _Answer:
    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def _fake(name: str):
    cls, answer, size_key, offset_of = PROVIDERS[name]
    client = cls()
    client.min_request_interval = 0
    client.calls = []
    client.failure = None
    client.payload = None

    def get(endpoint="", params=None, deadline=None):
        client.calls.append(dict(params or {}))
        if client.failure:
            raise client.failure
        if client.payload is not None:
            return _Answer(client.payload)
        offset, size = offset_of(params), int(params[size_key])
        return _Answer(answer(TOTAL, list(range(offset, min(offset + size, TOTAL)))))

    client._get = get
    return client


names = pytest.mark.parametrize("name", sorted(PROVIDERS))


@names
def test_it_has_all_the_capabilities(name):
    client = PROVIDERS[name][0]()

    assert isinstance(client, SearchableMetadataProvider)
    assert isinstance(client, CountableMetadataProvider)
    assert isinstance(client, CountedSearchProvider)


@names
def test_count_is_one_request_for_one_record(name):
    client = _fake(name)

    assert client.count("agile") == TOTAL
    assert len(client.calls) == 1
    assert int(client.calls[0][PROVIDERS[name][2]]) == 1


@names
def test_search_page_is_one_request(name):
    client = _fake(name)

    total, papers = client.search_page("agile", max_results=4)

    assert (total, len(papers), len(client.calls)) == (TOTAL, 4, 1)
    assert papers[0].title == "paper 0"


@names
def test_search_pages_until_the_matches_run_out(name):
    client = _fake(name)

    assert len(list(client.search("agile", max_results=1000))) == TOTAL


@names
def test_search_stops_at_max_results(name):
    client = _fake(name)

    assert len(list(client.search("agile", max_results=120))) == 120


@names
@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_failed_request_raises(name, call):
    client = _fake(name)
    client.failure = requests.exceptions.ConnectionError("down")

    with pytest.raises(Unavailable):
        _drive(client, call)


@names
@pytest.mark.parametrize("call", ["count", "search_page", "search"])
def test_a_429_is_rate_limited(name, call):
    client = _fake(name)
    response = requests.Response()
    response.status_code = 429
    client.failure = requests.exceptions.HTTPError("429", response=response)

    with pytest.raises(RateLimited):
        _drive(client, call)


@names
def test_an_answer_that_is_not_an_object_is_unreadable_not_zero(name):
    client = _fake(name)
    client.payload = ["unexpected"]

    with pytest.raises(Unavailable, match="could not be read"):
        client.count("agile")


def _drive(client, call):
    if call == "search":
        return list(client.search("agile"))
    return getattr(client, call)("agile")
