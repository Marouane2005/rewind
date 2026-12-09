"""Bootstrap at the newest schema version and the version gate (Phase 2 spec S1, P2-R1..R5; 3 since Phase 3)."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.v1_fixture import V1Fixture

from rewind.errors import JournalCorruptionError, MigrationRequiredError, UnsupportedSchemaVersionError
from rewind.journal.integrity import LATEST_SCHEMA_VERSION, build_reference_connection, schema_statements
from rewind.journal.store import Journal

CONTRACT = Path(__file__).resolve().parents[2] / "examples" / "contracts" / "echo.yaml"


def _wal_is_empty(db: Path) -> bool:
    wal = Path(str(db) + "-wal")
    return not wal.exists() or wal.stat().st_size == 0


def test_p2_01_init_creates_the_newest_version_directly(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    completed = run_cli("journal", "init", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert "schema_version: 4" in completed.stdout
    assert snapshots.declared_version(db) == 4
    snapshots.verify_version(db, 4)
    assert snapshots.lease_row(db)["epoch"] == 1
    conn = snapshots.ro_connect(db)
    try:
        kinds = [r[0] for r in conn.execute("SELECT type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")]
    finally:
        conn.close()
    assert (kinds.count("table"), kinds.count("trigger"), kinds.count("index"), len(kinds)) == (10, 10, 5, 25)
    assert_valid(db, expect_epoch=1)


def test_p2_r5_bootstrap_never_goes_through_version_1(tmp_path: Path) -> None:
    assert LATEST_SCHEMA_VERSION == 4
    statements = schema_statements()
    assert "schema_version = 4" in statements[0]
    with Journal.open(tmp_path / "j.sqlite") as journal:
        assert journal.status()["schema_version"] == 4
        assert "migration_required" in journal.status()
        assert journal.status()["migration_required"] is False


def test_v2_event_check_accepts_restart_in_doubt_and_v1_reference_does_not() -> None:
    def accepts(version: int) -> bool:
        conn = build_reference_connection(version)
        try:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute(
                "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
                "VALUES ('c', 't', 1, 'RESTART_IN_DOUBT', 'now')"
            )
            return True
        except sqlite3.IntegrityError:
            return False
        finally:
            conn.close()

    assert accepts(2) is True
    assert accepts(1) is False


def test_p2_02_reopening_a_current_journal_verifies_and_increments_the_epoch_by_one(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    digests = snapshots.preserved_digests(db)
    for expected in (2, 3, 4):
        completed = run_cli("journal", "verify", "--db", db)
        assert completed.returncode == 0, completed.stderr
        assert "schema_version: 4" in completed.stdout
        assert "migration_required: false" in completed.stdout
        assert snapshots.preserved_digests(db) == digests
        assert_valid(db, expect_epoch=expected)


def _make_unsupported(db: Path, version: int) -> None:
    with Journal.open(db):
        pass
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        meta = conn.execute("SELECT id, applied_at FROM schema_meta").fetchone()
        conn.execute("DROP TABLE schema_meta")
        conn.execute(
            "CREATE TABLE schema_meta (id INTEGER PRIMARY KEY CHECK (id = 1), "
            f"schema_version INTEGER NOT NULL CHECK (schema_version = {version}), applied_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO schema_meta VALUES (?, ?, ?)", (meta[0], version, meta[1]))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    assert not Path(str(db) + "-wal").exists()


@pytest.mark.parametrize("command", ["verify", "proxy", "migrate"])
def test_p2_62_newer_version_is_refused_without_modifying_the_file(tmp_path: Path, command: str) -> None:
    db = tmp_path / "journal.sqlite"
    _make_unsupported(db, 5)
    before = snapshots.file_sha256(db)
    marker = tmp_path / "upstream-started"
    if command == "proxy":
        args = [
            "proxy", "--db", db, "--contract", CONTRACT, "--upstream",
            sys.executable, "-c", f"open({str(marker)!r}, 'w')",
        ]  # fmt: skip
    else:
        args = ["journal", command, "--db", db]
    completed = run_cli(*args)
    line = assert_one_line_error(completed)
    assert "unsupported schema version 5" in line
    assert "corruption" not in line
    assert snapshots.file_sha256(db) == before
    assert _wal_is_empty(db)
    assert snapshots.lease_row(db)["epoch"] == 1
    assert not marker.exists()
    assert not list(tmp_path.glob("*backup*"))


def test_p2_62_library_raises_the_distinct_error(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    _make_unsupported(db, 8)
    with pytest.raises(UnsupportedSchemaVersionError):
        Journal.open(db)
    assert snapshots.lease_row(db)["epoch"] == 1


def test_p2_61_proxy_refuses_a_v1_journal_and_names_the_migration_command(
    v1_journal: V1Fixture, tmp_path: Path
) -> None:
    db = v1_journal.path
    before = snapshots.file_sha256(db)
    marker = tmp_path / "upstream-started"
    completed = run_cli(
        "proxy", "--db", db, "--contract", CONTRACT, "--upstream",
        sys.executable, "-c", f"open({str(marker)!r}, 'w')",
    )  # fmt: skip
    line = assert_one_line_error(completed)
    assert "rewind journal migrate --db" in line
    assert "schema version 1" in line
    assert snapshots.file_sha256(db) == before
    assert _wal_is_empty(db)
    assert not marker.exists()


def test_p2_61_init_and_library_open_refuse_a_v1_journal(v1_journal: V1Fixture) -> None:
    before = snapshots.file_sha256(v1_journal.path)
    line = assert_one_line_error(run_cli("journal", "init", "--db", v1_journal.path))
    assert "rewind journal migrate --db" in line
    with pytest.raises(MigrationRequiredError):
        Journal.open(v1_journal.path)
    assert snapshots.file_sha256(v1_journal.path) == before


def test_p2_75_verify_and_report_adopt_a_v1_journal_and_say_migration_is_required(v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    digests = snapshots.preserved_digests(db)
    meta = snapshots.meta_row(db)
    verified = run_cli("journal", "verify", "--db", db)
    assert verified.returncode == 0, verified.stderr
    assert "schema_version: 1" in verified.stdout
    assert "migration_required: true" in verified.stdout
    assert_valid(db, expect_epoch=v1_journal.epoch + 1)
    reported = run_cli("report", "schema", "--db", db, "--format", "json")
    assert reported.returncode == 0, reported.stderr
    assert '"schema_version": 1' in reported.stdout
    assert '"migration_required": true' in reported.stdout
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.meta_row(db) == meta
    snapshots.verify_version(db, 1)
    assert_valid(db, expect_epoch=v1_journal.epoch + 2)
    assert "rewind journal migrate --db" in verified.stdout


@pytest.mark.parametrize(
    "statements",
    [
        ["DROP TABLE schema_meta"],
        ["DELETE FROM schema_meta"],
        ["UPDATE schema_meta SET schema_version = 'two'"],
    ],
    ids=["missing-table", "missing-row", "non-integer"],
)
def test_p2_r1_unreadable_declared_version_is_corruption(tmp_path: Path, statements: list[str]) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    conn = sqlite3.connect(db, isolation_level=None)
    conn.execute("PRAGMA foreign_keys=OFF")
    conn.execute("PRAGMA ignore_check_constraints=ON")
    for statement in statements:
        conn.execute(statement)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    before = snapshots.file_sha256(db)
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
    assert snapshots.file_sha256(db) == before


def test_p2_r1_version_below_one_is_corruption_not_unsupported(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    _make_unsupported(db, 0)
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
