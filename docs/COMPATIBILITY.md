# Versioning and Compatibility

zotero-cli follows [Semantic Versioning 2.0](https://semver.org/) from **3.0.0** on. This page says what that covers: which parts of the program you can build scripts, agents and pipelines on, and what counts as a breaking change.

In short: a **major** release (4.0.0) may break the public surface below, a **minor** release (3.1.0) only adds to it, and a **patch** release (3.0.1) only fixes bugs.

## The public surface

A change to any of these is a breaking change and waits for the next major release:

| Area | What is covered |
| :--- | :--- |
| Commands and options | Command, verb and flag names, and what arguments they take. |
| Safety defaults | Whether a command writes or only previews by default. A command that previews until `--execute` keeps doing so. |
| Machine-readable output | Field names and value types in `--format json` and `--format csv` output, and in JSON reports. New fields may appear in a minor release; consumers should ignore fields they don't know. |
| MCP tools | The names of the MCP tools, their arguments and the shape of what they return (`zotero-cli mcp serve`), and which of them need `--allow-write`. A write tool keeps previewing until `execute=true`; no tool that deletes for good is ever added without a major release. New optional arguments and new tools may appear in a minor release. |
| Library entry points | The `library` entry point of each command in [INTERFACES.md](INTERFACES.md) (also `library` in `zotero-cli schema`). New optional parameters may appear in a minor release. |
| Configuration | `config.toml` keys, and the `ZOTERO_*` and provider environment variables. |
| Files written to disk | `.zaf` backup archives (manifest `format: zaf`, `version` 1.2) and the background job database (`jobs.sqlite`). |

### Formats that carry a version

- **Readers keep accepting every older version.** A 4.x release reads `.zaf` archives written by any earlier version, forever.
- **A new minor format version only adds fields.** Readers ignore fields they don't know.
- **An unknown major format version is refused** with a clear error, never silently misread. The command stops with a message asking you to upgrade, and the file is left unchanged (#455).
- `jobs.sqlite` only migrates forward, with additive changes.

## Not covered

These can change in any release:

- Table layouts, colours, progress bars and other human-oriented output (use `--format json` or `csv` in scripts).
- The wording of messages, warnings and errors.
- The log file's format and location.
- Importing `zotero_cli` modules from Python, except the names listed under [Python API for consumers](#python-api-for-consumers). Otherwise only the command line is a public interface.
- **Exit codes**, until [#368](https://github.com/fchicout/zotero-cli/issues/368) makes them consistent. Today some failures still exit with status 0. Once #368 is fixed, exit codes join the public surface in a minor release.

## Deprecation

Before something public is removed or changed incompatibly:

1. It keeps working for **at least one minor release** and prints a deprecation warning to stderr naming the replacement (for example, `item delete` without `--execute` warns and points to `--execute`).
2. The CHANGELOG lists it under **Deprecated** in the release that starts the warning.
3. It is removed or changed only in the **next major release**, listed under **Removed** or **Changed** with a one-line migration.

## Release order

Work ships in trains, one version class at a time:

1. **Patch releases first.** While patch-class fixes remain for the current `x.y` (bugs, performance, anything that changes no public surface), they ship as `x.y.1`, `x.y.2`, …, grouped by theme.
2. **Then the next minor.** `x.(y+1).0` opens only when no patch work is left for `x.y`. It carries additions and deprecation warnings, then returns to patch releases.
3. **Majors last.** `(x+1).0.0` is cut only when no minor work is left for `x`. It removes what earlier minors deprecated and flips the defaults they announced.

`develop` is always the next release (`main` holds only what has shipped), so a change merges only when its class matches the open train. Issues carry a `semver: patch|minor|major` (or `no-release`) label and a milestone for their release.

## Security fixes

A security fix may restrict behaviour, or add the opt-in setting it needs, in a **patch** release, when waiting for the next minor would leave users exposed. The CHANGELOG marks such entries as a security exception and says what to change. Everything else about the fix follows the rules above.

## Python API for consumers

Programs that use zotero-cli as a library (for example a service built on top of it) can rely on these names, and they follow the rules above: they change incompatibly only in a major release, after a deprecation warning. Everything else you can import from `zotero_cli` stays internal and may change in any release.

| Name | Where | What it promises |
| :--- | :--- | :--- |
| `WriteStatus` | `zotero_cli.core.models` | `APPLIED`, `NOT_APPLIED`, `CONFLICT`, `UNKNOWN`. New members only in a major release. |
| `WriteOutcome` | `zotero_cli.core.models` | `status`, `http_status`, `key`, `version`, `detail`, and `applied`. New optional fields may appear in a minor release. |
| `create_note_result`, `update_note_result` | `NoteRepository` and the Web API client (`ZoteroAPIClient`) | Say whether a note was stored. `UNKNOWN` means the request may have landed (a timeout, a dropped connection, a 5xx): check before writing again. `update_note_result` is guarded by the note's own version; a newer note gives `CONFLICT` and nothing is written, unless `retry_on_conflict=True`. |


- **Minimum Python version:** raised only in a **minor** release, and announced one minor release ahead. zotero-cli currently supports Python 3.11.5 to 3.14. 4.2.0 raised the minimum from 3.11.0 to 3.11.5 (announced in 4.1.1): a dependency with open advisories has no fix for 3.11.0 to 3.11.4.
- **Supported platforms:** listed in the [README](../README.md#supported-platforms). Dropping one is announced like a deprecation.

## Releases before 3.0

Versions up to 2.8.x did not follow this policy: several 2.x releases changed behaviour, including defaults that decide whether a command writes. The [CHANGELOG](../CHANGELOG.md) section "Upgrading to 3.0" lists every change a script written for 2.x needs.
