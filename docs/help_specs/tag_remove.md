# DOC-SPEC: tag remove

## 1. Classification
- **Level:** 🟡 MODIFICATION (an item is applied at once; a collection previews unless `--execute`)
- **Target Audience:** Researcher / Librarian

## 2. Logic Flow (Visual Synthesis)
```mermaid
graph TD
    A["tag remove"] --> B{"--key or --collection?"}
    B -- "--key" --> C["Fetch the item"]
    C --> D["Drop only the named tags, keep the others and their type"]
    D --> E["Write once; report removed / not present / kept"]
    B -- "--collection" --> F["Scan the collection's items"]
    F --> G{"--execute?"}
    G -- "No" --> H["DRY RUN: how many items would change"]
    G -- "Yes" --> I["Write each changed item"]
```

## 3. Synopsis
Removes specific tags from one item or from the items of a collection, leaving every other tag as it was.

## 4. Description (Instructional Architecture)
`tag remove` fills the gap between `tag add` and `tag purge`. Tag names are matched exactly (case sensitive). An item's other tags keep their type, so automatic tags stay automatic. Removing a tag the item does not have is reported and is not an error, so the command can be repeated; `--strict` turns it into exit 1. If Zotero refuses a write (the item changed meanwhile) the command stops with exit 6 and changes nothing further.

## 5. Parameter Matrix
| Flag / Parameter | Type | Description | Ergonomic Note |
| :--- | :--- | :--- | :--- |
| `--key` | String | The item to change. | One of `--key` / `--collection`. |
| `--collection` | String | Name or key; every item with one of the tags. | Previews unless `--execute`. |
| `--tags` | List | Comma separated tags to remove. | Required. |
| `--strict` | Boolean | Exit 1 if a tag was not there. | Optional. |
| `--execute` | Boolean | Apply a `--collection` removal. | Optional. |
| `--format` | `table`, `json` | Output format. | Default `table`. |

## 6. Scenario-Based Examples (Cognitive Anchors)
### Scenario: A reviewer changes a decision
**Problem:** The item has `rev:MB:exclude` and `rev:FC:include`; only the first is wrong.
**Action:** `zotero-cli tag remove --key ABCD1234 --tags "rev:MB:exclude"`
**Result:** Removed 1 tag; the other is kept.

## 7. Cognitive Safeguards
- **Common Failure Modes:** unknown item key (exit 3); item changed meanwhile (exit 6); `--offline` cannot write.
- **Safety Tips:** preview a collection removal first. To clear every tag of a collection use `tag purge`.
