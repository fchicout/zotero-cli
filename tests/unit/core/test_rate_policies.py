"""Issue #754: one table of per-host rate policies, used by the clients and shown in the docs."""

import importlib
import inspect
import pkgutil
from pathlib import Path

import pytest

import zotero_cli.infra as infra
from zotero_cli.core.utils import rate_policies
from zotero_cli.core.utils.rate_policies import POLICIES, RatePolicy, policy_for
from zotero_cli.infra.arxiv_lib import ARXIV_DELAY_SECONDS
from zotero_cli.infra.base_api_client import BaseAPIClient
from zotero_cli.infra.pubmed_api import PubMedAPIClient
from zotero_cli.infra.semantic_scholar_api import SemanticScholarAPIClient

DOCS = Path(__file__).resolve().parents[3] / "docs" / "DATA_SOURCES.md"


def _client_classes():
    for module in pkgutil.iter_modules(infra.__path__):
        importlib.import_module(f"zotero_cli.infra.{module.name}")
    pending, found = list(BaseAPIClient.__subclasses__()), []
    while pending:
        cls = pending.pop()
        found.append(cls)
        pending.extend(cls.__subclasses__())
    # A client that others extend is a base (it has no address of its own).
    return [
        cls
        for cls in found
        if cls.__module__.startswith("zotero_cli.infra.")
        and not inspect.isabstract(cls)
        and not cls.__subclasses__()
    ]


def test_every_client_talks_to_a_host_that_has_an_entry():
    classes = _client_classes()
    assert len(classes) >= 10

    missing = [cls.__name__ for cls in classes if cls().policy.host not in POLICIES]

    assert missing == [], "add the host of these clients to core/utils/rate_policies.py"


def test_every_entry_says_where_its_numbers_come_from():
    assert [p.host for p in POLICIES.values() if not p.source] == []


def test_a_key_changes_the_interval_only_where_the_provider_says_so():
    assert PubMedAPIClient().min_request_interval == 0.34
    assert PubMedAPIClient(api_key="k").min_request_interval == 0.1
    assert SemanticScholarAPIClient(api_key="k").min_request_interval == 1.1
    assert SemanticScholarAPIClient().min_request_interval == 1.1


def test_arxiv_uses_the_tables_interval():
    assert ARXIV_DELAY_SECONDS == POLICIES["export.arxiv.org"].interval == 3.0


def test_a_url_or_a_host_finds_the_entry():
    assert policy_for("https://API.Crossref.org/works") is POLICIES["api.crossref.org"]
    assert policy_for("eutils.ncbi.nlm.nih.gov") is POLICIES["eutils.ncbi.nlm.nih.gov"]


def test_an_unknown_host_gets_the_project_defaults():
    policy = policy_for("https://example.test/x")

    assert (policy.host, policy.interval, policy.timeout) == ("example.test", 0.34, 10.0)


def test_the_clients_timeout_comes_from_the_table(monkeypatch):
    client = SemanticScholarAPIClient()
    monkeypatch.setattr(client, "policy", RatePolicy("api.semanticscholar.org", timeout=7.0))
    seen = {}

    class Answer:
        status_code = 200
        headers = {}

        def raise_for_status(self):
            return None

    def fake_get(url, params=None, timeout=None):
        seen["timeout"] = timeout
        return Answer()

    monkeypatch.setattr(client.session, "get", fake_get)
    monkeypatch.setattr(client, "_apply_rate_limit", lambda **_: None)

    client._get("x")

    assert seen["timeout"] == 7.0


@pytest.mark.skipif(not DOCS.exists(), reason="docs not shipped")
def test_the_docs_show_the_same_table():
    assert rate_policies.render_markdown() in DOCS.read_text(encoding="utf-8")
