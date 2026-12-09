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

## Providers

| Provider | Used for | Endpoint | Terms / API documentation |
| :--- | :--- | :--- | :--- |
| Zotero Web API | Your library (every online command) | `api.zotero.org` | <https://www.zotero.org/support/dev/web_api/v3/start> |
| Crossref | DOI metadata, references | `api.crossref.org` | <https://www.crossref.org/documentation/retrieve-metadata/rest-api/> |
| Semantic Scholar | Metadata, PDFs | `api.semanticscholar.org` | <https://www.semanticscholar.org/product/api/license> |
| OpenAlex | Metadata, open-access PDFs (optional API key: `openalex_api_key`) | `api.openalex.org` | <https://docs.openalex.org/> |
| Unpaywall | Open-access PDF locations | `api.unpaywall.org` | <https://unpaywall.org/products/api> |
| arXiv | Metadata, PDFs | `export.arxiv.org`, `arxiv.org` | <https://info.arxiv.org/help/api/tou.html> |
| PubMed / NCBI E-utilities | Metadata, PMID/PMC conversion | `eutils.ncbi.nlm.nih.gov`, `www.ncbi.nlm.nih.gov` | <https://www.ncbi.nlm.nih.gov/books/NBK25497/> |
| CORE | Search | `api.core.ac.uk` | <https://core.ac.uk/terms> |
| DOAJ | Search | `doaj.org/api` | <https://doaj.org/api/> |
| DBLP | Search | `dblp.org` | <https://dblp.org/faq/> |
| HAL | Search | `api.archives-ouvertes.fr` | <https://api.archives-ouvertes.fr/docs> |
| INSPIRE-HEP | Search | `inspirehep.net` | <https://inspirehep.net/help/knowledge-base/terms-of-use> |
| zbMATH Open | Search | `api.zbmath.org` | <https://zbmath.org/> |
| ERIC | Search | `api.ies.ed.gov/eric` | <https://eric.ed.gov/> |
| BDTD (IBICT) | Brazilian theses and dissertations, PDFs from university repositories | `bdtd.ibict.br` | <https://bdtd.ibict.br/> |

## Attribution

- **Semantic Scholar:** metadata and PDF links used by `import` and `item hydrate` come from the Semantic Scholar API. Its API License Agreement asks that published materials using the data attribute it to Semantic Scholar.
- **Other providers:** follow the attribution and licence terms in each provider's documentation above.
