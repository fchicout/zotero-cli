# Command: `tag`

Manage the tag taxonomy across the library.

## Verbs

### `list`
List all unique tags present in the library.

**Usage:**
```bash
zotero-cli tag list [--format table|json|csv|ndjson|keys]
```

---

### `add`
Add one or more tags to a specific item.

**Usage:**
```bash
zotero-cli tag add --key "ITEMKEY" --tags "tag1, tag2"
```

---

### `purge`
Remove every tag from every item in a collection. The items themselves are not changed otherwise. Previews by default.

**Usage:**
```bash
zotero-cli tag purge --collection "Imported"             # preview
zotero-cli tag purge --collection "Imported" --execute   # apply
```

To remove only some tags use `tag remove`; to rename one use `tag rename`.

---

### `remove`
Remove exactly the named tags (case sensitive) from one item or from the items of a collection. The item's other tags are kept, automatic tags included.

**Usage:**
```bash
zotero-cli tag remove --key "ITEMKEY" --tags "rev:MB:exclude"          # applies at once, idempotent
zotero-cli tag remove --collection "Phase1" --tags "to-check"           # preview
zotero-cli tag remove --collection "Phase1" --tags "to-check" --execute # apply
```

`--strict` exits 1 when a tag was not on the item. `--format json` prints what changed. Library: `TagService.remove_tags` / `remove_tags_from_collection`.

---

### `rename`
Rename a tag on every item that has it, in the library or in one collection (`--collection`). An item that already has the new tag just loses the old one. Previews unless `--execute`.

**Usage:**
```bash
zotero-cli tag rename --from "eBPF" --to "criterion:eBPF" --collection "Phase1" --execute
```

Library: `TagService.rename_tags`. Neither command is offered over MCP (they rewrite data across items).
