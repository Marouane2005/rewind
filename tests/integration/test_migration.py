"""Migration of a version 1 journal (Phase 2 spec S2, test plan 5.6); it ends at the latest version."""

from __future__ import annotations

import fcntl
import os
import re
import stat
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched, start_launched
from tests.support.migration_checks import Snapshot
from tests.support.v1_fixture import V1Fixture

from rewind.journal.canonical import fingerprint_sql
from rewind.journal.integrity import LATEST_SCHEMA_VERSION as LATEST
from rewind.journal.integrity import verify_connection
from rewind.journal.store import Journal

CONTRACT = Path(__file__).resolve().parents[2] / "examples" / "contracts" / "echo.yaml"
CLOCK = Fault("rewind.journal.backup:backup_timestamp", "constant", params={"value": "20260101T000000Z"})


def _now_floor() -> str:
    return datetime.fromtimestamp(int(time.time()), UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _backup_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.v1-backup-*"))


def test_p2_60_migrate_then_verify_preserves_every_row(v1_journal: V1Fixture) -> None:
    db, epoch = v1_journal.path, v1_journal.epoch
    digests = snapshots.preserved_digests(db)
    lease_before = snapshots.lease_row(db)
    meta_before = snapshots.meta_row(db)
    started = _now_floor()

    process = start_launched(["journal", "migrate", "--db", db])
    pid = process.proc.pid
    migrated = process.communicate_result()
    assert migrated.returncode == 0, migrated.stderr
    assert f"schema_version: {LATEST}" in migrated.stdout
    assert f"lease_epoch: {epoch + 1}" in migrated.stdout
    backup = Path(re.search(r"^backup: (.+)$", migrated.stdout, re.MULTILINE).group(1))  # type: ignore[union-attr]
    assert re.fullmatch(rf"journal\.sqlite\.v1-backup-\d{{8}}T\d{{6}}Z-e{epoch}", backup.name)
    assert f"migrated journal schema version 1 -> {LATEST}" in migrated.stderr  # UD-8: logged on stderr

    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == digests  # seven tables identical, event_id and created_at included
    lease = snapshots.lease_row(db)
    assert lease["id"] == lease_before["id"] == 1
    assert lease["epoch"] == epoch + 1
    assert lease["fence_token"] != lease_before["fence_token"] and len(lease["fence_token"]) >= 32
    lock = os.stat(str(db) + ".lock")
    assert (lease["lock_dev"], lease["lock_ino"]) == (lock.st_dev, lock.st_ino)
    assert lease["holder_pid"] == pid
    assert lease["acquired_at"] >= started
    meta = snapshots.meta_row(db)
    assert meta["id"] == meta_before["id"] == 1
    assert meta["schema_version"] == LATEST
    assert meta["applied_at"] >= started
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1, legacy_compensation_rows=True)

    verified = run_cli("journal", "verify", "--db", db)
    assert verified.returncode == 0, verified.stderr
    assert "migration_required: false" in verified.stdout
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == epoch + 2
    assert_valid(db, expect_epoch=epoch + 2, legacy_compensation_rows=True)


def test_p2_63_migrated_journal_is_identical_to_a_fresh_latest_version_journal(
    v1_journal: V1Fixture, tmp_path: Path
) -> None:
    assert run_cli("journal", "migrate", "--db", v1_journal.path).returncode == 0
    fresh = tmp_path / "fresh" / "journal.sqlite"
    fresh.parent.mkdir()
    with Journal.open(fresh):
        pass

    def objects(db: Path) -> dict[tuple[str, str], str]:
        conn = snapshots.ro_connect(db)
        try:
            return {
                (str(r["type"]), str(r["name"])): str(r["sql"])
                for r in conn.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL")
            }
        finally:
            conn.close()

    migrated, reference = objects(v1_journal.path), objects(fresh)
    assert set(migrated) == set(reference) and len(migrated) == 25
    assert {k: fingerprint_sql(v) for k, v in migrated.items()} == {k: fingerprint_sql(v) for k, v in reference.items()}
    for sql in migrated.values():
        assert not re.search(r'"(journal_events|schema_meta)(_v[123])?"', sql), sql
    migrated_conn, fresh_conn = snapshots.ro_connect(v1_journal.path), snapshots.ro_connect(fresh)
    try:
        verify_connection(migrated_conn, fresh_conn, LATEST)  # table_info, foreign_key_list, index_list/info as well
    finally:
        migrated_conn.close()
        fresh_conn.close()


def test_p2_68_a_the_backup_is_private_verified_and_complete(v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    digests = snapshots.preserved_digests(db)
    lease_before = snapshots.lease_row(db)
    log = db.parent / "order.log"
    faults = [
        CLOCK,
        Fault("rewind.journal.backup:_flush_file", "log", params={"path": str(log), "label": "flush-file"}),
        Fault("rewind.journal.backup:_publish", "log", params={"path": str(log), "label": "link"}),
        Fault(
            "rewind.journal.backup:_finish_publish",
            "log",
            when="after",
            params={"path": str(log), "label": "unlink-and-flush-directory"},
        ),
    ]
    completed = run_launched(["journal", "migrate", "--db", db], faults)
    assert completed.returncode == 0, completed.stderr
    backup = db.parent / f"journal.sqlite.v1-backup-20260101T000000Z-e{v1_journal.epoch}"
    assert f"backup: {backup}" in completed.stdout
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    snapshots.verify_version(backup, 1)
    assert snapshots.preserved_digests(backup) == digests
    assert snapshots.lease_row(backup) == lease_before
    assert _backup_files(db.parent) == [backup]
    assert not list(db.parent.glob("*.tmp"))
    assert not [p for p in db.parent.iterdir() if p.name.startswith(backup.name) and p != backup]
    assert log.read_text().split() == ["flush-file", "link", "unlink-and-flush-directory"]


def test_p2_68_b_existing_regular_file_at_the_target_stops_the_migration(v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    target = db.parent / f"journal.sqlite.v1-backup-20260101T000000Z-e{v1_journal.epoch}"
    target.write_bytes(b"precious")
    before = snapshots.file_sha256(db)
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line and "already exists" in line
    assert snapshots.file_sha256(db) == before
    assert target.read_bytes() == b"precious"
    assert not list(db.parent.glob("*.tmp"))
    assert snapshots.declared_version(db) == 1


def test_p2_68_c_symbolic_link_at_the_target_is_not_followed(v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    sentinel = db.parent / "sentinel"
    sentinel.write_bytes(b"sentinel")
    target = db.parent / f"journal.sqlite.v1-backup-20260101T000000Z-e{v1_journal.epoch}"
    target.symlink_to(sentinel)
    before = snapshots.file_sha256(db)
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK])
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line
    assert snapshots.file_sha256(db) == before
    assert target.is_symlink() and sentinel.read_bytes() == b"sentinel"
    assert not list(db.parent.glob("*.tmp"))


def test_p2_68_d_a_backup_that_differs_from_the_journal_is_discarded(v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    before = snapshots.file_sha256(db)
    fault = Fault(
        "rewind.journal.backup:_verify_backup",
        "raise",
        params={"class": "RuntimeError", "message": "copy differs"},
    )
    completed = run_launched(["journal", "migrate", "--db", db], [CLOCK, fault])
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line and "copy differs" in line
    assert snapshots.file_sha256(db) == before
    assert not _backup_files(db.parent)
    assert not list(db.parent.glob("*.tmp"))


def test_p2_70_migrating_a_current_journal_changes_nothing_but_the_epoch(tmp_path: Path) -> None:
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
    assert snapshots.meta_row(db) == meta  # applied_at not rewritten: no DDL, no metadata change
    assert snapshots.object_names(db) == names
    assert not _backup_files(tmp_path)
    assert snapshots.lease_row(db)["epoch"] == 2
    snapshots.verify_version(db, LATEST)
    assert_valid(db, expect_epoch=2, legacy_compensation_rows=True)


def test_p2_71_foreign_keys_are_enforced_after_migration(v1_journal: V1Fixture) -> None:
    assert run_cli("journal", "migrate", "--db", v1_journal.path).returncode == 0
    with Journal.open(v1_journal.path) as journal:
        assert journal.connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(Exception, match="FOREIGN KEY"), journal.write() as conn:
            conn.execute(
                "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
                "VALUES ('ghost', 't1', 1, 'RESTART_IN_DOUBT', 'now')"
            )
        count = journal.connection.execute("SELECT COUNT(*) FROM journal_events WHERE call_id = 'ghost'").fetchone()[0]
        assert count == 0
        # The version 2 event type (and the version 3 one, see P3-09) is accepted for a real call.
        with journal.write() as conn:
            conn.execute(
                "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
                "VALUES ('c-intent', 't1', 2, 'RESTART_IN_DOUBT', 'now')"
            )


def test_migrated_journal_keeps_append_only_triggers(v1_journal: V1Fixture) -> None:
    assert run_cli("journal", "migrate", "--db", v1_journal.path).returncode == 0
    with Journal.open(v1_journal.path) as journal:
        for statement in ("UPDATE journal_events SET seq = seq", "DELETE FROM journal_events"):
            with pytest.raises(Exception, match="append-only"):
                journal.connection.execute(statement)


def test_p2_41_migrate_and_verify_are_refused_while_another_process_holds_the_lease(
    v1_journal: V1Fixture, tmp_path: Path
) -> None:
    db = v1_journal.path
    before = Snapshot(v1_journal)
    # The holder takes the same flock a running proxy would (a v1 journal cannot be served by Phase 2).
    holder = os.open(str(db) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for action in ("verify", "migrate"):
            line = assert_one_line_error(run_cli("journal", action, "--db", db))
            assert "lock is held" in line
        assert snapshots.file_sha256(db) == before.sha
        assert not _backup_files(tmp_path)
    finally:
        os.close(holder)
    before.assert_logically_unchanged()
    # And against a current journal that a live Journal holds.
    held = tmp_path / "held" / "journal.sqlite"
    held.parent.mkdir()
    with Journal.open(held):
        for action in ("verify", "migrate"):
            assert "lock is held" in assert_one_line_error(run_cli("journal", action, "--db", held))
    assert not _backup_files(held.parent)


def test_p2_45_two_concurrent_migrations_one_wins_and_one_backup_exists(v1_journal: V1Fixture) -> None:
    db = v1_journal.path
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
    line = assert_one_line_error(loser)
    assert "lock is held" in line
    release.write_text("go")
    result = winner.communicate_result()
    assert result.returncode == 0, result.stderr
    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == v1_journal.epoch + 1
    assert len(_backup_files(db.parent)) == 1
