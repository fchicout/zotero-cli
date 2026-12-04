import os
import stat
from unittest.mock import patch

import pytest
import toml

from zotero_cli.core.config import ConfigLoader, ConfigManager, tomllib


def test_config_manager_save_group_context(tmp_path):
    config_file = tmp_path / "config.toml"

    # Create initial config
    initial_data = {
        "zotero": {
            "api_key": "secret",
            "library_id": "old_lib",
            "library_type": "user",
            "user_id": "123",
        }
    }
    with open(config_file, "w") as f:
        toml.dump(initial_data, f)

    with patch("zotero_cli.core.config.ConfigLoader") as MockLoader:
        MockLoader.return_value.config_path = config_file

        manager = ConfigManager(config_path=config_file)
        manager.save_group_context("999")

        with open(config_file, "r") as f:
            new_data = toml.load(f)

        assert new_data["zotero"]["library_id"] == "999"
        assert new_data["zotero"]["library_type"] == "group"
        assert new_data["zotero"]["api_key"] == "secret"  # Preserved


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_config_manager_update_config_writes_0600_permissions(tmp_path):
    """Issue #236: config.toml holds live API keys - it must not inherit
    the process umask and end up world-readable."""
    config_file = tmp_path / "subdir" / "config.toml"

    with patch("zotero_cli.core.config.ConfigLoader") as MockLoader:
        MockLoader.return_value.config_path = config_file

        manager = ConfigManager(config_path=config_file)
        manager.update_config({"api_key": "super-secret"})

    file_mode = stat.S_IMODE(config_file.stat().st_mode)
    assert file_mode == 0o600

    dir_mode = stat.S_IMODE(config_file.parent.stat().st_mode)
    assert dir_mode == 0o700


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_config_manager_update_config_fixes_permissions_on_existing_world_readable_file(tmp_path):
    """A pre-#236 config.toml that's already world-readable must be
    tightened the next time it's written, not left as-is."""
    config_file = tmp_path / "config.toml"
    with open(config_file, "w") as f:
        toml.dump({"zotero": {"api_key": "secret"}}, f)
    config_file.chmod(0o644)

    with patch("zotero_cli.core.config.ConfigLoader") as MockLoader:
        MockLoader.return_value.config_path = config_file
        manager = ConfigManager(config_path=config_file)
        manager.update_config({"library_id": "999"})

    file_mode = stat.S_IMODE(config_file.stat().st_mode)
    assert file_mode == 0o600


def test_config_manager_file_not_found(tmp_path):
    """A path whose parent can't be created (not a permissions probe: mkdir's
    own parents=True would happily create any writable-tree path, and a
    hardcoded unwritable root location doesn't behave the same on every OS -
    Linux raises FileNotFoundError/PermissionError, macOS's read-only system
    volume raises a plain OSError). A regular file standing where a
    directory needs to go raises NotADirectoryError identically everywhere.
    """
    blocker = tmp_path / "not_a_directory"
    blocker.write_text("x", encoding="utf-8")
    manager = ConfigManager(config_path=blocker / "sub" / "path.toml")

    # POSIX raises NotADirectoryError (ENOTDIR); Windows' CreateDirectory
    # reports the same "something's already there" case as "already exists"
    # (FileExistsError, WinError 183) instead.
    with pytest.raises((NotADirectoryError, FileExistsError)):
        manager.save_group_context("123")


def _write(tmp_path, body):
    path = tmp_path / "config.toml"
    path.write_text("[zotero]\n" + body)
    return path


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ('library_type = "user"\nlibrary_id = "999"\n', "999"),
        ('library_type = "user"\nlibrary_id = "999"\nuser_id = "5"\n', "5"),
        ('library_type = "group"\nlibrary_id = "999"\n', None),
        ('library_id = "999"\n', None),  # no type stated: the default is a group
    ],
)
def test_a_personal_library_id_stands_in_for_a_missing_user_id(
    tmp_path, monkeypatch, body, expected
):
    """Issue #730: configs written by `init` before the fix work without re-running it."""
    for name in ("ZOTERO_USER_ID", "ZOTERO_LIBRARY_ID", "ZOTERO_LIBRARY_TYPE"):
        monkeypatch.delenv(name, raising=False)

    assert ConfigLoader(_write(tmp_path, body)).load().user_id == expected


def test_switching_from_a_personal_library_writes_the_user_id_down(tmp_path):
    path = _write(tmp_path, 'library_type = "user"\nlibrary_id = "999"\n')

    ConfigManager(path).save_group_context("123")

    saved = tomllib.loads(path.read_text())["zotero"]
    assert saved == {"library_type": "group", "library_id": "123", "user_id": "999"}


def test_switching_between_groups_adds_no_user_id(tmp_path):
    path = _write(tmp_path, 'library_type = "group"\nlibrary_id = "999"\n')

    ConfigManager(path).save_group_context("123")

    assert "user_id" not in tomllib.loads(path.read_text())["zotero"]
