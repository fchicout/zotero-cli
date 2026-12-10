"""Issue #782: docs/PROVIDERS.md says what each source can do, and a test keeps it true."""

from pathlib import Path

import pytest

from zotero_cli.core.interfaces import MetadataProvider
from zotero_cli.core.query_spec import FIELDS_TITLE_ABSTRACT
from zotero_cli.infra.factory import GatewayFactory

ROOT = Path(__file__).resolve().parents[3]
PROVIDERS_DOC = ROOT / "docs" / "PROVIDERS.md"
LLMS_TXT = ROOT / "llms.txt"
BEGIN, END = "<!-- provider-matrix:begin -->", "<!-- provider-matrix:end -->"

# (label, the GatewayFactory method that returns it). Each source added to the project goes here.
SOURCES = [
    ("arXiv", "get_arxiv_gateway"),
    ("Semantic Scholar", "get_semantic_scholar_client"),
    ("OpenAlex", "get_openalex_client"),
    ("PubMed", "get_pubmed_client"),
    ("Europe PMC", "get_europepmc_client"),
    ("CORE", "get_core_client"),
    ("DOAJ", "get_doaj_client"),
    ("ERIC", "get_eric_client"),
    ("INSPIRE-HEP", "get_inspire_hep_client"),
    ("zbMATH Open", "get_zbmath_client"),
    ("BDTD", "get_bdtd_client"),
    ("OASIS.BR", "get_oasisbr_client"),
    ("La Referencia", "get_lareferencia_client"),
    ("DBLP", "get_dblp_client"),
    ("HAL", "get_hal_client"),
]


def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


def _limit(client: object, name: str) -> str:
    """Whether `build_query` can limit by `name` ("years" or "languages"), with the caveat when the
    limit holds only in a narrower sense (Issue #799)."""
    if not hasattr(client, "build_query"):
        return "-"
    if name not in getattr(client, "supported_limits", frozenset()):
        return "no"
    note = getattr(client, "limit_notes", {}).get(name)
    return f"yes ({note})" if note else "yes"


def _row(label: str, getter: str) -> str:
    client = getattr(GatewayFactory, getter)()
    scopes: frozenset = getattr(client, "query_scopes", frozenset())
    limit = "title and abstract" if FIELDS_TITLE_ABSTRACT in scopes else "anywhere only"
    if not scopes:
        limit = "-"
    return (
        f"| {label} | `GatewayFactory.{getter}()` | {_yes(isinstance(client, MetadataProvider))} "
        f"| {_yes(hasattr(client, 'search'))} | {_yes(hasattr(client, 'count'))} "
        f"| {_yes(hasattr(client, 'search_page'))} | {limit} "
        f"| {_limit(client, 'years')} | {_limit(client, 'languages')} |"
    )


def _table() -> str:
    lines = [
        "| Source | Factory | Lookup by identifier | `search` | `count` | `search_page` | `build_query` limits to | years | languages |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- | :--- |",
    ]
    lines += [_row(label, getter) for label, getter in SOURCES]
    return "\n".join(lines)


def test_the_matrix_in_the_docs_is_what_the_code_reports():
    text = PROVIDERS_DOC.read_text(encoding="utf-8")

    assert BEGIN in text
    assert END in text
    assert text.split(BEGIN)[1].split(END)[0].strip() == _table()


def test_every_factory_client_is_in_the_matrix():
    getters = {
        name
        for name in dir(GatewayFactory)
        if name.startswith("get_") and (name.endswith("_client") or name == "get_arxiv_gateway")
    }

    assert getters == {getter for _, getter in SOURCES}


def test_the_search_capable_sources_all_have_a_dialect_and_a_page():
    for label, getter in SOURCES:
        client = getattr(GatewayFactory, getter)()
        if hasattr(client, "search") and hasattr(client, "count"):
            assert hasattr(client, "search_page"), label
            assert hasattr(client, "build_query"), label


@pytest.mark.skipif(not LLMS_TXT.exists(), reason="llms.txt is not shipped")
def test_the_links_in_llms_txt_resolve():
    import re

    missing = [
        target
        for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", LLMS_TXT.read_text(encoding="utf-8"))
        if not target.startswith("http") and not (ROOT / target).exists()
    ]

    assert missing == []
