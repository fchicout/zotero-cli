"""What `zotero-cli system info` reports, as data (Issue #784): the version, the paths, and the
library requests actually go to. No connectivity check: see `DiagnosticsService` for that."""

import platform
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class EnvironmentInfo:
    version: str
    python: str
    platform: str
    config_path: Optional[str]
    state_dir: str
    log_file: str
    library_id: Optional[str]
    library_type: str
    library_type_set: bool
    api_key_set: bool  # whether one is configured; the key itself is never reported
    endpoint: str
    group_url: Optional[str]
    configured: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _endpoint(config: Any, force_user: bool) -> str:
    from zotero_cli.core.exceptions import ZoteroCliError
    from zotero_cli.core.runtime import is_offline_mode
    from zotero_cli.infra.repository_factory import RepositoryFactory

    if is_offline_mode():
        return f"local database {config.database_path or '(database_path not set)'}"
    if not config.api_key:
        return "not configured (no API key)"
    try:
        library_id, library_type = RepositoryFactory.resolve_target(config, force_user)
    except ZoteroCliError:
        return "not configured (no library)"
    prefix = "users" if library_type == "user" else "groups"
    return f"https://api.zotero.org/{prefix}/{library_id}"


def describe_environment(
    config_override: Optional[str] = None, force_user: bool = False
) -> EnvironmentInfo:
    """The effective configuration and environment. `config_override` is a `--config` path."""
    from zotero_cli import __version__
    from zotero_cli.core.config import (
        default_storage_dir,
        get_config,
        get_config_path,
        get_storage_dir,
    )

    config = get_config(config_override)
    endpoint = _endpoint(config, force_user)
    # Derived from the active library_id/library_type, not from config.target_group_url, which
    # is only a fallback when library_id is unset: so this always matches the library ID
    # (Issue #209).
    group_url = (
        f"https://www.zotero.org/groups/{config.library_id}"
        if config.library_type == "group" and config.library_id
        else None
    )
    config_path = get_config_path()
    return EnvironmentInfo(
        version=__version__,
        python=platform.python_version(),
        platform=platform.platform(),
        config_path=str(config_path) if config_path else None,
        state_dir=str(get_storage_dir()),
        log_file=str(default_storage_dir() / "logs" / "zotero-cli.log"),
        library_id=config.library_id or None,
        library_type=config.library_type,
        library_type_set=config.library_type_set,
        api_key_set=bool(config.api_key),
        endpoint=endpoint,
        group_url=group_url,
        configured=bool(config.api_key) and not endpoint.startswith("not configured"),
    )
