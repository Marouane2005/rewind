"""Migration to version 3 from version 2 and from version 1 (P3-07 to P3-11, P3-13 to P3-15).

P3-12 (disk full) is covered by the version 1 source in ``test_migration_disk_full.py``; see the
hand-off note for what that does and does not show for the version 2 source.
"""

from __future__ import annotations

import os
import re
import sqlite3
import stat
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid, violations
from tests.support.launcher import Fault, run_launched, start_launched
from tests.support.migration_checks import Snapshot
from tests.support.v1_fixture import V1Fixture

from rewind.journal.canonical import fingerprint_sql
from rewind.journal.integrity import LATEST_SCHEMA_VERSION as LATEST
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


def test_p3_07_migrate_from_v2_backs_up_as_v2_and_ends_at_v3(v2_journal: V1Fixture) -> None:
    db, epoch = v2_journal.path, v2_journal.epoch
    digests = snapshots.preserved_digests(db)
    meta_before = snapshots.meta_row(db)
    lease_before = snapshots.lease_row(db)
    started = datetime.fromtimestamp(int(time.time()), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    migrated = run_launched(["journal", "migrate", "--db", db])
    assert migrated.returncode == 0, migrated.stderr
    assert f"schema_version: {LATEST}" in migrated.stdout
    assert f"lease_epoch: {epoch + 1}" in migrated.stdout
    assert f"migrated journal schema version 2 -> {LATEST}" in migrated.stderr
    backup = Path(re.search(r"^backup: (.+)$", migrated.stdout, re.MULTILINE).group(1))  # type: ignore[union-attr]
    assert re.fullmatch(rf"journal\.sqlite\.v2-backup-\d{{8}}T\d{{6}}Z-e{epoch}", backup.name)
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    snapshots.verify_version(backup, 2)
    assert snapshots.preserved_digests(backup) == digests
    assert snapshots.lease_row(backup) == lease_before
    assert snapshots.meta_row(backup) == meta_before

    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == digests
    meta = snapshots.meta_row(db)
    assert meta["schema_version"] == LATEST and meta["applied_at"] >= started  # overwritten with the migration time
    lease = snapshots.lease_row(db)
    assert lease["epoch"] == epoch + 1 and lease["fence_token"] != lease_before["fence_token"]
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1, legacy_compensation_rows=True)
    assert _backups(db.parent) == [backup]
    assert not list(db.parent.glob("*.tmp"))


def test_p3_08_one_command_takes_v1_to_v3_with_one_v1_backup(v1_journal: V1Fixture) -> None:
    db, epoch = v1_journal.path, v1_journal.epoch
    digests = snapshots.preserved_digests(db)
    migrated = run_launched(["journal", "migrate", "--db", db])
    assert migrated.returncode == 0, migrated.stderr
    assert f"schema_version: {LATEST}" in migrated.stdout
    assert f"migrated journal schema version 1 -> {LATEST}" in migrated.stderr
    backups = _backups(db.parent)
    assert len(backups) == 1 and re.fullmatch(rf"journal\.sqlite\.v1-backup-\d{{8}}T\d{{6}}Z-e{epoch}", backups[0].name)
    snapshots.verify_version(backups[0], 1)
    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == epoch + 1
    assert not any(name.endswith(("_v1", "_v2")) for name in snapshots.object_names(db))
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1, legacy_compensation_rows=True)


def test_p3_08_no_intermediate_v2_state_is_visible_to_a_second_connection(v1_journal: V1Fixture) -> None:
    """A reader that polls while the migration runs sees version 1 and then the latest version, never version 2."""

    db = v1_journal.path
    reached, release = db.parent / "reached", db.parent / "release"
    hold = Fault(
        "rewind.journal.migrate:_verify_latest",
        "wait",
        params={"reached": str(reached), "release": str(release)},
    )
    process = start_launched(["journal", "migrate", "--db", db], [CLOCK, hold])
    try:
        deadline = time.monotonic() + 60
        while not reached.exists():
            assert time.monotonic() < deadline, "the migration never reached the barrier"
            assert process.proc.poll() is None, process.proc.communicate()
            time.sleep(0.01)
        # The transaction has run every statement of both steps but has not committed.
        assert snapshots.declared_version(db) == 1
        snapshots.verify_version(db, 1)
    finally:
        release.write_text("go")
    result = process.communicate_result()
    assert result.returncode == 0, result.stderr
    assert snapshots.declared_version(db) == LATEST


@pytest.fixture(params=["v1", "v2"])
def source(request: pytest.FixtureRequest, tmp_path: Path) -> tuple[V1Fixture, int]:
    fixture: V1Fixture = request.getfixturevalue(f"{request.param}_journal")
    return fixture, int(request.param[1])


def test_p3_09_migrated_journal_is_identical_to_a_fresh_latest_journal(
    source: tuple[V1Fixture, int], tmp_path: Path
) -> None:
    fixture, _version = source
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
        verify_connection(migrated_conn, fresh_conn, LATEST)  # table_info, foreign_key_list, index_list/info as well
    finally:
        migrated_conn.close()
        fresh_conn.close()


def test_p3_09_migrated_journal_accepts_the_new_event_type(source: tuple[V1Fixture, int]) -> None:
    fixture, _version = source
    assert run_cli("journal", "migrate", "--db", fixture.path).returncode == 0
    with Journal.open(fixture.path) as journal:
        with journal.write() as conn:
            conn.execute(
                "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
                "VALUES ('c-doubt', 't1', 99, 'OPERATOR_RESOLVED', 'now')"
            )
        assert journal.connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        for statement in ("UPDATE journal_events SET seq = seq", "DELETE FROM journal_events"):
            with pytest.raises(sqlite3.Error, match="append-only"):
                journal.connection.execute(statement)


@pytest.mark.parametrize("kind", ["file", "directory", "symlink"])
def test_p3_10_existing_backup_name_stops_a_v2_migration_before_any_write(v2_journal: V1Fixture, kind: str) -> None:
    db = v2_journal.path
    target = db.parent / f"journal.sqlite.v2-backup-20260101T000000Z-e{v2_journal.epoch}"
    sentinel = db.parent / "sentinel"
    sentinel.write_bytes(b"sentinel")
    if kind == "file":
        target.write_bytes(b"precious")
    elif kind == "directory":
        target.mkdir()
    else:
        target.symlink_to(db.parent / "dangling-nowhere")
    before = Snapshot(v2_journal, 2)
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line and "already exists" in line
    before.assert_byte_unchanged()
    assert os.path.lexists(target)
    if kind == "file":
        assert target.read_bytes() == b"precious"
    elif kind == "symlink":
        assert target.is_symlink() and not (db.parent / "dangling-nowhere").exists()
    assert not list(db.parent.glob("*.tmp"))


def test_p3_10_leftover_temporary_is_named_on_stderr_and_never_deleted(v2_journal: V1Fixture) -> None:
    db = v2_journal.path
    leftover = db.parent / "journal.sqlite.v2-backup-20250101T000000Z-e1.deadbeef.tmp"
    leftover.write_bytes(b"partial")
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    assert completed.returncode == 0, completed.stderr
    assert f"leftover temporary backup file from an interrupted run was not deleted: {leftover}" in completed.stderr
    assert leftover.read_bytes() == b"partial"


def _at(index: int | None, action: str, params: dict[str, Any], label: str = "") -> Fault:
    if index is not None:
        return Fault("rewind.journal.migrate:_execute_step", action, "before", 1, index, params)
    target = "_verify_latest" if label == "before-verification" else "_commit"
    return Fault(f"rewind.journal.migrate:{target}", action, "before", None, None, params)


V2_STEPS = len(migration_steps(2, "x")) + 1  # the DDL and copy steps, then the lease update
V2_POINTS: list[tuple[str, int | None]] = [
    *((f"statement-{k}", k) for k in range(V2_STEPS)),
    ("before-verification", None),
    ("before-commit", None),
]


def test_p3_11_a_v2_source_runs_only_the_v2_to_v3_statements_and_those_after() -> None:
    from rewind.journal.migrate import version_1_to_2_steps, version_2_to_3_steps, version_3_to_4_steps

    assert len(version_1_to_2_steps("x")) == len(version_2_to_3_steps("x")) == 14
    assert len(version_3_to_4_steps("x")) == 10
    assert len(migration_steps(3, "x")) == 10
    assert len(migration_steps(2, "x")) == 24
    assert len(migration_steps(1, "x")) == 38
    assert [s.sql for s in migration_steps(1, "x")[14:]] == [s.sql for s in migration_steps(2, "x")]
    assert [s.sql for s in migration_steps(2, "x")[14:]] == [s.sql for s in migration_steps(3, "x")]


@pytest.mark.parametrize(("label", "index"), V2_POINTS)
@pytest.mark.parametrize(
    ("action", "params", "category"),
    [("raise", IOERR, "operational"), ("raise", CONSTRAINT, "migration"), ("kill", {}, "")],
    ids=["io-error", "constraint-error", "kill"],
)
def test_p3_11_failure_at_every_statement_of_the_v2_transaction_leaves_a_verified_v2_journal(
    v2_journal: V1Fixture, label: str, index: int | None, action: str, params: dict[str, Any], category: str
) -> None:
    db, epoch = v2_journal.path, v2_journal.epoch
    before = Snapshot(v2_journal, 2)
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
    snapshots.verify_version(_backups(db.parent)[0], 2)
    # A rerun at the same epoch and second would name the same backup; a name is never reused (P3-10).
    again = run_launched(["journal", "migrate", "--db", db], [LATER])
    assert again.returncode == 0, again.stderr
    assert f"schema_version: {LATEST}" in again.stdout
    assert len(_backups(db.parent)) == 2
    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == before.digests
    assert_valid(db, expect_epoch=epoch + 1, legacy_compensation_rows=True)


def test_p3_13_two_concurrent_v2_migrations_one_wins_and_one_backup_exists(v2_journal: V1Fixture) -> None:
    db = v2_journal.path
    digests = snapshots.preserved_digests(db)
    reached, release = db.parent / "reached", db.parent / "release"
    hold = Fault(
        "rewind.journal.backup:_flush_file",
        "wait",
        params={"reached": str(reached), "release": str(release)},
    )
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
    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == v2_journal.epoch + 1
    assert len(_backups(db.parent)) == 1


def test_p3_14_migrate_on_a_current_journal_changes_nothing_but_the_epoch(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    digests = snapshots.preserved_digests(db)
    meta = snapshots.meta_row(db)
    names = snapshots.object_names(db)
    completed = run_cli("journal", "migrate", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert f"already at schema version {LATEST}" in completed.stdout
    assert "backup:" not in completed.stdout
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.meta_row(db) == meta
    assert snapshots.object_names(db) == names
    assert not _backups(tmp_path)
    assert snapshots.lease_row(db)["epoch"] == 2
    assert_valid(db, expect_epoch=2, legacy_compensation_rows=True)


_BAD_RESOLUTIONS = [
    # (call_id, decision, evidence, expected invariants for the row)
    ("c-response", "CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED", {"I13", "I16"}),  # call is not IN_DOUBT
    ("c-doubt", "MAYBE", None, {"I14", "I16"}),  # outside the vocabulary
    ("c-doubt", "ACCEPTED_UNKNOWN", "RESPONSE_CONFIRMED", {"I15", "I16"}),  # evidence on an unknown
    ("c-restart", "CONFIRMED_NOT_APPLIED", None, {"I15", "I16"}),  # confirmed without evidence
]


def test_p3_15_resolution_rows_in_a_v2_journal_survive_migration_byte_for_byte(v2_journal: V1Fixture) -> None:
    db = v2_journal.path
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        for call_id, decision, evidence, _expected in _BAD_RESOLUTIONS:
            tx = "t0" if call_id == "c-restart" else "t1"
            raw.execute(
                "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, "
                "created_at) VALUES (?, ?, NULL, ?, ?, 'direct sql', '2026-01-01T00:00:09Z')",
                (call_id, tx, decision, evidence),
            )
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.close()
    before = snapshots.preserved_digests(db)
    rows_before = _rows(db)
    assert run_cli("journal", "migrate", "--db", db).returncode == 0
    assert snapshots.preserved_digests(db) == before
    assert _rows(db) == rows_before
    # The checker reports exactly what those rows break, and `rewind journal verify` prints the same findings.
    found = {inv for inv, _key in violations(db, legacy_compensation_rows=True)}
    assert found == {"I13", "I14", "I15", "I16"}
    per_call = {
        key[0]: {inv for inv, k in violations(db, legacy_compensation_rows=True) if k == key}
        for key in {k for _i, k in violations(db, legacy_compensation_rows=True)}
    }
    for call_id, _decision, _evidence, expected in _BAD_RESOLUTIONS:
        assert expected <= per_call[call_id]
    verified = run_cli("journal", "verify", "--db", db)
    assert verified.returncode == 0, verified.stderr  # findings never change the exit code (UD-12)
    printed = set(re.findall(r"^invariant_violation: (I\d+) call_id=(\S+) tx_id=(\S+)$", verified.stdout, re.MULTILINE))
    assert printed == {(inv, key[0], key[1]) for inv, key in violations(db, legacy_compensation_rows=True)}


def _rows(db: Path) -> list[dict[str, Any]]:
    conn = snapshots.ro_connect(db)
    try:
        return snapshots.table_rows(conn, "operator_resolutions")
    finally:
        conn.close()
