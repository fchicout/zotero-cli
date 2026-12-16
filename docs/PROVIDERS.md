# Providers: searching, counting and looking up papers

This page is the reference for the external bibliographic sources zotero-cli can ask: what each can do, how to ask, and exactly how a failure shows. It is written to be read by people and by LLM agents, so names, signatures and exit codes are exact. For endpoints, terms of use and request limits per host, see [DATA_SOURCES.md](DATA_SOURCES.md).

**Two ways in.**
- **The command line** uses sources for imports and lookups: `import arxiv`, `import doi`, `import bdtd --query`, `import semanticscholar --query`, `item hydrate`, `item pdf fetch`. See [commands/import.md](commands/import.md).
- **Python** (`from zotero_cli.infra.factory import GatewayFactory`) gives every source's client, with `search`, `count` and `search_page`, for programs that count or list papers without importing them. Everything below about `count`, `search_page`, `QuerySpec` and errors is the Python surface.

## What each source can do

Kept equal to the code by a test (`tests/unit/core/test_provider_docs.py`). "Lookup by identifier" means `get_paper_metadata(identifier)`.

<!-- provider-matrix:begin -->
| Source | Factory | Lookup by identifier | `search` | `count` | `search_page` | `build_query` limits to | years | languages |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- | :--- | :--- |
| arXiv | `GatewayFactory.get_arxiv_gateway()` | no | yes | yes | yes | title and abstract | yes (the submission date) | no |
| Semantic Scholar | `GatewayFactory.get_semantic_scholar_client()` | yes | yes | yes | yes | anywhere only | yes | no |
| OpenAlex | `GatewayFactory.get_openalex_client()` | yes | yes | yes | yes | title and abstract | yes | yes (detected from the text; works with none are left out) |
| PubMed | `GatewayFactory.get_pubmed_client()` | yes | yes | yes | yes | title and abstract | yes | yes |
| Europe PMC | `GatewayFactory.get_europepmc_client()` | yes | yes | yes | yes | title and abstract | yes | yes |
| CORE | `GatewayFactory.get_core_client()` | yes | yes | yes | yes | anywhere only | no | no |
| DOAJ | `GatewayFactory.get_doaj_client()` | yes | yes | yes | yes | title and abstract | yes | yes (the journal's language, not the article's) |
| ERIC | `GatewayFactory.get_eric_client()` | yes | yes | yes | yes | title and abstract | yes | yes |
| INSPIRE-HEP | `GatewayFactory.get_inspire_hep_client()` | yes | yes | yes | yes | title and abstract | yes | no |
| zbMATH Open | `GatewayFactory.get_zbmath_client()` | yes | yes | yes | yes | title and abstract | yes | yes |
| BDTD | `GatewayFactory.get_bdtd_client()` | yes | yes | yes | yes | anywhere only | yes | yes |
| OASIS.BR | `GatewayFactory.get_oasisbr_client()` | no | yes | yes | yes | anywhere only | yes | yes |
| La Referencia | `GatewayFactory.get_lareferencia_client()` | no | yes | yes | yes | anywhere only | yes | yes |
| DBLP | `GatewayFactory.get_dblp_client()` | yes | no | no | no | - | - | - |
| HAL | `GatewayFactory.get_hal_client()` | yes | no | no | no | - | - | - |
<!-- provider-matrix:end -->

A source with `search` and `count` also has `search_page` and `build_query`. A source that "limits to anywhere only" cannot restrict a search to the title and abstract: it searches whatever the service searches by default (for OpenAlex's plain search and for the VuFind repositories that includes the full text). DBLP and HAL are only looked up by identifier or title.

## Asking a question

```python
from zotero_cli.core.query_spec import QuerySpec
from zotero_cli.infra.factory import GatewayFactory

pubmed = GatewayFactory.get_pubmed_client()

# 1. Say what you ask, once. match is "any" or "all"; fields is "title_and_abstract" or "anywhere".
spec = QuerySpec(("agile", "scrum"), match="any", fields="title_and_abstract")

# 2. The source writes it in its own dialect (or raises Unsupported).
query = pubmed.build_query(spec)  # 'agile[tiab] OR scrum[tiab]'

# 3. Ask. All three raise on failure; none turns a failure into "no results".
total = pubmed.count(query)  # int: one request that asks for no records
total, first = pubmed.search_page(
    query, max_results=10
)  # (int, list[ResearchPaper]) from one request
papers = list(pubmed.search(query, max_results=50))  # an iterator of ResearchPaper, paged
```

- `QuerySpec` terms are plain words. A term with spaces is searched as a phrase. A term that contains query syntax (`"`, `()`, `[]`, `:`, `|`, `&`, `*` and similar) raises `UsageError`: it could not be told from the provider's own operators.
- `build_query(spec)` raises `Unsupported` (a `UsageError`, exit 2) when the source cannot express the question: for example Semantic Scholar's plain search has no OR operator, so it accepts one term; and a source whose `query_scopes` lacks `title_and_abstract` raises for that scope. `client.query_scopes` is a `frozenset` of the scopes a source supports.
- **An AND of OR-groups (Issue #823).** The usual shape of a literature-review query, `("security alert" OR "anomaly report") AND ("alert triage" OR "alert prioritisation") AND "security operations center"`, is `QuerySpec(groups=(("security alert", "anomaly report"), ("alert triage", "alert prioritisation"), ("security operations center",)))`: the terms of a group are alternatives, all the groups apply. One level only; give `groups` or `terms` (with `match`), not both. Every source with a boolean language keeps the grouping, with the field limit inside each term and the year and language limits applied to the whole expression. Semantic Scholar's plain search has no OR operator, so it raises `Unsupported` for any question of more than one term and never sends a looser one. `QuerySpec` is a library interface: the command line takes a source's own dialect string, and the MCP tools do not search the metadata sources.
- **Years and languages (Issue #799).** `QuerySpec(terms, year_from=2020, year_to=2024, languages=("en", "pt"))` also limits the publication years (inclusive; either end may be left open; four-digit years) and the languages (lower-case ISO 639-1 codes, any of them). Each source writes them its own way (`PUB_YEAR:[2020 TO 2024]` and `LANG:eng` at Europe PMC, `2020:2024[dp]` and `english[la]` at PubMed). A source that cannot apply a limit leaves it out and `provider.applied_limits(spec)` says which it applied (a subset of `{"years", "languages"}`), so a caller can show "this source was not limited by language". With `strict_limits=True` a limit the source cannot apply raises `Unsupported` instead. The `years` and `languages` columns below say which sources can; a note in brackets says where the limit means something narrower (the journal's language, the submission date). A language limit that holds a code the source has no word for is not applied at all.
- `search` and `count` also accept a raw string in the source's own dialect (the dialects are in [DATA_SOURCES.md](DATA_SOURCES.md#query-dialects)).
- `sort_by` and `sort_order` of `search` are honoured only where the source can sort (OpenAlex sorts by publication date for any `sort_by` other than `"relevance"`); elsewhere relevance order is used.
- `search_page` is one request, so it costs one unit of a rate limit or budget where `count` plus `search` costs two. arXiv allows one request every three seconds and OpenAlex charges per search.

## How a failure shows

A request that fails never returns `0` or an empty list: it raises. All of these are in `zotero_cli.core.exceptions` and are caught by the command line, which prints one `Error:` line and exits with the code.

| Exception | Exit | When | Attributes |
| :--- | :---: | :--- | :--- |
| `Unavailable` | 5 | the service or network failed (HTTP 4xx/5xx other than below, timeout, unreadable answer), or a deadline passed | message names the source and says what to do; after retries it adds "(after 3 attempts, 72 s)" |
| `RateLimited` (an `Unavailable`) | 5 | HTTP 429 that was not recovered by the retries | `retry_after`: seconds the provider asked to wait, or `None` |
| `QuotaExhausted` (a `RateLimited`) | 5 | an allowance for the day or month is spent: a `Retry-After` longer than 30 s, or OpenAlex's `daily_budget` answer | `resets_at`: a timezone-aware UTC `datetime`, or `None`; `retry_after` as above |
| `Unsupported` (a `UsageError`) | 2 | `build_query` cannot express the question | |
| `UsageError` | 2 | an empty `QuerySpec`, or a term with query syntax | |

A refused key (HTTP 401/403) is an `Unavailable` whose message says to check or remove the key. A lookup (`get_paper_metadata`) is different by design: "not found" is a result, so it returns `None` and logs at most one warning line per run (a refused key, or a rate limit); use `-v` for the traceback.

A job that must not retry too early reads the attributes:

```python
from zotero_cli.core.exceptions import QuotaExhausted, RateLimited

try:
    total = client.count(query)
except QuotaExhausted as error:
    schedule_next_try(error.resets_at)  # e.g. midnight UTC for OpenAlex
except RateLimited as error:
    time.sleep(error.retry_after or 5)
```

OpenAlex also reports its budget with every answer: `OpenAlexAPIClient.last_usage` is a `ProviderUsage(limit, remaining, unit="USD", resets_at)` (or `None` before the first answer), so a long job can stop before the 429.

## What the client does before it fails

- **Pacing.** Requests to a host are spaced by the interval in the rate-policy table ([DATA_SOURCES.md](DATA_SOURCES.md#request-rates)), for every process of one user on one machine (shared by default; `ZOTERO_CLI_SHARED_THROTTLE=0` keeps it per process). A refusal (HTTP 429, or a 502/503/504 with `Retry-After`) is remembered for the host, so the other callers wait it out too, and a host that allows one request at a time (arXiv) gets one. `ZOTERO_CLI_THROTTLE_BACKEND=sqlite` keeps that state in one SQLite database instead of one file per host. A program can pass its own backend with `HOST_THROTTLE.use_backend(...)` (`zotero_cli.core.utils.host_throttle`).
- **Connection errors, timeouts and HTTP 502/503/504** are tried up to three times, waiting 2 s and then 4 s. Other 5xx are not retried.
- **HTTP 429** is waited out at most twice, never more than 30 s each time, then raises `RateLimited` (or `QuotaExhausted` for a longer wait).
- **Timeout** per request comes from the same table (10 s by default).
- **Deadline.** By default a call has no total limit. Set `client.deadline = 8.0` (seconds, waits and retries included) or `BaseAPIClient.default_deadline = 8.0` for every client: the call raises `Unavailable` rather than pass it, no request outlasts what is left, and a `Retry-After` that would pass it is not waited for.

## Semantic Scholar keys

`semantic_scholar_api_key` (or `SEMANTIC_SCHOLAR_API_KEY`) raises the rate limit; without a key requests share a throttled pool and often get 429.

- **A key lapses.** Semantic Scholar removes a key that has not been used for 60 days. Its signature is HTTP 403 on every request; zotero-cli's error says so and where to request a new one (`https://www.semanticscholar.org/product/api#api-key-form`). Using the key now and then keeps it alive.
- **403 versus 429.** 403 means the key is refused (replace it). 429 means the rate limit: about one request a second with a key; wait and retry.
- `zotero-cli system check` probes the key. `zotero-cli import semanticscholar --query "..." --collection NAME` imports search results.

## Adding a source

1. Subclass `PagedSearchClient` (`infra/paged_search.py`) and give it a base URL, `provider_name`, and the five hooks `_page_request`, `_total`, `_records`, `_map_to_research_paper` and `build_query` (with `query_scopes`). `search`, `count` and `search_page` come with it, with typed failures. A source that is not page-and-total shaped (PubMed's two-step search then fetch) implements the same methods itself.
2. Add its host to `core/utils/rate_policies.py` with the provider's published limit and a link (a test fails for a client whose host has no entry), then run the docs generator so the tables in `DATA_SOURCES.md` match.
3. Add a `GatewayFactory.get_<name>_client()` in `infra/metadata_client_factory.py` (and the one-line facade in `infra/factory.py`). Register it in the metadata aggregator only if it is a free, always-on lookup source.
4. Add it to `SOURCES` in `tests/unit/core/test_provider_docs.py`, to the contract test `tests/unit/infra/test_search_provider_contract.py` and to `PROVIDERS` in `tests/unit/core/test_query_dialects.py`; tests fake the service (no network in `tests/unit`).
5. Add a CHANGELOG entry and the row in the sources table.
