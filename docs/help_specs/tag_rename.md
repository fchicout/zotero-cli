# DOC-SPEC: tag rename

## 1. Classification
- **Level:** 🟡 MODIFICATION (previews unless `--execute`)
- **Target Audience:** Researcher / Librarian

## 2. Logic Flow (Visual Synthesis)
```mermaid
graph TD
    A["tag rename --from A --to B"] --> B["Find items with A (library or --collection)"]
    B --> C["Per item: replace A by B, or just drop A if it already has B"]
    C --> D{"--execute?"}
    D -- "No" --> E["DRY RUN: how many items"]
    D -- "Yes" --> F["Write each item"]
```

## 3. Synopsis
Renames a tag on every item that has it.

## 4. Description (Instructional Architecture)
Merges never duplicate: an item that already has the new name just loses the old one. Every tag keeps its type (an automatic tag stays automatic). Without `--collection` it works across the whole library.

## 5. Parameter Matrix
| Flag / Parameter | Type | Description | Ergonomic Note |
| :--- | :--- | :--- | :--- |
| `--from` | String | The tag to rename. | Required. |
| `--to` | String | The new name. | Required; must differ. |
| `--collection` | String | Only this collection's items. | Optional. |
| `--execute` | Boolean | Actually rename. | Without it, a preview. |

## 6. Scenario-Based Examples (Cognitive Anchors)
### Scenario: Keyword to coded criterion
**Action:** `zotero-cli tag rename --from "eBPF" --to "criterion:eBPF" --collection "Phase1" --execute`
**Result:** Renamed on every matching item of the collection.

## 7. Cognitive Safeguards
- **Common Failure Modes:** the item changed meanwhile (exit 6, nothing further changed).
- **Safety Tips:** preview first; without `--collection` the whole library is changed.
