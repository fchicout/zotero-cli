import argparse
from typing import Any

from zotero_cli.cli.base import BaseCommand, CommandRegistry
from zotero_cli.cli.flags import LIST_FORMATS, add_format_flag, user_flag
from zotero_cli.core.exceptions import NotFound, UsageError, ZoteroCliError
from zotero_cli.core.utils.terminal_safety import SafeConsole as Console
from zotero_cli.core.utils.terminal_safety import safe_markup

console = Console()


def _add_remove_verb(sub: Any) -> None:
    remove_p = sub.add_parser(
        "remove",
        help="Remove specific tags from an item or a collection's items",
        description="Removes exactly the named tags (case sensitive) and keeps the item's other tags, including automatic ones. With --key it applies at once and is idempotent; with --collection it previews unless --execute is given.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: A reviewer changes a screening decision
Problem: The item has rev:MB:exclude and rev:FC:include; only the first is wrong.
Action:  zotero-cli tag remove --key ABCD1234 --tags "rev:MB:exclude"
Result:  Removed 1 tag from ABCD1234: rev:MB:exclude. The other tags are kept.

Scenario: Clearing a working tag across a phase
Action:  zotero-cli tag remove --collection "Phase1_Screening" --tags "to-check"            (preview)
         zotero-cli tag remove --collection "Phase1_Screening" --tags "to-check" --execute
Result:  DRY RUN: Would remove 'to-check' from 7 of 42 items. (then it does)

Notes
-----
• A tag the item does not have is reported and the command still succeeds, since the item ends as asked; --strict exits 1 instead.
• Common Failure Modes: an unknown item key (exit 3); the item changed meanwhile (exit 6, nothing further is changed); --offline refuses to write.
• To remove every tag of a collection use `tag purge`; to rename a tag use `tag rename`.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/tag_remove.md
""",
    )
    scope = remove_p.add_mutually_exclusive_group(required=True)
    scope.add_argument("--key", help="Item key")
    scope.add_argument("--collection", help="Collection name or key (previews unless --execute)")
    remove_p.add_argument("--tags", required=True, help="Comma-separated tags to remove")
    remove_p.add_argument("--strict", action="store_true", help="Exit 1 if a tag was not there")
    remove_p.add_argument("--execute", action="store_true", help="Apply a --collection removal")
    add_format_flag(remove_p, ("table", "json"))


def _add_rename_verb(sub: Any) -> None:
    rename_p = sub.add_parser(
        "rename",
        help="Rename a tag (merging into an existing one)",
        description="Renames a tag on every item that has it, in the whole library or in one collection. An item that already has the new tag just loses the old one. Previews unless --execute is given.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples
--------
Scenario: Turning a keyword into a coded criterion
Action:  zotero-cli tag rename --from "eBPF" --to "criterion:eBPF" --collection "Phase1" --execute
Result:  Renamed 'eBPF' to 'criterion:eBPF' on 12 items.

Notes
-----
• Without --collection it renames across the library. Every tag keeps its type (an automatic tag stays automatic).

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/tag_rename.md
""",
    )
    rename_p.add_argument("--from", dest="old", required=True, help="The tag to rename")
    rename_p.add_argument("--to", dest="new", required=True, help="Its new name")
    rename_p.add_argument("--collection", help="Only the items of this collection")
    rename_p.add_argument("--execute", action="store_true", help="Actually rename")


@CommandRegistry.register
class TagCommand(BaseCommand):
    name = "tag"
    help = "Manage Zotero tags"

    def register_args(self, parser: argparse.ArgumentParser) -> None:
        sub = parser.add_subparsers(dest="verb", required=True)

        # List
        tag_list_p = sub.add_parser(
            "list",
            help="List all unique tags",
            description="Displays an alphabetical list of all unique tags used across your Zotero library, including usage counts.",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""
Examples
--------
Scenario: Auditing library categories
Problem: I want to know which research topics I have the most papers on, based on my tagging system.
Action:  zotero-cli tag list
Result:  The CLI displays all tags, and I can see counts for each.

Scenario: Getting the tags for a script
Action:  zotero-cli tag list --format json
Result:  A JSON list of {tag} objects on stdout.

Notes
-----
• Common Failure Modes: Attempting to run on a library with thousands of unique tags, which may result in long terminal output.
• Safety Tips: Use this list to identify tags that should be merged using the Zotero desktop client.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/tag_list.md
""",
        )
        add_format_flag(
            tag_list_p,
            choices=LIST_FORMATS,
            help="Output format: table (default), or json/csv/ndjson for scripts; keys prints the tag names, one per line",
        )

        # Add
        add_p = sub.add_parser(
            "add",
            help="Add tags to an item",
            description="Appends one or more new tags to a specific research item in your Zotero library.",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""
Examples
--------
Scenario: Categorizing a paper for a specific project
Problem: I've just finished reading a paper (Key: READ_123) and I want to tag it with "SLR_2024" and "Must_Cite."
Action:  zotero-cli tag add --key "READ_123" --tags "SLR_2024,Must_Cite"
Result:  The paper now includes both tags in Zotero.

Notes
-----
• Common Failure Modes: Attempting to add tags to an item key that does not exist.
• Safety Tips: Use quotes around your tags if they contain spaces.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/tag_add.md
""",
        )
        add_p.add_argument("--key", required=True, help="Item Key")
        add_p.add_argument("--tags", required=True, help="Comma-separated tags")

        # Purge
        purge_p = sub.add_parser(
            "purge",
            help="Remove all tags from a collection (see `tag remove` for specific tags)",
            description="Removes all tags from every item within a specific collection.",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""
Examples
--------
Scenario: Resetting tags for a new project phase
Problem: I've imported a collection that came with messy tags and I want to start fresh with my own codes.
Action:  zotero-cli tag purge --collection "NEW_01" --execute
Result:  All items in the collection are now tag-free.

Notes
-----
• Common Failure Modes: Attempting to purge tags from a folder that doesn't exist.
• Safety Tips: ALWAYS run without --execute first to ensure you are not accidentally clearing tags from a larger set.

Documentation: https://github.com/fchicout/zotero-cli/tree/main/docs/help_specs/tag_purge.md
""",
        )
        purge_p.add_argument("--collection", required=True, help="Collection name or key")
        purge_p.add_argument("--execute", action="store_true", help="Actually perform deletions")

        _add_remove_verb(sub)
        _add_rename_verb(sub)

    def execute(self, args: argparse.Namespace) -> None:
        from zotero_cli.infra.factory import GatewayFactory

        gateway = GatewayFactory.get_zotero_gateway(force_user=user_flag(args))
        service = GatewayFactory.get_tag_service(force_user=user_flag(args))

        if args.verb == "list":
            tags = gateway.get_tags()
            fmt = getattr(args, "format", "table")
            if fmt != "table":
                from zotero_cli.cli.presenters import records

                records.render_data(
                    [{"tag": t} for t in sorted(tags)], [records.Column("tag", "Tag")], fmt
                )
                return
            for t in sorted(tags):
                print(t)
        elif args.verb == "add":
            tags = [t.strip() for t in args.tags.split(",")]
            item = gateway.get_item(args.key)
            if item and service.add_tags_to_item(args.key, item, tags):
                print(f"Added tags to {args.key}")
            else:
                print(f"Failed to add tags to {args.key}")
        elif args.verb == "remove":
            self._remove(gateway, service, args)
        elif args.verb == "rename":
            self._rename(service, args)
        elif args.verb == "purge":
            purge_service = GatewayFactory.get_purge_service(force_user=user_flag(args))
            dry_run = not args.execute
            stats = purge_service.purge_tags_from_collection(args.collection, dry_run=dry_run)
            count = stats["deleted"] if not dry_run else stats["skipped"]

            if count >= 0:
                if dry_run:
                    console.print(f"[yellow]DRY RUN:[/yellow] Would purge {count} tags.")
                else:
                    print(f"Purged {count} tags.")
            else:
                print("Failed to purge tags.")

    @staticmethod
    def _names(raw: str) -> list:
        names = list(dict.fromkeys(t.strip() for t in raw.split(",") if t.strip()))
        if not names:
            raise UsageError("Give at least one tag.")
        return names

    def _remove(self, gateway: Any, service: Any, args: argparse.Namespace) -> None:
        import json

        tags = self._names(args.tags)
        as_json = args.format == "json"
        if args.key:
            item = gateway.get_item(args.key)
            if item is None:
                raise NotFound(f"Item {args.key} not found.")
            change = service.remove_tags(item, tags)
            if as_json:
                print(json.dumps(change.to_dict(), indent=2, ensure_ascii=False))
            else:
                self._print_item_change(change)
            if args.strict and change.not_present:
                raise ZoteroCliError(f"Not on {args.key}: {', '.join(change.not_present)}.")
            return
        result = service.remove_tags_from_collection(args.collection, tags, execute=args.execute)
        changed, total = len(result.changes), result.total_items
        if as_json:
            print(
                json.dumps(
                    {
                        "collection": args.collection,
                        "tags": tags,
                        "total_items": total,
                        "items_changed": changed,
                        "applied": args.execute,
                        "changes": [c.to_dict() for c in result.changes],
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return
        named = ", ".join(f"'{t}'" for t in tags)
        phrase = f"{named} from {changed} of {total} items"
        if args.execute:
            print(f"Removed {phrase}.")
        else:
            console.print(f"[yellow]DRY RUN:[/yellow] Would remove {safe_markup(phrase)}.")

    @staticmethod
    def _print_item_change(change: Any) -> None:
        noun = "tag" if len(change.removed) == 1 else "tags"
        if change.removed:
            print(
                f"Removed {len(change.removed)} {noun} from {change.key}: {', '.join(change.removed)}"
            )
        else:
            print(f"{change.key} has none of those tags; nothing to remove.")
        if change.not_present and change.removed:
            print(f"Not on the item: {', '.join(change.not_present)}")
        kept = "tag" if len(change.remaining) == 1 else "tags"
        print(f"Kept {len(change.remaining)} {kept}: {', '.join(change.remaining) or '-'}")

    def _rename(self, service: Any, args: argparse.Namespace) -> None:
        if args.old == args.new:
            raise UsageError("The new name is the same as the old one.")
        changes = service.rename_tags(args.old, args.new, args.collection, execute=args.execute)
        scope = f" in '{args.collection}'" if args.collection else ""
        phrase = f"'{args.old}' to '{args.new}' on {len(changes)} items{scope}"
        if args.execute:
            print(f"Renamed {phrase}.")
        else:
            console.print(f"[yellow]DRY RUN:[/yellow] Would rename {safe_markup(phrase)}.")
