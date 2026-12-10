# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

`zotero-cli` is a Python CLI (`zotero-cli` entry point, Python 3.11+). Its product purpose is **managing a Zotero library from the command line** for scripting, automation and LLM-assisted workflows: that framing leads the README and all user-facing positioning. It covers items, collections, tags, storage, import/export, search (including full text), machine-readable output (`schema`, `ndjson`/`keys` formats), an MCP server (read tools, plus opt-in write tools with `--allow-write`) and a local FastAPI bridge server. It is one software with three interfaces, the CLI, the Python library and MCP, and keeps them in parity (see "Interface parity" below). The systematic-review workflow (`slr`, SDB notes) and `rag` were removed in 4.0.0: applications built on zotero-cli own that workflow.

## Commands

This project uses [uv](https://docs.astral.sh/uv/), not pip/bare venv, for dependency management — `uv.lock` is the source of truth for exact resolved versions and must be committed alongside any `pyproject.toml` dependency change. `.python-version` pins development, CI's main job, the release binaries and the Docker image to Python 3.14; `uv sync` will download that interpreter if it isn't already available. `requires-python` stays `>=3.11` for PyPI users, so CI also runs mypy (`--python-version 3.11`) and the unit tests on 3.11 (`test-min-python`).

```bash
# Install for development (creates .venv/, installs from uv.lock, installs the project in editable mode)
uv sync --extra dev

# One-time: activate the pre-commit/pre-push hooks (ruff+mypy+bandit on commit, pytest tests/unit on push)
uv run pre-commit install --hook-type pre-commit --hook-type pre-push

# Run the CLI
zotero-cli <command> ...
# or during development
uv run zotero-cli <command> ...
uv run python -m zotero_cli.cli.main <command> ...

# Lint / format / type-check (must all pass before committing)
uv run ruff check .
uv run ruff check . --fix
uv run ruff format .            # CI and pre-commit run `ruff format --check`
git config blame.ignoreRevsFile .git-blame-ignore-revs   # one-time: keep blame useful past the format commit
uv run mypy .

# Security/dependency checks
uv run bandit -r src/
# Dependency vulnerability audit (CI runs this on every PR; needs network)
uv export --locked --no-dev --no-hashes --no-emit-project -o /tmp/req.txt && uvx --from pip-audit==2.10.1 pip-audit -r /tmp/req.txt --no-deps --disable-pip

# Tests — categorized via scripts/test_runner.sh [unit|e2e|docs|all] [true|false coverage]
uv run pytest tests/unit                                   # fast, isolated logic tests
ZOTERO_CLI_E2E=1 ZOTERO_CLI_E2E_LIBRARY_ID=<sandbox id> uv run pytest tests/e2e  # writes to that library; skipped otherwise
uv run pytest tests/docs                                    # doc/repo-structure consistency checks
uv run pytest tests/unit --cov=src/zotero_cli --cov-report=xml   # matches CI coverage run

# Run a single test
uv run pytest tests/unit/core/test_attachment_service.py::test_looks_like_pdf -v

# Add/remove a dependency (updates pyproject.toml + uv.lock together — don't hand-edit either)
uv add <package>
uv add --optional dev <package>
uv remove <package>
```

CI (`.github/workflows/tests.yml`) runs `ruff check .`, `mypy .`, then `pytest tests/unit` with coverage, followed by a SonarQube scan/quality gate. Only `tests/unit` runs in CI — `tests/e2e` needs live credentials/network and is not gated automatically.

Test markers (see `pyproject.toml`): `unit`, `e2e`, `docs`.

## Configuration

The CLI reads `~/.config/zotero-cli/config.toml` (Linux/macOS) or `%APPDATA%\zotero-cli\config.toml` (Windows); see `config.toml.example`. A custom path can be passed via `--config`. Key fields: `api_key`, `library_id`, `library_type` (`user`/`group`), `user_id`, plus optional keys for Semantic Scholar, Unpaywall, NCBI, etc. `--offline` mode reads a local `zotero.sqlite` instead of calling the API (requires `database_path` in config).

## Architecture

Hexagonal (Ports & Adapters) layering under `src/zotero_cli/`:

- **`cli/`** — Argument parsing and user-facing I/O only. `cli/main.py` builds the `argparse` tree from commands self-registered via `cli/base.py`'s `CommandRegistry` (a `@CommandRegistry.register` decorator on a `BaseCommand` subclass). `cli/commands/*_cmd.py` holds one file per top-level noun (`item`, `collection`, `report`, `import`, `search`, `schema`, `mcp`, `system`, `tag`, `storage`, `serve`, `init`). `cli/presenters/` formats output.
- **`core/`** — Domain layer: `core/interfaces.py` defines the repository/gateway/service Protocols (`ZoteroGateway`, `ItemRepository`, `CollectionRepository`, `TagRepository`, `NoteRepository`, `AttachmentRepository`, `PDFResolver`, ...). `core/models.py` / `core/zotero_item.py` hold domain models. `core/config.py` loads `ZoteroConfig`. Business logic lives in `core/services/*.py` (one service per concern — attachment, integrity, purge, tag, import, export, search, backup/restore, pdf finder, etc.).
- **`infra/`** — Adapters implementing `core/interfaces.py` against real systems: `zotero_api.py` (Zotero Web API via `requests`), `sqlite_repo.py` (offline-mode gateway), external metadata API clients (`crossref_api.py`, `semantic_scholar_api.py`, `openalex_api.py`, `pubmed_api.py`, `dblp_api.py`, `hal_api.py`, `eric_api.py`, `zbmath_api.py`, `inspire_hep_api.py`, `bdtd_api.py`, `unpaywall_api.py`, `core_api.py`, `doaj_api.py`, `europepmc_api.py`, `vufind_api.py` + `vufind_repositories.py` for OASIS.BR and La Referencia; `paged_search.py` is the shared search/count base), file-format gateways (`bibtex_lib.py`, `ris_lib.py`, `*_csv_lib.py`).
- **`infra/factory.py`** (`GatewayFactory`) — the single dependency-injection point. CLI commands call `GatewayFactory.get_<thing>(...)` rather than instantiating services directly. Internally `GatewayFactory` is a thin facade delegating to 4 focused sub-factories in the same package — `repository_factory.py` (`RepositoryFactory`: the core gateway + narrow Item/Collection/Tag/Note/Attachment repositories), `metadata_client_factory.py` (`MetadataClientFactory`: external bibliographic API clients + file-format import/export gateways), `resolver_factory.py` (`ResolverFactory`: PDF resolvers), and `service_factory.py` (`ServiceFactory`: the domain services). When adding a new service or external client, wire it into whichever sub-factory owns that concern (`GatewayFactory` itself just needs a one-line delegating method added).
- **`api/`** — FastAPI app (`serve` command) exposing the library over HTTP for local scripts/dashboards.

### Search, count and typed failures (providers)

`infra/base_api_client.py` is the only HTTP path for metadata sources: it paces each host from `core/utils/rate_policies.py` (every client's host needs an entry; a test enforces it), retries connection errors and HTTP 502/503/504, honours an optional deadline, and turns failures into `Unavailable` / `RateLimited` / `QuotaExhausted` (`core/exceptions.py`). A `count()` or `search()` must raise on failure, never return `0` or end silently. Sources with a page-and-total search extend `PagedSearchClient` (`infra/paged_search.py`: `search`, `count`, `search_page`) and write queries from a `QuerySpec` in `build_query` (`core/query_spec.py`). `docs/PROVIDERS.md` has the capability matrix (kept equal to the code by `tests/unit/core/test_provider_docs.py`) and the recipe for adding a source. Request pacing is per process unless `ZOTERO_CLI_SHARED_THROTTLE=1`.

### Metadata aggregation pattern

Enrichment queries multiple external sources in parallel and merges results (see `docs/ARCHITECTURE.md`'s sequence diagram): `MetadataAggregatorService` fans out to whichever provider clients are configured (Semantic Scholar, CrossRef, Unpaywall, OpenAlex, PubMed, etc.) and merges/deduplicates the results into a single `ResearchPaper`. New metadata providers generally follow the same shape: an `infra/<name>_api.py` client + registration in `GatewayFactory.get_metadata_aggregator` — but a provider with a strict external rate limit or that's meant as an opt-in, explicit-search source rather than an always-on lookup fan-out member (e.g. `core_api.py`, gated behind a paid-tier-adjacent free API key with a 3,000 req/month cap) should skip aggregator registration and only get a standalone `GatewayFactory.get_<name>_client()` getter instead (Issue #190).

## Interface parity (a mandate)

zotero-cli is one software with **three faces**: the CLI, the Python library, and an MCP server for AI clients (Claude Code, opencode, agy). Every capability must exist on all three, and a gap is treated as a bug, not as a later improvement. A feature is **done** only when:

1. **Library:** the work is an engineered call in `core/services/` (data in, data out, narrow interfaces from `core/interfaces.py`, no printing, no `argparse`), reachable from `GatewayFactory`.
2. **CLI:** the command only parses arguments, calls that function and formats the result. It does not hold the logic.
3. **MCP:** an `AgentTools` (read) or `AgentWriteTools` (opt-in write, `mcp serve --allow-write`) tool offers the same call, **or** `core/surface.py` records why not. The accepted reasons are: it deletes for good; it reads or writes a path the caller chooses; it changes local state (queue, config); it is a server or setup command. Anything else is offered.
4. **The table:** `core/surface.py` has a row for the command (library entry point, MCP tool or reason); `docs/INTERFACES.md` is generated from it and `tests/unit/core/test_surface.py` fails when a command lacks a row, an entry point does not import, or a named tool does not exist.

Rules that follow from it: write tools preview by default (`--execute` on the CLI, `execute=true` over MCP) and say what they changed; destructive commands are never offered over MCP; text from a library is untrusted and capped before it reaches a client (`clean()`); `mcp install claude|opencode|agy` configures the server in each client, so a new client is one more installer, not a new document. See `docs/INTERFACES.md`.

## Development Process

Documented in full in `CONTRIBUTING.md` (the checks, tests, destructive-commands policy, pull requests) and `docs/COMPATIBILITY.md` (SemVer, deprecation, release trains). Key points relevant to code changes:

- **Gitflow:** `develop` is the integration and default branch; `main` holds only released code. Work branches (`feat/<issue-id>-<slug>`, `fix/...`, `chore/...`, `docs/...`) start from `develop` and return to it by a squash pull request. A release is a version-bump PR on `develop`, then a PR `develop` to `main` merged with a **merge commit**, then the `vX.Y.Z` tag on `main`. A `hotfix/<issue-id>-<slug>` branches from `main`, goes to `main`, is tagged, and `main` is then merged back into `develop`. `release/X.Y.x` branches carry patch releases of older lines. Never push work straight to `main`.
- Before committing, code must pass the full gate: `ruff check .`, `ruff format --check .`, `mypy .`, `bandit -r src/`, the `pip-audit` dependency audit, `pytest tests/unit`, and any relevant integration/e2e tests.
- Commit style: `type(scope): description (Issue #ID)`.
- A new or changed capability follows the interface-parity mandate above: library call, CLI command, MCP tool or a recorded reason, and a row in `core/surface.py`.
- If a change touches CLI args or workflow, update `README.md`'s command table, `docs/commands/*.md`, and `docs/help_specs/*.md` (and Mermaid diagrams if flow changed) — these command docs are also asserted against by `tests/docs`. `pytest tests/docs` only exercises real checks if `zotero_cli.cli.main` has been imported in-process (it registers every CLI command as a side effect); the test file handles this itself, so just running `pytest tests/docs` is enough. For a deliberate whole-tree documentation sweep rather than a single PR's own slice, follow `docs/DOC_CONSISTENCY_PROTOCOL.md`.
- Version bumps touch both `pyproject.toml` and `src/zotero_cli/__init__.py` (SonarQube follows `pyproject.toml` through the CI workflow; don't set `sonar.projectVersion` anywhere, and every SonarQube analysis, CI or a local reproduction, must be given the real `pyproject.toml` version, never a label or a branch name); changelog entries go in `CHANGELOG.md`. Pushing the `vX.Y.Z` tag publishes to PyPI as **`zotero-command-line`** (the `zotero-cli` name there belongs to an unrelated 2016 project), so the tag must match `pyproject.toml`'s version exactly or the `publish-pypi` job fails.

## Agent safety boundaries

`tests/e2e` (hits real external APIs/live Zotero state) and `zotero-cli serve` (binds a read-only HTTP server over the live library — see `src/zotero_cli/api/`) must **always** require explicit, in-the-moment human invocation. Never run either from an autonomous loop, a scheduled/cron-triggered agent, a git hook, or any other unattended trigger — only when a human directly asks for it in the current turn. `tests/unit` and `tests/docs` have no such restriction. If a hook or automation surface is ever added to this repo, it must not expand to cover `tests/e2e` or `serve` without the user explicitly widening this rule.

`zotero-cli mcp serve` (the MCP server for AI clients, read-only unless `--allow-write`, over stdin/stdout, optional `mcp` extra) is started by a user's client configuration and follows the same rule: never start it from an agent, a hook or a schedule working on this repository. Its tests use the SDK's in-memory client, not a process.

`serve` is read-only and binds to loopback by default; a non-loopback bind needs `--allow-remote` and then requires a bearer token (v2.8.12). The boundary still matters: an autonomous process that started it unattended could expose the live Zotero library's contents to anything reaching the bound host.

PR review is manual and on-demand (`gh pr diff`/`gh pr checkout` fed into an interactive session) — there is no CI-triggered AI review bot in this repo, and none should be added without the user explicitly deciding to take on the separate Anthropic API billing that a non-interactive CI job would require (distinct from a Claude Code subscription seat, which only covers interactive sessions).

## Status and roadmap: source of truth

Never hand-narrate project status, quality-gate results, or roadmap state — this repo has a documented history of exactly that drifting silently out of sync with reality (see `docs/archive/README.md`). Instead:

- **Pass/fail, coverage, lint/type status** → run `ruff check .`, `mypy .`, `pytest tests/unit` (with `--cov` if coverage is asked for) and report what actually happened. Never assert a quality-gate verdict without having just run it.
- **Backlog, roadmap, "what's next"** → `gh issue list --state open --repo fchicout/zotero-cli` (label taxonomy: `type:{feature,bug,chore,docs,architecture}`, `prio:{critical,high,medium,low}`, `comp:{cli,core,infra,slr}`). GitHub Issues is the roadmap; there is no separate hand-maintained roadmap file.
- **Architecture/process guidance** → this file, `CONTRIBUTING.md` and `docs/ARCHITECTURE.md`.
- `docs/archive/` holds retired status/audit/roadmap documents from a prior persona-driven workflow, kept for historical record only — never treat anything in there as current.

## Repository notes

- `scratch/` is a gitignored/excluded scratch area (excluded from mypy) for ad hoc debugging scripts and analysis dumps. **Never write decrypted or long-lived credentials there** — no session cookies, tokens, passwords, or secret exports, even temporarily. It has held live plaintext secrets before (Infisical tokens, LDAP/SonarQube passwords, decrypted browser cookies, a hardcoded SonarQube JWT, a hardcoded Chrome Safe-Storage master key); those were purged. Any script that needs auth material must read it from an environment variable at runtime — see `scratch/fetch_sonar_api.py` / `scratch/read_sonar_with_cookies.js` (manual SONAR_JWT_SESSION/SONAR_XSRF_TOKEN) and `scratch/get_infisical_access_token.py` (Infisical `ansible-cli-identity` Machine Identity via Universal Auth — reuse this identity for any new Infisical tooling, don't invent another) for the pattern. Never hardcode or dump secret material to a file in this directory; scripts that fetch third-party secrets (e.g. `fetch_infisical_secrets.py`, `fetch_ws_secrets.py`) must only persist masked previews, never raw values.
- Coverage/Sonar config excludes CLI/TUI presentation layers and a few legacy services from the coverage gate (`sonar-project.properties`); domain/core services are expected to carry the bulk of test coverage.
