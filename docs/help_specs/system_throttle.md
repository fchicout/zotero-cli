# DOC-SPEC: system throttle

## 1. Classification
- **Level:** 🟢 READ-ONLY (Diagnostics)
- **Target Audience:** Advanced User / Developer embedding zotero-cli

## 2. Logic Flow (Visual Synthesis)
```mermaid
graph TD
    A["Start Throttle Status"] --> B["Read the shared throttle state of this user"]
    B --> C["For each source: cool-down, requests in flight, counted allowance"]
    C --> D{"--all?"}
    D -- "no" --> E["Keep only the sources where something is going on"]
    D -- "yes" --> F["Keep every source"]
    E --> G["End: Table or data printed"]
    F --> G
```

## 3. Synopsis
Shows where each search source stands with the request throttle that every zotero-cli process of this user on this machine shares: whether it asked to be left alone and for how long, how many requests are in flight, and how much of a counted day or month allowance is used.

## 4. Description (Instructional Architecture)
Search sources have limits (arXiv asks for one request at a time and a pause after a refusal; CORE allows a few thousand requests a month). zotero-cli keeps those limits for everything that runs on the machine, so a long job and a second command do not add up to a ban. This command shows that shared state; it changes nothing and sends nothing.

By default only the sources where something is going on are listed. `--all` lists every source, with its pace. An empty state prints a line saying nothing is held back. With `ZOTERO_CLI_SHARED_THROTTLE=0` the state is per process and this command always sees it empty.

The same data is the library call `zotero_cli.core.utils.throttle_status.throttle_status()` and the read-only MCP tool `throttle_status`, so a program can check before it starts a job.

## 5. Parameter Matrix
| Flag / Parameter | Type | Description | Ergonomic Note |
| :--- | :--- | :--- | :--- |
| `--all` | Flag | List every source, not only those with something going on | Use it to see the pace of each source |
| `--format` | table, json, csv, ndjson, keys | Output format | `ndjson` is one source per line, for scripts |

## 6. Scenario-Based Examples (Cognitive Anchors)
### Scenario: Checking before a big search job
**Problem:** A script is about to query arXiv for hundreds of questions and I want to know whether another job has just been refused.
**Action:** `zotero-cli system throttle --format ndjson`
**Result:** A line for `export.arxiv.org` with `cooling_down_for` of 240 means it asked to be left alone for four more minutes; the script waits (or the next request waits for it).

## 7. Cognitive Safeguards
- **Common Failure Modes:** Expecting the allowance count to include requests made by other applications with the same key; it is this machine's own view of its requests.
- **Safety Tips:** The count restarts by itself when the day or month ends (UTC).
