"""P2-05, P2-51, P2-52 (durability settings) and P2-06, P2-53 (the report's durability section).

P2-50 (fsync ordering under strace) needs H6, which is not available here.
"""

from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.damage import FileState

from rewind.errors import JournalError
from rewind.journal import store
from rewind.journal.store import Journal

DARWIN = sys.platform == "darwin"
SHM = Path("/dev/shm")


def _pragma(conn: sqlite3.Connection, name: str) -> Any:
    return conn.execute(f"PRAGMA {name}").fetchone()[0]


def test_p2_05_effective_pragmas_on_the_journal_connection(journal: Journal) -> None:
    conn = journal.connection
    assert str(_pragma(conn, "journal_mode")).lower() == "wal"
    assert _pragma(conn, "synchronous") == 2
    assert _pragma(conn, "foreign_keys") == 1
    assert _pragma(conn, "busy_timeout") == 5000
    # Darwin additionally needs F_FULLFSYNC (UD-9); Linux leaves the PRAGMA alone.
    assert _pragma(conn, "fullfsync") == (1 if DARWIN else 0)


def test_p2_05_the_sibling_connection_is_configured_the_same_way(journal: Journal) -> None:
    sibling = journal.sibling_writer()
    assert _pragma(sibling.connection, "synchronous") == 2
    assert _pragma(sibling.connection, "fullfsync") == (1 if DARWIN else 0)
    sibling.close()


@pytest.mark.skipif(not DARWIN, reason="fullfsync is required on macOS only")
def test_p2_51_fullfsync_is_on_and_the_runner_is_recorded(journal: Journal, record_property: Any) -> None:
    assert _pragma(journal.connection, "fullfsync") == 1
    record_property("sqlite_version", sqlite3.sqlite_version)
    record_property("machine", platform.machine())
    print(f"\nP2-51 sqlite={sqlite3.sqlite_version} machine={platform.machine()} python={sys.version.split()[0]}")


@pytest.mark.skipif(not DARWIN, reason="the macOS cost of F_FULLFSYNC is measured on macOS only")
def test_p2_51_report_the_fullfsync_cost_without_asserting_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], record_property: Any
) -> None:
    """UD-9: the cost is measured and reported, never claimed and never asserted."""

    rows = 50

    def per_commit_ms(fullfsync: str) -> float:
        conn = sqlite3.connect(tmp_path / f"cost-{fullfsync}.sqlite", isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute(f"PRAGMA fullfsync={fullfsync}")
        conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
        started = time.perf_counter()
        for index in range(rows):
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT INTO t (v) VALUES (?)", (str(index),))
            conn.execute("COMMIT")
        elapsed = time.perf_counter() - started
        conn.close()
        return elapsed / rows * 1000

    off, on = per_commit_ms("OFF"), per_commit_ms("ON")
    record_property("per_commit_ms_fullfsync_off", f"{off:.3f}")
    record_property("per_commit_ms_fullfsync_on", f"{on:.3f}")
    with capsys.disabled():
        print(
            f"\nP2-51 cost machine={platform.machine()} sqlite={sqlite3.sqlite_version} "
            f"per_commit_ms fullfsync=OFF {off:.3f} fullfsync=ON {on:.3f} (reported, not asserted)"
        )


class _LyingConnection(sqlite3.Connection):
    """Answers selected PRAGMA read-backs with a fixed value."""

    lies: ClassVar[dict[str, int]] = {}

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:  # type: ignore[override]
        if sql in self.lies:
            return super().execute(f"SELECT {self.lies[sql]}")
        return super().execute(sql, *args)


@pytest.fixture
def lie_about(monkeypatch: pytest.MonkeyPatch) -> Any:
    real_connect = sqlite3.connect

    def install(db: Path, readbacks: dict[str, int]) -> None:
        class Liar(_LyingConnection):
            lies = readbacks

        def connect(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
            if Path(str(database)) == db:
                kwargs["factory"] = Liar
            return real_connect(database, *args, **kwargs)

        monkeypatch.setattr(sqlite3, "connect", connect)

    return install


def _refused_untouched(db: Path, readback: str, monkeypatch: pytest.MonkeyPatch) -> None:
    before = FileState.of(db)
    with pytest.raises(JournalError, match=readback):
        Journal.open(db)
    assert FileState.of(db) == before
    monkeypatch.undo()
    with Journal.open(db) as journal:  # the lease was released
        assert journal.epoch == 2


def test_p2_52_synchronous_read_back_of_one_refuses_the_open(
    tmp_path: Path, lie_about: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "journal.sqlite"
    Journal.open(db).close()
    lie_about(db, {"PRAGMA synchronous": 1})
    _refused_untouched(db, "synchronous=1", monkeypatch)


def test_p2_52_fullfsync_read_back_of_zero_refuses_the_open(
    tmp_path: Path, lie_about: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Darwin case; ``_fullfsync_required`` is forced so Linux exercises the same branch."""

    db = tmp_path / "journal.sqlite"
    Journal.open(db).close()
    monkeypatch.setattr(store, "_fullfsync_required", lambda: True)
    lie_about(db, {"PRAGMA fullfsync": 0})
    _refused_untouched(db, "fullfsync=0", monkeypatch)


def test_p2_52_a_new_journal_is_refused_before_any_schema_exists(
    tmp_path: Path, lie_about: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "journal.sqlite"
    lie_about(db, {"PRAGMA synchronous": 1})
    with pytest.raises(JournalError, match="synchronous=1"):
        Journal.open(db)
    monkeypatch.undo()
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] == 0  # no schema transaction ran
    finally:
        conn.close()


def test_linux_leaves_fullfsync_off_and_darwin_turns_it_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "_fullfsync_required", lambda: True)
    with Journal.open(tmp_path / "forced.sqlite") as forced:
        assert _pragma(forced.connection, "fullfsync") == 1
        assert forced.status()["durability"]["fullfsync"] == 1
    monkeypatch.setattr(store, "_fullfsync_required", lambda: False)
    with Journal.open(tmp_path / "plain.sqlite") as plain:
        assert _pragma(plain.connection, "fullfsync") == 0


# --- the report's durability section (UD-22) -----------------------------------------------


def _report(db: Path, *extra: str) -> dict[str, Any]:
    completed = run_cli("report", "schema", "--db", db, "--format", "json", *extra)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)  # type: ignore[no-any-return]


def test_p2_06_report_lists_the_effective_durability_settings(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    Journal.open(db).close()
    report = _report(db)
    durability = report["durability"]
    assert durability["journal_mode"] == "wal"
    assert (durability["synchronous"], durability["synchronous_name"]) == (2, "FULL")
    assert durability["foreign_keys"] == 1
    assert durability["busy_timeout"] == 5000
    assert durability["fullfsync"] == (1 if DARWIN else 0)
    assert durability["fullfsync_required"] is DARWIN
    assert durability["sqlite_version"] == sqlite3.sqlite_version
    assert durability["allow_tmpfs"] is False
    assert durability["tmpfs"] is False
    # REWIND cannot see whether the storage stack honors flushes, so it never says true.
    assert durability["power_loss_durable"] is None
    token = snapshots.row(db, "proxy_leases")["fence_token"]
    assert token not in json.dumps(report)


def test_p2_06_report_text_and_markdown_show_the_section(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    Journal.open(db).close()
    text = run_cli("report", "schema", "--db", db, "--format", "text").stdout
    assert "durability.synchronous: FULL (2)" in text
    assert "durability.power_loss_durable: unknown" in text
    markdown = run_cli("report", "schema", "--db", db, "--format", "markdown").stdout
    assert "| Synchronous | FULL (2) |" in markdown
    assert "| Power-loss durable | unknown |" in markdown


@pytest.fixture
def shm_dir() -> Iterator[Path]:
    if not SHM.is_dir():
        pytest.skip("/dev/shm is not available")
    folder = Path(tempfile.mkdtemp(prefix="rewind-p2-", dir=SHM))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


@pytest.mark.skipif(sys.platform != "linux", reason="the tmpfs case runs on Linux")
def test_p2_06_and_p2_53_tmpfs_reports_power_loss_durable_false(shm_dir: Path) -> None:
    db = shm_dir / "journal.sqlite"
    created = run_cli("journal", "init", "--db", db, "--allow-tmpfs")
    assert created.returncode == 0, created.stderr
    durability = _report(db, "--allow-tmpfs")["durability"]
    assert durability["allow_tmpfs"] is True
    assert durability["tmpfs"] is True
    assert durability["power_loss_durable"] is False
    text = run_cli("report", "schema", "--db", db, "--allow-tmpfs").stdout
    assert "durability.power_loss_durable: false" in text
    assert "durability.allow_tmpfs: true" in text
