"""The shared throttle state in one SQLite file (Issue #834).

`FileBackend` keeps one JSON file per host under a file lock. This keeps the same records in one
database: each `transact` is one `BEGIN IMMEDIATE` transaction (the writer lock is taken before
the record is read, so no update is lost), in WAL mode with a busy timeout, and a process that
dies in the middle leaves the record as it was: a transaction that was not committed is rolled
back by the next one that opens the file. Chosen with `ZOTERO_CLI_THROTTLE_BACKEND=sqlite`."""

import json
import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Callable, List

from zotero_cli.core.utils.throttle_state import State, T, _read_state, _reserve

BUSY_TIMEOUT = 30.0  # seconds a caller waits for another writer before giving up
_SETUP_RETRY = 0.02  # seconds between two tries to set a new file up
_IMPORTED = "files_imported"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS hosts (
    host TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class SqliteBackend:
    """Records shared by every process of this user on this machine, in one SQLite file."""

    def __init__(
        self,
        path: Path,
        clock: Callable[[], float] = time.time,
        import_from: Path | None = None,
    ) -> None:
        self._path = Path(path)
        self._clock = clock
        self._local = threading.local()  # one connection per thread, opened on first use
        self._path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._set_up()
        if import_from is not None:
            self._import_files(Path(import_from))

    def _set_up(self) -> None:
        """Puts the file in WAL mode and makes the tables. Changing the journal mode does not wait
        for the busy timeout, so several processes that start together on a new file try again
        until one has done it, for as long as a caller would wait for a writer."""
        deadline = time.monotonic() + BUSY_TIMEOUT
        while True:
            try:
                with closing(self._connect()) as db:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.executescript(_SCHEMA)
                return
            except sqlite3.OperationalError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(_SETUP_RETRY)

    def _db(self) -> sqlite3.Connection:
        """This thread's connection. A connection may not be shared between threads, nor carried
        across a fork, so a process that is a copy of another opens its own."""
        pid = os.getpid()
        db: sqlite3.Connection | None = getattr(self._local, "db", None)
        if db is None or getattr(self._local, "pid", None) != pid:
            db = self._local.db = self._connect()
            self._local.pid = pid
        return db

    def close(self) -> None:
        """Lets go of this thread's connection (the file stays; the next use reopens it)."""
        db: sqlite3.Connection | None = getattr(self._local, "db", None)
        if db is not None and getattr(self._local, "pid", None) == os.getpid():
            db.close()
        self._local.db = None

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None: transactions are written out by hand, so BEGIN IMMEDIATE is ours.
        db = sqlite3.connect(self._path, timeout=BUSY_TIMEOUT, isolation_level=None)
        # In WAL mode NORMAL cannot corrupt the file; a power cut may lose the last commit, which
        # for a pacing record is a request too many at worst, and it halves the cost of an update.
        db.execute("PRAGMA synchronous=NORMAL")
        return db

    def transact(self, host: str, change: Callable[[State, float], T]) -> T:
        db = self._db()
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute("SELECT state FROM hosts WHERE host = ?", (host,)).fetchone()
            state = _read_state(row[0]) if row else {}
            now = self._clock()
            result = change(state, now)
            db.execute(
                "INSERT INTO hosts (host, state, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(host) DO UPDATE SET state = excluded.state, "
                "updated_at = excluded.updated_at",
                (host, json.dumps(state), now),
            )
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        return result

    def reserve(self, host: str, interval: float) -> float:
        return self.transact(host, _reserve(interval, None, float("inf"))).delay

    def read(self, host: str, view: Callable[[State, float], T]) -> T:
        """What `view` makes of a host's record. Nothing is written."""
        row = self._db().execute("SELECT state FROM hosts WHERE host = ?", (host,)).fetchone()
        return view(_read_state(row[0]) if row else {}, self._clock())

    def hosts(self) -> List[str]:
        return [row[0] for row in self._db().execute("SELECT host FROM hosts ORDER BY host")]

    def _import_files(self, directory: Path) -> None:
        """Takes in, once, the records an earlier `FileBackend` left in `directory`, so a
        cool-down in progress is not forgotten when the backend is changed. A host that already
        has a record here keeps it."""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                done = db.execute("SELECT 1 FROM meta WHERE key = ?", (_IMPORTED,)).fetchone()
                if not done:
                    for path in sorted(directory.glob("*.slot")):
                        try:
                            state = _read_state(path.read_text())
                        except OSError:
                            continue
                        db.execute(
                            "INSERT OR IGNORE INTO hosts (host, state, updated_at) "
                            "VALUES (?, ?, ?)",
                            (path.stem, json.dumps(state), self._clock()),
                        )
                    db.execute("INSERT INTO meta (key, value) VALUES (?, ?)", (_IMPORTED, "1"))
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
