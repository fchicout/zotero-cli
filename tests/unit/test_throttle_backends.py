"""Issue #834: the memory, file and SQLite backends keep the same contract, and the SQLite one
loses nothing under contention or a killed writer."""

import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List

import pytest

from zotero_cli.core.utils import host_throttle
from zotero_cli.core.utils.host_throttle import (
    BACKEND_ENV,
    SHARED_THROTTLE_ENV,
    SQLITE_PATH_ENV,
    FileBackend,
    MemoryBackend,
    shared_backend_from_environment,
)
from zotero_cli.core.utils.sqlite_throttle import SqliteBackend

HOST = "export.arxiv.org"
FILES_DIR = "files"
SQLITE = "sqlite"
DB_FILE = "t.sqlite"
DEFAULT_DB = "throttle.sqlite"
OTHER_DB = "state.db"
COUNTER = "counter"
COUNTER_KEY = COUNTER


def _memory(tmp_path: Path) -> Any:
    return MemoryBackend()


def _files(tmp_path: Path) -> Any:
    return FileBackend(tmp_path / FILES_DIR)


def _sqlite(tmp_path: Path) -> Any:
    return SqliteBackend(tmp_path / "state" / DEFAULT_DB)


BACKENDS: Dict[str, Callable[[Path], Any]] = {"memory": _memory, "file": _files, SQLITE: _sqlite}


@pytest.fixture(params=sorted(BACKENDS))
def backend(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Any]:
    chosen = BACKENDS[request.param](tmp_path)
    yield chosen
    if isinstance(chosen, SqliteBackend):
        chosen.close()  # Windows cannot remove a file that is still open


def _bump(state: Dict[str, Any], now: float) -> int:
    state[COUNTER] = int(state.get(COUNTER, 0)) + 1
    return int(state[COUNTER])


def _count(state: Dict[str, Any], now: float) -> int:
    return int(state.get(COUNTER, 0))


# --- the contract, for every backend --------------------------------------------------------------


def test_a_record_is_kept_between_calls(backend: Any) -> None:
    backend.transact(HOST, _bump)

    assert backend.transact(HOST, _bump) == 2


def test_hosts_have_records_of_their_own(backend: Any) -> None:
    backend.transact(HOST, _bump)

    assert backend.transact("other.example.org", _bump) == 1


def test_a_read_sees_the_record_and_changes_nothing(backend: Any) -> None:
    backend.transact(HOST, _bump)

    assert backend.read(HOST, _count) == 1
    assert backend.read(HOST, _bump) == 2  # the view got a copy: its change is not kept
    assert backend.read(HOST, _count) == 1


def test_a_read_of_a_host_nobody_asked_makes_no_record(backend: Any) -> None:
    assert backend.read("nobody.example.org", _count) == 0
    assert "nobody.example.org" not in backend.hosts()


def test_the_hosts_with_a_record_are_listed(backend: Any) -> None:
    backend.transact("b.example.org", _bump)
    backend.transact("a.example.org", _bump)

    assert backend.hosts() == ["a.example.org", "b.example.org"]


def test_reserve_spaces_the_slots(backend: Any) -> None:
    assert backend.reserve(HOST, 3.0) == pytest.approx(0, abs=0.1)
    assert backend.reserve(HOST, 3.0) == pytest.approx(3.0, abs=0.2)


def test_a_failing_change_keeps_the_record_as_it_was(backend: Any) -> None:
    backend.transact(HOST, _bump)

    def fails(state: Dict[str, Any], now: float) -> None:
        state[COUNTER] = 99
        raise RuntimeError("boom")

    # the memory backend keeps what the change wrote before it failed; the others roll back
    with pytest.raises(RuntimeError):
        backend.transact(HOST, fails)

    if not isinstance(backend, MemoryBackend):
        assert backend.read(HOST, _count) == 1


# --- contention -----------------------------------------------------------------------------------


def test_threads_lose_no_update(backend: Any) -> None:
    def work() -> None:
        for _ in range(25):
            backend.transact(HOST, _bump)

    threads = [threading.Thread(target=work) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert backend.read(HOST, _count) == 150


_WORKER = """
import sys
from pathlib import Path
from zotero_cli.core.utils.host_throttle import FileBackend
from zotero_cli.core.utils.sqlite_throttle import SqliteBackend

kind, where, times = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])
backend = FileBackend(where) if kind == "file" else SqliteBackend(where)

def bump(state, now):
    state["counter"] = int(state.get("counter", 0)) + 1

for _ in range(times):
    backend.transact("export.arxiv.org", bump)
"""


@pytest.mark.parametrize("kind", ["file", SQLITE])
def test_processes_lose_no_update(kind: str, tmp_path: Path) -> None:
    where = tmp_path / (FILES_DIR if kind == "file" else DEFAULT_DB)
    workers = [
        subprocess.Popen([sys.executable, "-c", _WORKER, kind, str(where), "20"]) for _ in range(4)
    ]
    codes = [worker.wait(timeout=120) for worker in workers]

    backend = FileBackend(where) if kind == "file" else SqliteBackend(where)
    assert codes == [0, 0, 0, 0]
    assert backend.read(HOST, _count) == 80


_KILLED = """
import os, sys
from pathlib import Path
from zotero_cli.core.utils.sqlite_throttle import SqliteBackend

backend = SqliteBackend(Path(sys.argv[1]))

def dies(state, now):
    state["counter"] = 99
    os._exit(3)  # the process ends in the middle of the transaction

backend.transact("export.arxiv.org", dies)
"""


def test_a_process_killed_mid_write_leaves_the_record_as_it_was(tmp_path: Path) -> None:
    path = tmp_path / DEFAULT_DB
    backend = SqliteBackend(path)
    backend.transact(HOST, _bump)

    died = subprocess.run([sys.executable, "-c", _KILLED, str(path)], timeout=120)

    assert died.returncode == 3
    assert backend.read(HOST, _count) == 1
    assert backend.transact(HOST, _bump) == 2  # the lock did not stay behind


# --- taking in the files --------------------------------------------------------------------------


def test_the_records_of_the_file_backend_are_taken_in_once(tmp_path: Path) -> None:
    files = FileBackend(tmp_path / FILES_DIR)
    files.transact(HOST, _bump)
    (tmp_path / FILES_DIR / "old.example.org.slot").write_text(
        "1234.5"
    )  # an earlier version's file

    first = SqliteBackend(tmp_path / DB_FILE, import_from=tmp_path / FILES_DIR)
    assert first.read(HOST, _count) == 1
    assert first.read("old.example.org", lambda s, now: s.get("next")) == 1234.5

    first.transact(HOST, _bump)
    files.transact(HOST, _bump)  # a later change to the old files is not taken in again
    again = SqliteBackend(tmp_path / DB_FILE, import_from=tmp_path / FILES_DIR)
    assert again.read(HOST, _count) == 2


def test_a_missing_import_directory_is_not_an_error(tmp_path: Path) -> None:
    backend = SqliteBackend(tmp_path / DB_FILE, import_from=tmp_path / "nowhere")

    assert backend.hosts() == []


# --- choosing one ---------------------------------------------------------------------------------


def test_files_are_the_default(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SHARED_THROTTLE_ENV, raising=False)
    monkeypatch.delenv(BACKEND_ENV, raising=False)

    assert isinstance(shared_backend_from_environment(tmp_path / "t"), FileBackend)


def test_sqlite_is_chosen_by_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SHARED_THROTTLE_ENV, raising=False)
    monkeypatch.setenv(BACKEND_ENV, SQLITE)

    chosen = shared_backend_from_environment(tmp_path / "t")

    assert isinstance(chosen, SqliteBackend)
    assert (tmp_path / "t" / DEFAULT_DB).exists()


def test_the_database_path_can_be_chosen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(SHARED_THROTTLE_ENV, raising=False)
    monkeypatch.setenv(BACKEND_ENV, SQLITE)
    monkeypatch.setenv(SQLITE_PATH_ENV, str(tmp_path / "elsewhere" / OTHER_DB))

    shared_backend_from_environment(tmp_path / "t")

    assert (tmp_path / "elsewhere" / OTHER_DB).exists()


def test_sharing_off_wins_over_the_backend_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(SHARED_THROTTLE_ENV, "0")
    monkeypatch.setenv(BACKEND_ENV, SQLITE)

    assert shared_backend_from_environment(tmp_path / "t") is None


def test_an_unusable_database_falls_back_to_files_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv(SHARED_THROTTLE_ENV, raising=False)
    monkeypatch.setenv(BACKEND_ENV, SQLITE)
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x")
    monkeypatch.setenv(SQLITE_PATH_ENV, str(blocker / OTHER_DB))

    with caplog.at_level("WARNING", logger=host_throttle.logger.name):
        chosen = shared_backend_from_environment(tmp_path / "t")

    assert isinstance(chosen, FileBackend)
    assert "SQLite throttle state cannot be used" in caplog.text


def test_the_throttle_works_through_the_sqlite_backend(tmp_path: Path) -> None:
    from zotero_cli.core.utils.host_throttle import HostThrottle
    from zotero_cli.core.utils.rate_policies import WINDOW_MONTH, Allowance

    throttle = HostThrottle(sleep=lambda seconds: None, backend=SqliteBackend(tmp_path / "t.db"))
    allowance = Allowance(5, WINDOW_MONTH)
    throttle.cool("cooling.example.org", 45)
    permit = throttle.acquire(HOST, 0, max_concurrent=1, allowance=allowance)

    assert 40 < throttle.cooldown_left("cooling.example.org") <= 45
    assert throttle.usage(HOST, allowance).used == 1
    assert throttle.read(HOST, lambda s, now: len(s.get("leases") or {})) == 1
    permit.release()
    assert throttle.read(HOST, lambda s, now: len(s.get("leases") or {})) == 0


def test_a_closed_backend_opens_again_when_used(tmp_path: Path) -> None:
    backend = SqliteBackend(tmp_path / DB_FILE)
    backend.transact(HOST, _bump)

    backend.close()

    assert backend.transact(HOST, _bump) == 2
    backend.close()


def test_threads_each_use_their_own_connection(tmp_path: Path) -> None:
    backend = SqliteBackend(tmp_path / DB_FILE)
    seen: List[Any] = []  # kept, so that none is freed and its id reused

    def work() -> None:
        seen.append(backend._db())

    threads = [threading.Thread(target=work) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    seen.append(backend._db())

    assert len({id(db) for db in seen}) == 4
    backend.close()


def test_a_copy_of_the_process_opens_its_own_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = SqliteBackend(tmp_path / DB_FILE)
    first = backend._db()

    monkeypatch.setattr("zotero_cli.core.utils.sqlite_throttle.os.getpid", lambda: -1)

    assert backend._db() is not first
    first.close()
    backend._local.db.close()
