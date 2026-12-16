# Data Sources

zotero-cli reads from your Zotero library and, for metadata lookups, and PDF discovery, from the public scholarly services below. **zotero-cli is an independent project. It is not affiliated with, sponsored by or endorsed by Zotero or the Corporation for Digital Scholarship, arXiv, or any provider listed here.**

Your use of each service is subject to that provider's terms. Read them before bulk or automated use; the links below are where each provider documents its API and usage terms.

## How zotero-cli identifies itself

Every request carries an honest User-Agent: `zotero-cli/<version> (+https://github.com/fchicout/zotero-cli)`. If you set `unpaywall_email` in your config, it's added as `mailto:<your address>`, which Crossref and OpenAlex use to place requests in their "polite pool". zotero-cli never sends a browser User-Agent, and never retries a refused request under a different identity. A `403` with an API key fails with a message saying the key was rejected.

A Semantic Scholar key is removed by Semantic Scholar when it has not been used for 60 days; a refused key (HTTP 403) is reported with that hint and the page where a new one is requested.

API keys you configure (Zotero, Semantic Scholar, CORE, NCBI, OpenAlex, ...) are sent only to the provider they belong to, and are stripped when a redirect leaves that provider's origin.

## Rate limits

When a provider answers `429 Too Many Requests`, the metadata clients wait what its `Retry-After` header asks (at most 30 seconds) and retry, at most twice. A provider that asks for a longer wait - a daily quota that resets at midnight - isn't waited out: the request fails at once and a warning names the provider. Requests are also paced to about three a second per provider.

**OpenAlex:** its [pricing page](https://help.openalex.org/access/pricing) says a free account gets an API key with a daily usage allowance (it resets at midnight UTC), and no longer mentions the `mailto` polite pool. It doesn't say whether unkeyed requests still work, so heavy enrichment or snowballing may hit the limit without a key. Set `openalex_api_key` in `config.toml` or the `OPENALEX_API_KEY` environment variable; it's sent as `api_key=` on every OpenAlex request and masked in logs.

### Request rates

**Pacing is shared by every process of one user on one machine.** Two processes of one program (two shell commands run at once, a server and a worker) would each keep their own clock and together break a provider's rule (arXiv: one request every three seconds across everything under your control). So what each host remembers is kept in small files under the per-user state directory (`throttle/`), under a file lock: when its next slot is free, until when it asked to be left alone, and which requests are in flight. `ZOTERO_CLI_SHARED_THROTTLE=0` keeps it per process instead (a read-only home, a test); a directory that cannot be used does the same.

- **A refusal is every caller's (Issue #828).** After an HTTP 429 (or a 502/503/504 that carries `Retry-After`) the host is left alone for what it asked, or for the *Cool-down* below when it gave no time and the request was not retried. Every caller sharing the state waits that out before its next request, spaced by the interval, instead of asking the provider again. A wait longer than 30 seconds (a daily allowance) is not waited out inside a command or a call: it raises `RateLimited` at once, with the time left in `retry_after`.
- **One at a time, where the host asks (Issue #828).** *In flight* is how many requests to the host may run at once (arXiv: one connection). A caller takes a place for the length of its request and gives it back; a place nobody gives back (a crashed process) expires.
- **An allowance is counted (Issue #829).** For a host whose day or month allowance is a published number (CORE: 3,000 requests a month; Unpaywall: 100,000 a day; marked "counted here" in the table), every request that is sent is counted in the shared state, for the UTC day or month it falls in; the count starts again by itself when the window ends. Once the count reaches the limit nothing more is sent: the call raises `QuotaExhausted` with `resets_at`, so a job can schedule its next try. One notice says so at 80%. When the provider itself says the allowance is spent (an HTTP 429 asking for a long wait), the count is set to the limit, so every caller stops, not only the one that was refused. The count is this machine's view of its own requests: other applications using the same key are not seen, and the provider's word wins.
- **Waiting is the default, and it says so.** A wait over five seconds is announced once: as a line on stderr in the CLI, as a `ThrottleWarning` for a program that uses the library. A program that would rather fail than wait can turn that into an exception with `warnings.simplefilter("error", ThrottleWarning)`, or give the call a deadline (`deadline`), which refuses a turn that does not fit it.
- **One file or one database (Issue #834).** By default each host's record is a small JSON file. `ZOTERO_CLI_THROTTLE_BACKEND=sqlite` keeps them in one SQLite database (`throttle.sqlite` in the same directory; `ZOTERO_CLI_THROTTLE_DB` chooses another path): every update is one transaction, so nothing is lost when several processes or threads update at once, and a process that dies in the middle leaves the record as it was. The files an earlier run left are taken in once, so a cool-down in progress is not forgotten. If the database cannot be opened, the files are used and a warning says so. In a measurement with one to eight worker processes each updating one host's record in turn, the database did about 30,000 updates a second for a single worker and the files about 1,000 (the database keeps one connection per thread open; the files take a lock and rewrite the file each time). The files remain the default.
- **Across machines or replicas**, a program supplies its own backend (a database row, Redis) with `HOST_THROTTLE.use_backend(...)`: an object with `transact(host, change)` shares everything above; one with only `reserve(host, interval) -> seconds to wait` still shares the slots, and keeps cooldowns and places per process.

Each client paces its requests to the host and uses the timeout below. The table is the one the code reads (`src/zotero_cli/core/utils/rate_policies.py`); a test keeps the two equal. Where the source says "project default", no per-second limit was found and the client keeps to about 3 requests a second. Pacing, cool-downs and places in flight are shared by the processes of one machine (see above).

<!-- rate-policies:begin -->
| Host | Seconds between requests | With an API key | Allowance | Timeout (s) | In flight | Cool-down (s) | Source |
| :--- | ---: | ---: | :--- | ---: | ---: | ---: | :--- |
| `api.archives-ouvertes.fr` | 0.34 |  |  | 10 |  | 30 | https://api.archives-ouvertes.fr/docs ; no limit per second found; the project default of about 3 requests/s |
| `api.core.ac.uk` | 0.34 |  | 3,000 requests a month with a free key (counted here) | 10 |  | 30 | https://core.ac.uk/services/api ; no limit per second found; the project default of about 3 requests/s |
| `api.crossref.org` | 0.34 |  |  | 10 |  | 30 | https://api.crossref.org/ ; no limit per second found; the project default of about 3 requests/s |
| `api.ies.ed.gov` | 0.34 |  |  | 10 |  | 30 | https://eric.ed.gov/?api ; no limit found; no limit per second found; the project default of about 3 requests/s |
| `api.openalex.org` | 0.34 |  | a daily usage allowance (resets at midnight UTC) | 10 |  | 30 | https://docs.openalex.org/ ; no limit per second found; the project default of about 3 requests/s |
| `api.semanticscholar.org` | 1.1 |  |  | 10 |  | 30 | https://api.semanticscholar.org/api-docs/ (1 request/s with a key) |
| `api.unpaywall.org` | 0.34 |  | 100,000 requests a day (counted here) | 10 |  | 30 | https://unpaywall.org/products/api ; no limit per second found; the project default of about 3 requests/s |
| `api.zbmath.org` | 0.34 |  |  | 10 |  | 30 | https://zbmath.org/static/api/ ; no limit found; no limit per second found; the project default of about 3 requests/s |
| `bdtd.ibict.br` | 0.34 |  |  | 10 |  | 30 | https://bdtd.ibict.br/ ; no limit per second found; the project default of about 3 requests/s |
| `buscador.lareferencia.info` | 0.34 |  |  | 10 |  | 30 | https://www.lareferencia.info/ ; no limit per second found; the project default of about 3 requests/s |
| `dblp.org` | 0.34 |  |  | 10 |  | 30 | https://dblp.org/faq/ ; no limit per second found; the project default of about 3 requests/s |
| `doaj.org` | 0.34 |  |  | 10 |  | 30 | https://doaj.org/api/ ; no limit per second found; the project default of about 3 requests/s |
| `eutils.ncbi.nlm.nih.gov` | 0.34 | 0.1 |  | 10 |  | 30 | https://www.ncbi.nlm.nih.gov/books/NBK25497/ (3 requests/s, 10 with a key) |
| `export.arxiv.org` | 3 |  |  | 10 | 1 | 300 | https://info.arxiv.org/help/api/tou.html (one request every 3 seconds, one connection at a time; after a 429 the block often lasts much longer than a minute) |
| `inspirehep.net` | 0.34 |  |  | 10 |  | 30 | https://inspirehep.net/help/knowledge-base/inspire-api-overview ; no limit per second found; the project default of about 3 requests/s |
| `oasisbr.ibict.br` | 0.34 |  |  | 10 |  | 30 | https://oasisbr.ibict.br/ ; no limit per second found; the project default of about 3 requests/s |
| `www.ebi.ac.uk` | 0.34 |  |  | 10 |  | 30 | https://europepmc.org/RestfulWebService ; no hard limit published; no limit per second found; the project default of about 3 requests/s |
| `www.ncbi.nlm.nih.gov` | 0.34 | 0.1 |  | 10 |  | 30 | https://www.ncbi.nlm.nih.gov/books/NBK25497/ (3 requests/s, 10 with a key) |
<!-- rate-policies:end -->

### Query dialects

Each source writes a question in its own query language. A `QuerySpec` (`terms`, `match` = `any` or `all`, `fields` = `title_and_abstract` or `anywhere`) says what is asked (or `groups`, an AND of OR-groups: Issue #823), and a provider's `build_query(spec)` returns its dialect, or raises `Unsupported` where the source cannot express it. A source that cannot limit a search to the title and abstract says "anywhere only"; the table shows `agile OR scrum` for each (a test keeps it equal to what the code builds).

<!-- query-dialects:begin -->
| Source | Limits to | `agile` or `scrum` |
| :--- | :--- | :--- |
| arXiv | title and abstract | `(ti:agile OR abs:agile) OR (ti:scrum OR abs:scrum)` |
| OpenAlex | title and abstract | `title_and_abstract.search:agile OR scrum` |
| PubMed | title and abstract | `agile[tiab] OR scrum[tiab]` |
| Europe PMC | title and abstract | `(TITLE:agile OR ABSTRACT:agile) OR (TITLE:scrum OR ABSTRACT:scrum)` |
| ERIC | title and abstract | `(title:agile OR description:agile) OR (title:scrum OR description:scrum)` |
| INSPIRE-HEP | title and abstract | `(t agile or ab agile) or (t scrum or ab scrum)` |
| zbMATH Open | title and abstract | `(ti:agile | ab:agile) | (ti:scrum | ab:scrum)` |
| CORE | anywhere only | `agile OR scrum` |
| DOAJ | title and abstract | `(bibjson.title:agile OR bibjson.abstract:agile) OR (bibjson.title:scrum OR bibjson.abstract:scrum)` |
| Semantic Scholar | anywhere only | `not supported (no OR operator)` |
| BDTD (VuFind) | anywhere only | `agile OR scrum` |
| OASIS.BR (VuFind) | anywhere only | `agile OR scrum` |
| La Referencia (VuFind) | anywhere only | `agile OR scrum` |
<!-- query-dialects:end -->

## Providers

What each source can do (lookup, search, count, first page) is in the matrix in [PROVIDERS.md](PROVIDERS.md).

| Provider | Used for | Endpoint | Terms / API documentation |
| :--- | :--- | :--- | :--- |
| Zotero Web API | Your library (every online command) | `api.zotero.org` | <https://www.zotero.org/support/dev/web_api/v3/start> |
| Crossref | DOI metadata, references | `api.crossref.org` | <https://www.crossref.org/documentation/retrieve-metadata/rest-api/> |
| Semantic Scholar | Metadata, PDFs | `api.semanticscholar.org` | <https://www.semanticscholar.org/product/api/license> |
| OpenAlex | Metadata, open-access PDFs (optional API key: `openalex_api_key`) | `api.openalex.org` | <https://docs.openalex.org/> |
| Unpaywall | Open-access PDF locations | `api.unpaywall.org` | <https://unpaywall.org/products/api> |
| arXiv | Metadata, PDFs | `export.arxiv.org`, `arxiv.org` | <https://info.arxiv.org/help/api/tou.html> |
| PubMed / NCBI E-utilities | Metadata, PMID/PMC conversion, search and count (ESearch) | `eutils.ncbi.nlm.nih.gov`, `www.ncbi.nlm.nih.gov` | <https://www.ncbi.nlm.nih.gov/books/NBK25497/> |
| Europe PMC | Search and count (also preprints: bioRxiv, medRxiv, SSRN) | `www.ebi.ac.uk/europepmc` | <https://europepmc.org/RestfulWebService> |
| CORE | Search | `api.core.ac.uk` | <https://core.ac.uk/terms> |
| DOAJ | Search | `doaj.org/api` | <https://doaj.org/api/> |
| DBLP | Metadata lookup | `dblp.org` | <https://dblp.org/faq/> |
| HAL | Metadata lookup | `api.archives-ouvertes.fr` | <https://api.archives-ouvertes.fr/docs> |
| INSPIRE-HEP | Search and count | `inspirehep.net` | <https://inspirehep.net/help/knowledge-base/terms-of-use> |
| zbMATH Open | Search and count | `api.zbmath.org` | <https://zbmath.org/> |
| ERIC | Search and count | `api.ies.ed.gov/eric` | <https://eric.ed.gov/> |
| BDTD (IBICT) | Brazilian theses and dissertations, search and count, PDFs from university repositories | `bdtd.ibict.br` | <https://bdtd.ibict.br/> |
| OASIS.BR (IBICT) | Brazilian open-access portal, search and count (VuFind) | `oasisbr.ibict.br` | <https://oasisbr.ibict.br/> |
| La Referencia | Latin-American repository network, search and count (VuFind) | `buscador.lareferencia.info` | <https://www.lareferencia.info/> |

## Attribution

- **Semantic Scholar:** metadata and PDF links used by `import` and `item hydrate` come from the Semantic Scholar API. Its API License Agreement asks that published materials using the data attribute it to Semantic Scholar.
- **Other providers:** follow the attribution and licence terms in each provider's documentation above.
