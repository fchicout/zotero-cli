# DOC-SPEC: import semanticscholar

## 1. Classification
- **Level:** 🟡 MODIFICATION (Remote Metadata Import)
- **Target Audience:** Researchers / Librarians

## 2. Logic Flow (Visual Synthesis)
```mermaid
graph TD
    A["Start Import Semantic Scholar"] --> B["Search Semantic Scholar for the query"]
    B --> C{"Request succeeded?"}
    C -- "No (403 key refused, 429 rate limit, network)" --> D["End: error with what to do, nothing imported"]
    C -- "Yes" --> E["Take up to --limit results"]
    E --> F["Create a Zotero item for each in the collection"]
    F --> G["End: Imported N items"]
```

## 3. Synopsis
Bulk-imports the results of a Semantic Scholar free-text search into a specified Zotero collection.

## 4. Description (Instructional Architecture)
The `import semanticscholar` command runs the `--query` against Semantic Scholar's paper search, using the configured `semantic_scholar_api_key` (or `SEMANTIC_SCHOLAR_API_KEY`) when one is set, and imports up to `--limit` results. The plain search has no OR operator, so the query is free text. A refused key (HTTP 403) or a rate limit (HTTP 429) stops the command with a message that says what to do and exits 5; it never imports "no results" for a failed request. Search results carry no PDF; run `item pdf fetch` afterward.

## 5. Parameter Matrix
| Flag / Parameter | Type | Description | Ergonomic Note |
| :--- | :--- | :--- | :--- |
| `--query` | String | Free-text search query | Required. |
| `--limit` | Integer | Max results to import | Optional. Default: 20. |
| `--collection` | String | Target collection name or key | Required. |
| `--details` | Boolean | Show detailed import logs | Optional. Default: False. |

## 6. Scenario-Based Examples (Cognitive Anchors)
### Scenario: Harvesting the papers on a topic
**Problem:** A researcher wants the first 20 Semantic Scholar results for "agile scrum".
**Action:** `zotero-cli import semanticscholar --query "agile scrum" --collection "Agile" --limit 20`
**Result:** Up to 20 matching papers are created in the "Agile" collection.

### Scenario: The API key is refused
**Problem:** The configured key has expired.
**Action:** `zotero-cli import semanticscholar --query "agile" --collection "Agile"`
**Result:** The command exits 5 with "Semantic Scholar refused the request (HTTP 403) ... Check the API key for this provider, or remove it." Nothing is imported.

## 7. Cognitive Safeguards
- **Common Failure Modes:** A refused API key (HTTP 403) or a rate limit (HTTP 429) stops the command with a message that says what to do (exit 5), and nothing is imported. The anonymous pool is shared and is often rate limited: configure a key.
- **Safety Tips:** Check that the target collection exists. Follow up with `item pdf fetch` to attach PDFs, since search results carry none.
