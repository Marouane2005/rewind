"""Migration to schema version 4 and the version gate (P5-06, P5-07, P5-10 to P5-14, P5-16 rows part).

Not covered here, and written as not run: P5-15 (real disk full during a v3 migration) and the part of P5-16 that
needs ``verify`` to report I17 to I23, which belongs to step 3.
"""

from __future__ import annotations

import os
import re
import sqlite3
import stat
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_schema_version_gate import CONTRACT
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.damage import FileState
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched, start_launched
from tests.support.migration_checks import Snapshot
from tests.support.v1_fixture import V1Fixture, run_frozen

from rewind.journal.canonical import fingerprint_sql
from rewind.journal.integrity import verify_connection
from rewind.journal.migrate import migration_steps
from rewind.journal.store import Journal

CLOCK = Fault("rewind.journal.backup:backup_timestamp", "constant", params={"value": "20260101T000000Z"})
LATER = Fault("rewind.journal.backup:backup_timestamp", "constant", params={"value": "20260102T000000Z"})
IOERR = {"class": "sqlite3.OperationalError", "sqlite_errorcode": 778, "sqlite_errorname": "SQLITE_IOERR_WRITE"}
CONSTRAINT = {"class": "sqlite3.IntegrityError", "sqlite_errorcode": 19, "sqlite_errorname": "SQLITE_CONSTRAINT_CHECK"}


def _backups(directory: Path) -> list[Path]:
    return sorted(p for p in directory.glob("*-backup-*") if not p.name.endswith(".tmp"))


def _objects(db: Path) -> dict[tuple[str, str], str]:
    conn = snapshots.ro_connect(db)
    try:
        return {
            (str(r["type"]), str(r["name"])): str(r["sql"])
            for r in conn.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL")
        }
    finally:
        conn.close()


# --- P5-06 and P5-07 -----------------------------------------------------------------------------------


def _gated(db: Path, marker: Path) -> dict[str, list[str | Path]]:
    return {
        "proxy": [
            "proxy",
            "--db",
            db,
            "--contract",
            CONTRACT,
            "--upstream",
            sys.executable,
            "-c",
            f"open({str(marker)!r}, 'w')",
        ],
        "init": ["journal", "init", "--db", db],
        "in-doubt": ["journal", "in-doubt", "--db", db],
        "resolve": [
            "journal",
            "resolve",
            "c",
            "--tx",
            "t",
            "--decision",
            "ACCEPTED_UNKNOWN",
            "--note",
            "n",
            "--db",
            db,
        ],
        "report-reconciliation": ["report", "reconciliation", "--db", db],
    }


@pytest.mark.parametrize("name", ["proxy", "init", "in-doubt", "resolve", "report-reconciliation"])
@pytest.mark.parametrize("fixture", ["v1_journal", "v2_journal", "v3_journal"])
def test_p5_06_older_journals_are_refused_with_the_migrate_hint(
    name: str, fixture: str, request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    journal: V1Fixture = request.getfixturevalue(fixture)
    marker = tmp_path / "upstream-started"
    before = FileState.of(journal.path)
    line = assert_one_line_error(run_cli(*_gated(journal.path, marker)[name]))
    assert "rewind journal migrate" in line
    assert FileState.of(journal.path) == before
    assert snapshots.lease_row(journal.path)["epoch"] == journal.epoch
    assert not marker.exists()


@pytest.mark.parametrize("fixture", ["v1_journal", "v2_journal", "v3_journal"])
def test_p5_06_verify_and_report_schema_still_open_an_older_journal(
    fixture: str, request: pytest.FixtureRequest
) -> None:
    journal: V1Fixture = request.getfixturevalue(fixture)
    version = int(fixture[1])
    epoch = journal.epoch
    for command in (["journal", "verify"], ["report", "schema"]):
        completed = run_cli(*command, "--db", journal.path)
        assert completed.returncode == 0, completed.stderr
        assert f"schema_version: {version}" in completed.stdout
        assert "migration_required: true" in completed.stdout
        epoch += 1
        assert snapshots.lease_row(journal.path)["epoch"] == epoch


@pytest.mark.skipif(sys.platform != "linux", reason="P5-07 runs the extracted Phase 4 build on Linux only")
def test_p5_07_phase_4_build_refuses_a_version_4_journal(frozen_phase4_src: Path, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    script = (
        "import sys\n"
        "src = sys.argv[1]\n"
        "sys.path.insert(0, src)\n"
        "import rewind\n"
        "assert rewind.__file__.startswith(src), rewind.__file__\n"
        "from rewind.cli import main\n"
        "raise SystemExit(main(sys.argv[2:]))\n"
    )
    commands = [
        ["journal", "verify", "--db", str(db)],
        ["report", "schema", "--db", str(db)],
        [
            "proxy",
            "--db",
            str(db),
            "--contract",
            str(CONTRACT),
            "--upstream",
            sys.executable,
            "-c",
            "raise SystemExit(0)",
        ],
    ]
    for argv in commands:
        before = snapshots.file_sha256(db)
        completed = run_frozen(frozen_phase4_src, script, *argv)
        assert completed.returncode == 2, (argv, completed.returncode, completed.stderr)
        assert "unsupported schema version 4" in completed.stderr
        assert "Traceback" not in completed.stderr
        assert snapshots.file_sha256(db) == before
    assert not _backups(tmp_path)


# --- P5-10 to P5-13 ------------------------------------------------------------------------------------


def test_p5_10_migrate_v3_backs_up_as_v3_and_ends_at_v4(v3_journal: V1Fixture) -> None:
    db, epoch = v3_journal.path, v3_journal.epoch
    digests = snapshots.preserved_digests(db)
    meta_before = snapshots.meta_row(db)
    lease_before = snapshots.lease_row(db)
    resolutions_before = _table(db, "operator_resolutions")
    compensation_before = _table(db, "compensation_calls") + _table(db, "compensation_adjustments")

    migrated = run_launched(["journal", "migrate", "--db", db])
    assert migrated.returncode == 0, migrated.stderr
    assert "schema_version: 4" in migrated.stdout
    assert f"lease_epoch: {epoch + 1}" in migrated.stdout
    assert "migrated journal schema version 3 -> 4" in migrated.stderr
    backup = Path(re.search(r"^backup: (.+)$", migrated.stdout, re.MULTILINE).group(1))  # type: ignore[union-attr]
    assert re.fullmatch(rf"journal\.sqlite\.v3-backup-\d{{8}}T\d{{6}}Z-e{epoch}", backup.name)
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    snapshots.verify_version(backup, 3)
    assert snapshots.preserved_digests(backup) == digests
    assert snapshots.lease_row(backup) == lease_before
    assert snapshots.meta_row(backup) == meta_before

    snapshots.verify_version(db, 4)
    assert snapshots.preserved_digests(db) == digests  # every pre-existing table's rows are equal
    assert _table(db, "operator_resolutions") == resolutions_before
    assert _table(db, "compensation_calls") + _table(db, "compensation_adjustments") == compensation_before
    assert _table(db, "compensation_events") == []
    meta = snapshots.meta_row(db)
    assert meta["schema_version"] == 4 and meta["applied_at"] != meta_before["applied_at"]  # overwritten
    lease = snapshots.lease_row(db)
    assert lease["epoch"] == epoch + 1 and lease["fence_token"] != lease_before["fence_token"]
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1, legacy_compensation_rows=True)


def _table(db: Path, name: str) -> list[dict[str, Any]]:
    conn = snapshots.ro_connect(db)
    try:
        return snapshots.table_rows(conn, name)
    finally:
        conn.close()


@pytest.mark.parametrize("source", ["v1_journal", "v2_journal"])
def test_p5_11_older_sources_reach_v4_in_one_command_with_one_backup(
    source: str, request: pytest.FixtureRequest
) -> None:
    fixture: V1Fixture = request.getfixturevalue(source)
    db, epoch, version = fixture.path, fixture.epoch, int(source[1])
    digests = snapshots.preserved_digests(db)
    migrated = run_launched(["journal", "migrate", "--db", db])
    assert migrated.returncode == 0, migrated.stderr
    assert f"migrated journal schema version {version} -> 4" in migrated.stderr
    (backup,) = _backups(db.parent)
    assert f".v{version}-backup-" in backup.name
    snapshots.verify_version(backup, version)
    snapshots.verify_version(db, 4)
    assert snapshots.preserved_digests(db) == digests
    assert not any(name.endswith(("_v1", "_v2", "_v3")) for name in snapshots.object_names(db))
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1, legacy_compensation_rows=True)


def test_p5_11_no_intermediate_version_is_visible_to_a_second_connection(v3_journal: V1Fixture) -> None:
    db = v3_journal.path
    reached, release = db.parent / "reached", db.parent / "release"
    hold = Fault(
        "rewind.journal.migrate:_verify_latest", "wait", params={"reached": str(reached), "release": str(release)}
    )
    process = start_launched(["journal", "migrate", "--db", db], [CLOCK, hold])
    try:
        deadline = time.monotonic() + 60
        while not reached.exists():
            assert time.monotonic() < deadline, "the migration never reached the barrier"
            assert process.proc.poll() is None, process.proc.communicate()
            time.sleep(0.01)
        assert snapshots.declared_version(db) == 3
        snapshots.verify_version(db, 3)
        assert "compensation_events" not in snapshots.object_names(db)
    finally:
        release.write_text("go")
    result = process.communicate_result()
    assert result.returncode == 0, result.stderr
    assert snapshots.declared_version(db) == 4


@pytest.mark.parametrize("source", ["v1_journal", "v2_journal", "v3_journal"])
def test_p5_12_migrated_journal_is_identical_to_a_fresh_v4_journal(
    source: str, request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    fixture: V1Fixture = request.getfixturevalue(source)
    assert run_cli("journal", "migrate", "--db", fixture.path).returncode == 0
    fresh = tmp_path / "fresh" / "journal.sqlite"
    fresh.parent.mkdir()
    with Journal.open(fresh):
        pass
    migrated, reference = _objects(fixture.path), _objects(fresh)
    assert set(migrated) == set(reference) and len(migrated) == 25
    assert {k: fingerprint_sql(v) for k, v in migrated.items()} == {k: fingerprint_sql(v) for k, v in reference.items()}
    for sql in migrated.values():
        assert not re.search(r'"(journal_events|schema_meta)(_v[123])?"', sql), sql
    migrated_conn, fresh_conn = snapshots.ro_connect(fixture.path), snapshots.ro_connect(fresh)
    try:
        verify_connection(migrated_conn, fresh_conn, 4)  # columns, foreign keys, indexes as well
    finally:
        migrated_conn.close()
        fresh_conn.close()


@pytest.mark.parametrize("kind", ["file", "directory", "symlink"])
def test_p5_13_existing_backup_name_stops_a_v3_migration_before_any_write(v3_journal: V1Fixture, kind: str) -> None:
    db = v3_journal.path
    target = db.parent / f"journal.sqlite.v3-backup-20260101T000000Z-e{v3_journal.epoch}"
    leftover = db.parent / "journal.sqlite.v3-backup-20250101T000000Z-e1.deadbeef.tmp"
    leftover.write_bytes(b"partial")
    if kind == "file":
        target.write_bytes(b"precious")
    elif kind == "directory":
        target.mkdir()
    else:
        target.symlink_to(db.parent / "dangling-nowhere")
    before = Snapshot(v3_journal, 3)
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line and "already exists" in line
    before.assert_byte_unchanged()
    assert os.path.lexists(target)
    if kind == "file":
        assert target.read_bytes() == b"precious"
    elif kind == "symlink":
        assert target.is_symlink() and not (db.parent / "dangling-nowhere").exists()
    assert leftover.read_bytes() == b"partial"  # a leftover temporary is never deleted


def test_p5_13_leftover_temporary_is_named_and_never_deleted(v3_journal: V1Fixture) -> None:
    db = v3_journal.path
    leftover = db.parent / "journal.sqlite.v3-backup-20250101T000000Z-e1.deadbeef.tmp"
    leftover.write_bytes(b"partial")
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    assert completed.returncode == 0, completed.stderr
    assert f"leftover temporary backup file from an interrupted run was not deleted: {leftover}" in completed.stderr
    assert leftover.read_bytes() == b"partial"


# --- P5-14 ---------------------------------------------------------------------------------------------


def _at(index: int | None, action: str, params: dict[str, Any], label: str = "") -> Fault:
    if index is not None:
        return Fault("rewind.journal.migrate:_execute_step", action, "before", 1, index, params)
    target = "_verify_latest" if label == "before-verification" else "_commit"
    return Fault(f"rewind.journal.migrate:{target}", action, "before", None, None, params)


V3_STEPS = len(migration_steps(3, "x")) + 1  # the DDL and copy steps, then the lease update
V3_POINTS: list[tuple[str, int | None]] = [
    *((f"statement-{k}", k) for k in range(V3_STEPS)),
    ("before-verification", None),
    ("before-commit", None),
]


@pytest.mark.parametrize(("label", "index"), V3_POINTS)
@pytest.mark.parametrize(
    ("action", "params", "category"),
    [("raise", IOERR, "operational"), ("raise", CONSTRAINT, "migration"), ("kill", {}, "")],
    ids=["io-error", "constraint-error", "kill"],
)
def test_p5_14_failure_at_every_statement_of_the_v3_transaction_leaves_a_verified_v3_journal(
    v3_journal: V1Fixture, label: str, index: int | None, action: str, params: dict[str, Any], category: str
) -> None:
    db, epoch = v3_journal.path, v3_journal.epoch
    before = Snapshot(v3_journal, 3)
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK, _at(index, action, params, label)])
    if action == "kill":
        assert completed.returncode == -9, (completed.returncode, completed.stderr)
        before.assert_logically_unchanged()
        assert snapshots.lease_row(db)["epoch"] == epoch  # nothing committed
    else:
        line = assert_one_line_error(completed)
        assert "MigrationError" in line and f"category={category}" in line
        before.assert_byte_unchanged()
    assert len(_backups(db.parent)) == 1
    snapshots.verify_version(_backups(db.parent)[0], 3)
    again = run_launched(["journal", "migrate", "--db", db], [LATER])  # a name is never reused
    assert again.returncode == 0, again.stderr
    assert "schema_version: 4" in again.stdout
    assert len(_backups(db.parent)) == 2
    snapshots.verify_version(db, 4)
    assert snapshots.preserved_digests(db) == before.digests
    assert_valid(db, expect_epoch=epoch + 1, legacy_compensation_rows=True)


# --- P5-16 (rows part) ---------------------------------------------------------------------------------


def test_p5_16_compensation_rows_inserted_by_direct_sql_survive_migration_byte_for_byte(
    v3_journal: V1Fixture,
) -> None:
    db = v3_journal.path
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        raw.execute(
            "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, dispatch_recorded, "
            "resolution_recorded, terminal_evidence, resolved_at, created_at) VALUES ('comp-odd', 'c-response', "
            "'t1', 'COMPENSATION_COMPLETE', 0, 1, 'RESPONSE_CONFIRMED', '2026-01-01T00:00:09Z', "
            "'2026-01-01T00:00:08Z')"
        )
        raw.execute(
            "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, created_at) "
            "VALUES ('c-doubt', 't1', 'comp-odd', 'SOMETHING', NULL, 'direct sql', '2026-01-01T00:00:10Z')"
        )
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.close()
    tables = ("compensation_calls", "compensation_adjustments", "operator_resolutions")
    before = {name: _table(db, name) for name in tables}
    assert run_cli("journal", "migrate", "--db", db).returncode == 0
    assert {name: _table(db, name) for name in tables} == before
    assert _table(db, "compensation_events") == []
    verified = run_cli("journal", "verify", "--db", db)
    assert verified.returncode == 0, verified.stderr  # findings never change the exit code (UD-12)


def test_p5_16_two_concurrent_migrations_one_wins_and_one_backup_exists(v3_journal: V1Fixture) -> None:
    db = v3_journal.path
    digests = snapshots.preserved_digests(db)
    reached, release = db.parent / "reached", db.parent / "release"
    hold = Fault("rewind.journal.backup:_flush_file", "wait", params={"reached": str(reached), "release": str(release)})
    winner = start_launched(["journal", "migrate", "--db", db], [CLOCK, hold])
    deadline = time.monotonic() + 60
    while not reached.exists():
        assert time.monotonic() < deadline, "the first migration never reached its barrier"
        assert winner.proc.poll() is None, winner.proc.communicate()
        time.sleep(0.01)
    loser = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    assert "lock is held" in assert_one_line_error(loser)
    release.write_text("go")
    result = winner.communicate_result()
    assert result.returncode == 0, result.stderr
    snapshots.verify_version(db, 4)
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == v3_journal.epoch + 1
    assert len(_backups(db.parent)) == 1
