"""The offline gateway's shadow copy includes the write-ahead log (WAL)."""

import os
import sqlite3
import stat

import pytest

from zotero_cli.infra import sqlite_shadow


@pytest.fixture
def wal_database(tmp_path, monkeypatch):
    """A WAL database whose rows are all still in "-wal", as while Zotero runs."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    sqlite_shadow._cleanup_shadows()
    path = str(tmp_path / "zotero.sqlite")
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE items (key TEXT)")
    writer.execute("INSERT INTO items VALUES ('FIRST')")
    writer.commit()
    yield path, writer
    writer.close()
    sqlite_shadow._cleanup_shadows()


def _keys(path):
    conn, _ = sqlite_shadow._shadow_connection(path)
    return sorted(row["key"] for row in conn.execute("SELECT key FROM items"))


def test_changes_still_in_the_log_are_read(wal_database):
    path, _ = wal_database

    assert _keys(path) == ["FIRST"]


def test_a_write_to_the_log_alone_makes_a_new_copy(wal_database):
    path, writer = wal_database
    assert _keys(path) == ["FIRST"]
    main_file = os.stat(path)

    writer.execute("INSERT INTO items VALUES ('SECOND')")
    writer.commit()

    assert os.stat(path).st_mtime_ns == main_file.st_mtime_ns  # only "-wal" changed
    assert _keys(path) == ["FIRST", "SECOND"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_the_copied_log_is_private(wal_database):
    path, _ = wal_database
    os.chmod(path + "-wal", 0o644)

    copy = sqlite_shadow._shadow_copy(path)

    assert stat.S_IMODE(os.stat(copy + "-wal").st_mode) == 0o600


def test_a_database_without_a_log_is_copied_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    path = str(tmp_path / "zotero.sqlite")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE items (key TEXT)")

    copy = sqlite_shadow._shadow_copy(path)

    assert not os.path.exists(copy + "-wal")
    sqlite_shadow._cleanup_shadows()


def test_a_database_that_keeps_changing_is_reported(wal_database, monkeypatch, caplog):
    path, _ = wal_database
    ticks = iter(range(100))
    monkeypatch.setattr(sqlite_shadow, "_signature", lambda _: (next(ticks), 0, 0, 0))

    sqlite_shadow._shadow_copy(path)

    assert "kept changing" in caplog.text
