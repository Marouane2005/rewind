"""Failure and crash behaviour of the migration (P2-64, P2-65, P2-72, P2-73)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched
from tests.support.migration_checks import Snapshot
from tests.support.v1_fixture import V1Fixture

from rewind.journal.integrity import LATEST_SCHEMA_VERSION as LATEST
from rewind.journal.migrate import migration_steps

# One transaction takes version 1 to the latest version (Phase 3 UD-25): the v1 to v2 statements, the
# v2 to v3 statements, the v3 to v4 statements, then the lease update.
STEP_COUNT = len(migration_steps(1, "x")) + 1
STEP_INDEXES = list(range(STEP_COUNT))
TXN_POINTS: list[tuple[str, int | None]] = [
    *((f"statement-{k}", k) for k in STEP_INDEXES),
    ("before-final-verification", None),
    ("before-commit", None),
]
CLOCK = Fault("rewind.journal.backup:backup_timestamp", "constant", params={"value": "20260101T000000Z"})
IOERR = {"class": "sqlite3.OperationalError", "sqlite_errorcode": 778, "sqlite_errorname": "SQLITE_IOERR_WRITE"}


def _at(label: str, index: int | None, action: str, params: dict[str, Any], when: str = "before") -> Fault:
    if index is not None:
        return Fault("rewind.journal.migrate:_execute_step", action, when, 1, index, params)
    target = "_verify_latest" if label == "before-final-verification" else "_commit"
    return Fault(f"rewind.journal.migrate:{target}", action, when, None, None, params)


def _backups(db: Path) -> list[Path]:
    return sorted(db.parent.glob("*.v1-backup-*"))


@pytest.mark.parametrize(("label", "index"), TXN_POINTS)
def test_p2_64_operational_failure_rolls_back_and_keeps_the_backup(
    v1_journal: V1Fixture, label: str, index: int | None
) -> None:
    before = Snapshot(v1_journal)
    completed = run_launched(
        ["journal", "migrate", "--db", v1_journal.path],
        [CLOCK, _at(label, index, "raise", IOERR)],
    )
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=operational" in line and "SQLITE_IOERR_WRITE" in line
    assert "corruption" not in line
    before.assert_byte_unchanged()
    assert len(_backups(v1_journal.path)) == 1  # published before the transaction, never removed
    snapshots.verify_version(_backups(v1_journal.path)[0], 1)


@pytest.mark.parametrize(
    "params",
    [
        {"class": "sqlite3.OperationalError", "sqlite_errorcode": 1, "sqlite_errorname": "SQLITE_ERROR"},
        {"class": "sqlite3.IntegrityError", "sqlite_errorcode": 19, "sqlite_errorname": "SQLITE_CONSTRAINT_CHECK"},
        {"class": "RuntimeError", "message": "unexpected"},
    ],
    ids=["sqlite-error", "constraint-error", "non-sqlite"],
)
@pytest.mark.parametrize(("label", "index"), TXN_POINTS)
def test_p2_72_other_failures_are_category_migration(
    v1_journal: V1Fixture, label: str, index: int | None, params: dict[str, Any]
) -> None:
    before = Snapshot(v1_journal)
    completed = run_launched(
        ["journal", "migrate", "--db", v1_journal.path],
        [CLOCK, _at(label, index, "raise", params)],
    )
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line
    assert "operational" not in line and "corruption" not in line
    if params["class"] == "sqlite3.OperationalError":
        assert "SQLITE_ERROR" in line
    before.assert_byte_unchanged()
    assert len(_backups(v1_journal.path)) == 1


_TAMPERS = {
    "TABLE journal_events": ("NOT NULL", ""),
    "INDEX idx_journal_events_call": ("(call_id, tx_id)", "(tx_id, call_id)"),
    "TRIGGER prevent_journal_events_update": ("append-only", "appendonly"),
    "TRIGGER prevent_journal_events_delete": ("append-only", "appendonly"),
    "TABLE schema_meta": ("NOT NULL", ""),
}


@pytest.mark.parametrize("kind", list(_TAMPERS))
def test_p2_72_c_a_final_statement_that_does_not_match_the_reference_is_rejected(
    v1_journal: V1Fixture, kind: str
) -> None:
    steps = migration_steps(1, "x")
    # The last matching statement is the latest version's text: an earlier one is replaced again before the check.
    index = max(i for i, step in enumerate(steps) if step.sql.lstrip().upper().startswith("CREATE " + kind.upper()))
    old, new = _TAMPERS[kind]
    before = Snapshot(v1_journal)
    fault = Fault(
        "rewind.journal.migrate:_execute_step", "rewrite", "before", 1, index, {"index": 2, "old": old, "new": new}
    )
    completed = run_launched(["journal", "migrate", "--db", v1_journal.path], [CLOCK, fault])
    line = assert_one_line_error(completed)
    assert "MigrationError" in line and "category=migration" in line
    assert "corruption" not in line.replace("verification failed", "")  # never reported as corruption
    before.assert_byte_unchanged()


@pytest.mark.parametrize("index", [0, STEP_COUNT // 2, STEP_COUNT - 1])
def test_p2_73_sqlite_corruption_during_migration_is_corruption(v1_journal: V1Fixture, index: int) -> None:
    before = Snapshot(v1_journal)
    params = {"class": "sqlite3.DatabaseError", "sqlite_errorcode": 11, "sqlite_errorname": "SQLITE_CORRUPT"}
    completed = run_launched(
        ["journal", "migrate", "--db", v1_journal.path],
        [CLOCK, _at("", index, "raise", params)],
    )
    line = assert_one_line_error(completed)
    assert "journal corruption" in line and "SQLITE_CORRUPT" in line
    assert "MigrationError" not in line
    before.assert_byte_unchanged()
    assert len(_backups(v1_journal.path)) == 1


BACKUP_KILL_POINTS = [
    ("after-temp-file", "rewind.journal.backup:_create_temp_file"),
    ("after-copy", "rewind.journal.backup:_copy_database"),
    ("after-flush", "rewind.journal.backup:_flush_file"),
    ("after-link", "rewind.journal.backup:_publish"),
]


@pytest.mark.parametrize(
    ("label", "fault"),
    [
        *((label, Fault(target, "kill", "after")) for label, target in BACKUP_KILL_POINTS),
        *((label, _at(label, index, "kill", {})) for label, index in TXN_POINTS),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_p2_65_a_killed_migration_leaves_a_version_1_journal_that_can_be_migrated_again(
    v1_journal: V1Fixture, label: str, fault: Fault
) -> None:
    db = v1_journal.path
    epoch = v1_journal.epoch
    before = Snapshot(v1_journal)
    killed = run_launched(["journal", "migrate", "--db", db], [CLOCK, fault])
    assert killed.returncode == -9, (killed.returncode, killed.stderr)  # a real SIGKILL

    before.assert_logically_unchanged()  # (1) read with the read-only helpers only
    backup_phase = label in {name for name, _ in BACKUP_KILL_POINTS}

    verified = run_cli("journal", "verify", "--db", db)  # (2) an independent open
    assert verified.returncode == 0, verified.stderr
    assert "schema_version: 1" in verified.stdout and "migration_required: true" in verified.stdout
    assert snapshots.preserved_digests(db) == before.digests
    assert snapshots.lease_row(db)["epoch"] == epoch + 1
    assert_valid(db, expect_epoch=epoch + 1, legacy_compensation_rows=True)

    again = run_launched(["journal", "migrate", "--db", db], [CLOCK])  # (3)
    assert again.returncode == 0, again.stderr
    assert f"schema_version: {LATEST}" in again.stdout
    assert f"lease_epoch: {epoch + 2}" in again.stdout
    snapshots.verify_version(db, LATEST)
    assert snapshots.preserved_digests(db) == before.digests
    assert_valid(db, expect_epoch=epoch + 2, legacy_compensation_rows=True)
    leftovers = list(db.parent.glob("*.tmp"))
    if backup_phase:
        assert leftovers, "the interrupted backup left a temporary file"
        assert "leftover temporary backup file" in again.stderr  # reported, and not deleted
    else:
        assert not leftovers
