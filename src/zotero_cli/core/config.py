import hashlib
import logging
import os
import re
import sys
import threading
import tomllib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from zotero_cli.core.exceptions import ConfigurationError

logger = logging.getLogger(__name__)


def secure_config_open(path: Path) -> Any:
    """
    Opens `path` for writing with 0600 permissions set at creation time,
    and creates its parent directory with 0700 (Issue #236) - config.toml
    holds live API keys/tokens (Zotero, Semantic Scholar, CORE, NCBI,
    OpenAlex), and a plain `open(path, "w")` inherits
    the process's default umask, typically leaving the file world-
    readable (0644) on any shared multi-user machine. `os.open` with an
    explicit mode set at creation avoids the race window a chmod-after
    would leave between file creation and the permission fix.
    """
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # The mode passed to os.open only applies when O_CREAT actually
    # creates a new file - it's silently ignored for a pre-existing file
    # (e.g. one written by a version of zotero-cli before this fix), so
    # chmod explicitly too rather than relying on that alone.
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.chmod(fd, 0o600)
    return os.fdopen(fd, "w", encoding="utf-8")


@dataclass(frozen=True)
class ZoteroConfig:
    api_key: Optional[str] = None
    library_id: Optional[str] = None
    library_type: str = "group"
    # False when neither the config file nor ZOTERO_LIBRARY_TYPE set it, so
    # "group" above is only the default: the online gateway then checks
    # whether library_id is the key's own user library (Issue #397).
    library_type_set: bool = True
    target_group_url: Optional[str] = None
    user_id: Optional[str] = None
    semantic_scholar_api_key: Optional[str] = None
    unpaywall_email: Optional[str] = None
    ncbi_api_key: Optional[str] = None
    core_api_key: Optional[str] = None
    openalex_api_key: Optional[str] = None
    storage_path: Optional[str] = None
    database_path: Optional[str] = None

    def is_valid(self) -> bool:
        return bool(self.api_key and self.library_id)

    def resolve_library_target(
        self, force_user: bool = False, require_group: bool = True
    ) -> Tuple[str, str]:
        """
        Resolve which Zotero library (id, type) an online gateway should
        target, mirroring the priority cascade previously inline in
        GatewayFactory: force_user > explicit library_id > target_group_url
        (parsed for a numeric group id) > user_id > require_group fallback.
        Raises ConfigurationError instead of exiting when nothing resolves.
        """
        library_id = self.library_id
        library_type = self.library_type

        if force_user:
            library_id = self.user_id
            library_type = "user"
        elif not library_id:
            if self.target_group_url:
                match = re.search(r"/groups/(\d+)", self.target_group_url)
                if not match:
                    raise not_configured(
                        f"target_group {self.target_group_url!r} isn't a group URL "
                        "(https://www.zotero.org/groups/<id>/...)."
                    )
                library_id = match.group(1)
                library_type = "group"
            elif self.user_id:
                library_id = self.user_id
                library_type = "user"

        if not library_id:
            if require_group:
                raise not_configured(
                    "No Zotero library is set: library_id, user_id and ZOTERO_LIBRARY_ID are all "
                    "empty."
                )
            return "0", "user"

        return library_id, library_type

    def resolve_scoping_id(self, force_user: bool = False) -> str:
        """
        Resolves the id used to scope purely-local, per-library storage
        (job queue) to the active library
        (Issue #150/#228) - honoring `--user`/force_user the same way
        `resolve_library_target` does for the online gateway (Issue
        #257: these storage-scoping call sites previously read
        `library_id`/`user_id` directly with no force_user awareness at
        all, so `--user` silently had no effect on them). Softer than
        `resolve_library_target`: never raises, falling back to
        "default" when nothing resolves, since scoping a local file is
        never itself a hard requirement the way targeting an online
        library is.
        """
        if force_user:
            resolved = self.user_id or "default"
        else:
            resolved = self.library_id or self.user_id or "default"

        if resolved == "default":
            # Issue #296: silently merging every under-configured setup's
            # job-queue/discovery-graph storage into one shared "default"
            # bucket, with no signal at all, is an undiagnosable data-mixing
            # footgun - offline-mode users (who don't need library_id/
            # user_id at all) are exactly the population most likely to hit
            # this. Warn so there's at least a log trail explaining why.
            logger.warning(
                "resolve_scoping_id: neither library_id nor user_id is set - "
                "falling back to the shared 'default' storage scope. Local "
                "job-queue/discovery-graph data will be shared with any other "
                "similarly under-configured session on this machine."
            )

        return resolved


class ConfigLoader:
    """
    Responsible for loading configuration with the following precedence:
    1. Environment Variables (Highest)
    2. config.toml
    3. Default values (Lowest)

    CLI flags are handled at the CLI layer and override this.
    """

    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = config_path or self._get_default_config_path()

    def _get_default_config_path(self) -> Path:
        if os.name == "nt":
            base = Path(os.environ.get("APPDATA", "~")).expanduser()
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser()
        return base / "zotero-cli" / "config.toml"

    def load(self) -> ZoteroConfig:
        file_config = self._load_from_file()

        # Merge logic: Env > File
        api_key = os.environ.get("ZOTERO_API_KEY") or file_config.get("api_key")
        user_id = os.environ.get("ZOTERO_USER_ID") or file_config.get("user_id")
        group_url = os.environ.get("ZOTERO_TARGET_GROUP") or file_config.get("target_group")

        # Derive library_id/type from group_url or user_id
        library_id = os.environ.get("ZOTERO_LIBRARY_ID") or file_config.get("library_id")
        library_type = os.environ.get("ZOTERO_LIBRARY_TYPE") or file_config.get("library_type")
        library_type_set = library_type is not None
        library_type = library_type or "group"
        if library_type not in ("user", "group"):
            # Issue #300: infra/http_client.py treats anything other than
            # the exact literal "user" as "group" - a typo'd value (e.g.
            # "personal", "Group") previously fell through silently and
            # only surfaced as a confusing 404/403 from the Zotero API
            # several layers away, with no hint the real cause was a
            # config typo. Fail fast here instead, at config-load time.
            raise ConfigurationError(
                f"Error: library_type must be 'user' or 'group', got: {library_type!r}"
            )

        # A personal library's ID is the user's ID, so a config without user_id works too
        # (Issue #730). Only when the type is stated: the default type is "group".
        if not user_id and library_type == "user":
            user_id = library_id

        # Extra keys
        ss_key = os.environ.get("SEMANTIC_SCHOLAR_API_KEY") or file_config.get(
            "semantic_scholar_api_key"
        )
        ncbi_key = os.environ.get("NCBI_API_KEY") or file_config.get("ncbi_api_key")
        core_key = os.environ.get("CORE_API_KEY") or file_config.get("core_api_key")
        openalex_key = os.environ.get("OPENALEX_API_KEY") or file_config.get("openalex_api_key")
        up_email = os.environ.get("UNPAYWALL_EMAIL") or file_config.get("unpaywall_email")

        storage_path = os.environ.get("ZOTERO_STORAGE_PATH") or file_config.get("storage_path")
        database_path = os.environ.get("ZOTERO_DATABASE_PATH") or file_config.get("database_path")

        from zotero_cli.core.logging_config import register_secrets

        register_secrets(
            api_key,
            ss_key,
            ncbi_key,
            core_key,
            openalex_key,
            up_email,
        )

        return ZoteroConfig(
            api_key=api_key,
            library_id=library_id,
            library_type=library_type,
            library_type_set=library_type_set,
            target_group_url=group_url,
            user_id=user_id,
            semantic_scholar_api_key=ss_key,
            unpaywall_email=up_email,
            ncbi_api_key=ncbi_key,
            core_api_key=core_key,
            openalex_api_key=openalex_key,
            storage_path=storage_path,
            database_path=database_path,
        )

    def _load_from_file(self) -> Dict[str, Any]:
        from typing import cast

        if not self.config_path.exists():
            return {}

        try:
            with open(self.config_path, "rb") as f:
                data = tomllib.load(f)
            if data and "zotero" not in data:
                _warn_once(
                    self.config_path,
                    f"Warning: {self.config_path} has no [zotero] table, so its settings are "
                    "ignored. Add a line `[zotero]` above them.",
                )
            return cast(Dict[str, Any], data.get("zotero", {}))
        except OSError as e:
            # Can't read the file at all (permissions, etc.) - degrade to
            # "no config" rather than blocking every command, matching the
            # pre-existing behavior for a genuinely missing file.
            print(f"Warning: Failed to load config file {self.config_path}: {e}", file=sys.stderr)
            return {}
        except Exception as e:
            # A parse failure (bad TOML syntax, wrong encoding) must not be
            # silently swallowed to "config is empty" (Issue #290) - that
            # masks the real cause behind a generic, unrelated error several
            # layers deeper (e.g. "No target library defined"). Raise so the
            # caller fails fast with the actual reason instead.
            raise ConfigurationError(f"Failed to parse config file {self.config_path}: {e}") from e


class ConfigManager:
    """
    Handles writing updates to the configuration file.
    """

    def __init__(self, config_path: Optional[Path] = None):
        # The file this run loaded (--config included), not always the
        # default one: `system switch` used to edit
        # ~/.config/zotero-cli/config.toml under --config (Issue #383).
        self.config_path = config_path or get_config_path() or ConfigLoader().config_path

    def save_group_context(self, group_id: str) -> None:
        """
        Updates the library_id and library_type in the config file to point to a group.
        Preserves other keys.
        """
        updates = {"library_id": group_id, "library_type": "group"}
        # Leaving a personal library: its ID is the user's ID, which would be lost with
        # the library_id it stands in for (Issue #730).
        current = ConfigLoader(self.config_path)._load_from_file()
        if (
            current.get("library_type") == "user"
            and current.get("library_id")
            and not current.get("user_id")
        ):
            updates["user_id"] = str(current["library_id"])
        self.update_config(updates)

    def update_config(self, updates: Dict[str, Any]) -> None:
        """
        Updates the config file with the provided key-value pairs.
        Preserves other keys.
        """
        try:
            import toml
        except ImportError:
            raise RuntimeError("The 'toml' library is required for writing configuration.")

        if not self.config_path.exists():
            # Create a basic structure if it doesn't exist
            data: Dict[str, Any] = {"zotero": {}}
        else:
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    data = toml.load(f)
            except Exception as e:
                # If file exists but is invalid, we might overwrite or error.
                # Better to error to avoid data loss.
                raise RuntimeError(f"Failed to load existing config file: {e}")

        if "zotero" not in data:
            data["zotero"] = {}

        for key, value in updates.items():
            data["zotero"][key] = value

        with secure_config_open(self.config_path) as f:
            toml.dump(data, f)

        # Invalidate global cache
        reset_config()


# --- Global Config State ---

_GLOBAL_CONFIG: Optional[ZoteroConfig] = None
_GLOBAL_CONFIG_PATH: Optional[Path] = None
# Issue #301: guards the read-modify-write below against concurrent callers -
# `serve`'s threadpool-offloaded routes (#269) already give this module
# in-process concurrency, and with no lock a reader could observe
# _GLOBAL_CONFIG mid-reassignment, or reset_config() (from a concurrent
# `system` config-write) could race a reader between its None-check and its
# use of the module-global.
_config_lock = threading.Lock()


def reset_config() -> None:
    """Reset global config cache (mainly for testing)."""
    global _GLOBAL_CONFIG, _GLOBAL_CONFIG_PATH
    with _config_lock:
        _GLOBAL_CONFIG = None
        _GLOBAL_CONFIG_PATH = None


# `--group` (Issue #661): the group library chosen on the command line for this run. It
# beats the config file and the environment, like every flag does.
_group_override: Optional[str] = None


def parse_group_id(value: str) -> str:
    """The numeric id of a group given as an id (`6629576`) or as its URL
    (`https://www.zotero.org/groups/6629576/slug`). ValueError for anything else."""
    text = value.strip()
    if text.isdigit() and int(text) > 0:
        return str(int(text))
    match = re.search(r"/groups/(\d+)", text)
    if match:
        return match.group(1)
    raise ValueError(
        f"{value!r} is not a group: give its numeric id or its URL "
        "(https://www.zotero.org/groups/<id>/...)."
    )


def set_group_override(group_id: Optional[str]) -> None:
    """Called once by the CLI entry point, before the configuration is loaded (always, so
    a run without `--group` clears the previous one). The loaded configuration then
    names that group library, whatever the config file or ZOTERO_LIBRARY_* say."""
    global _group_override, _GLOBAL_CONFIG
    with _config_lock:
        _group_override = group_id
        _GLOBAL_CONFIG = None


def _with_group_override(config: ZoteroConfig) -> ZoteroConfig:
    if _group_override is None:
        return config
    fields = {**asdict(config), "library_id": _group_override, "library_type": "group"}
    return ZoteroConfig(**{**fields, "library_type_set": True})


def get_config(config_path: Optional[str] = None) -> ZoteroConfig:
    """Helper to get singleton configuration."""
    global _GLOBAL_CONFIG, _GLOBAL_CONFIG_PATH
    with _config_lock:
        if _GLOBAL_CONFIG is None or config_path:
            path = Path(config_path).expanduser() if config_path else None
            if path is not None and not path.exists():
                # A typo in --config used to mean "no config" (Issue #376).
                raise ConfigurationError(f"Config file not found: {path}. Check the --config path.")
            loader = ConfigLoader(config_path=path)
            _GLOBAL_CONFIG = _with_group_override(loader.load())
            _GLOBAL_CONFIG_PATH = loader.config_path
        return _GLOBAL_CONFIG


def get_config_path() -> Optional[Path]:
    return _GLOBAL_CONFIG_PATH


SETUP_HINT = (
    "Run `zotero-cli init`, or set ZOTERO_API_KEY, ZOTERO_LIBRARY_ID and ZOTERO_LIBRARY_TYPE."
)


def not_configured(problem: str) -> ConfigurationError:
    """A configuration error that names the config file consulted and the
    next step (Issue #376)."""
    path = get_config_path()
    if path is None:
        where = "No config file was read."
    elif path.exists():
        where = f"Config file: {path}."
    else:
        where = f"No config file at {path}."
    return ConfigurationError(f"{problem} {where} {SETUP_HINT}")


_WARNED: set = set()


def _warn_once(key: Any, message: str) -> None:
    # The config is loaded more than once per run (main, then commands).
    if key not in _WARNED:
        _WARNED.add(key)
        print(message, file=sys.stderr)


def default_storage_dir() -> Path:
    """The per-user zotero-cli directory (config, logs, state)."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", "~")).expanduser()
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser()
    return base / "zotero-cli"


def make_private_dir(path: Path) -> None:
    """Creates `path` as 0700, and tightens it if it already existed
    (mkdir's mode is ignored for an existing directory)."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        os.chmod(path, 0o700)


# State zotero-cli writes (job queue), used
# to find files a pre-3.1 version left next to a --config file.
_STATE_FILE_GLOBS = ("jobs.sqlite*",)


def _profile_config_dir() -> Optional[Path]:
    """The directory of a --config file outside the default directory, or
    None when the default config is in use."""
    path = get_config_path()
    if path is None:
        return None
    config_dir = path.expanduser().resolve().parent
    if config_dir == default_storage_dir().expanduser().resolve():
        return None
    return config_dir


def get_storage_dir() -> Path:
    """
    Where zotero-cli keeps its state: the job queue and
    discovery graphs.

    With the default config that is the private per-user directory. With a
    --config file elsewhere, it is a profile inside that same directory,
    `profiles/<hash of the config path>/`, never the config file's own
    directory: that is often a shared project folder or a git repository,
    and the files there were created world-readable (GHSA-4ffp-8wvr-hmvg).
    """
    default = default_storage_dir()
    path = get_config_path()
    if path is None or _profile_config_dir() is None:
        return default
    digest = hashlib.sha1(str(path.expanduser().resolve()).encode(), usedforsecurity=False)
    return default / "profiles" / digest.hexdigest()[:8]


def get_state_dir() -> Path:
    """`get_storage_dir()`, created private (0700). The first time a profile
    is used, state an older version wrote next to the --config file moves
    into it."""
    state_dir = get_storage_dir()
    config_dir = _profile_config_dir()
    try:
        if config_dir is not None:
            make_private_dir(state_dir.parent)
        make_private_dir(state_dir)
    except OSError as e:
        raise _unwritable(state_dir, e.strerror or str(e)) from e
    if not os.access(state_dir, os.W_OK | os.X_OK):
        raise _unwritable(state_dir, "permission denied")
    if config_dir is not None:
        _migrate_legacy_state(config_dir, state_dir)
    return state_dir


def _unwritable(path: Path, reason: str) -> ConfigurationError:
    """One line instead of a later "unable to open database file"
    traceback (Issue #419)."""
    if os.environ.get("ZOTERO_CLI_CONTAINER"):
        hint = (
            "With `docker run --user`, mount a directory you own at /config/zotero-cli, "
            "e.g. -v ~/.config/zotero-cli:/config/zotero-cli (see the README)."
        )
    else:
        var = "APPDATA" if os.name == "nt" else "XDG_CONFIG_HOME"
        hint = f"Check its owner and permissions, or set {var} to a writable directory."
    return ConfigurationError(f"Can't write zotero-cli's directory {path} ({reason}). {hint}")


def _migrate_legacy_state(config_dir: Path, state_dir: Path) -> None:
    import shutil

    for pattern in _STATE_FILE_GLOBS:
        for old in sorted(config_dir.glob(pattern)):
            new = state_dir / old.name
            if not old.is_file() or new.exists():
                continue
            shutil.move(str(old), str(new))
            if os.name != "nt":
                os.chmod(new, 0o600)
            print(
                f"zotero-cli: moved {old} to {new} (state is now kept in your private "
                "zotero-cli directory).",
                file=sys.stderr,
            )
