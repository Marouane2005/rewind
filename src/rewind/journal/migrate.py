"""Forward-only migration of a journal to the latest schema version (Phase 2 spec S2, Phase 3 spec P3-R4).

Sequence, all under the single-writer ``flock``: read the declared version,
verify the journal as that version, write and publish the backup, then run one
``BEGIN IMMEDIATE`` transaction that changes the schema, verifies the result
against the latest reference, installs the new lease epoch and commits.
Any failure rolls the whole transaction back; nothing is ever repaired.

The steps are a table keyed by source version. A version 1 journal runs the
version 1 to 2 statements, then 2 to 3, then 3 to 4 in the same transaction,
so one command always reaches the latest version and no intermediate version
is ever visible to another connection (UD-25).

The two tables that change (``schema_meta`` and ``journal_events``) are not
foreign key parents, so they are rebuilt by renaming the old table away and
creating the new one from the exact reference text. Renaming a new table into
place instead would leave a quoted name in ``sqlite_master`` and break the
fingerprint comparison (Phase 2 spec 5.3).
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rewind.errors import JournalCorruptionError, MigrationError
from rewind.journal.backup import create_backup, leftover_temporaries
from rewind.journal.integrity import (
    LATEST_SCHEMA_VERSION,
    build_reference_connection,
    schema_statements,
    verify_connection,
)
from rewind.journal.sqlerrors import classify_migration_failure, classify_sqlite_error
from rewind.journal.timeutil import utc_now

if TYPE_CHECKING:
    from rewind.journal.store import Journal

_EVENT_COLUMNS = "event_id, call_id, tx_id, seq, event_type, evidence_kind, payload_sha256, created_at"
_CREATE = re.compile(r"^\s*CREATE\s+(?:UNIQUE\s+)?(TABLE|INDEX|TRIGGER)\s+(\w+)", re.IGNORECASE)


@dataclass(frozen=True)
class MigrationResult:
    from_version: int
    to_version: int
    epoch_before: int
    epoch_after: int
    backup_path: Path | None
    applied_at: str | None
    warnings: tuple[str, ...]
    already_current: bool = False
    fence_token: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Step:
    sql: str
    params: tuple[Any, ...] = ()


def _ddl(version: int) -> dict[tuple[str, str], str]:
    ddl: dict[tuple[str, str], str] = {}
    for statement in schema_statements(version):
        match = _CREATE.match(statement)
        if match is not None:
            ddl[(match.group(1).upper(), match.group(2))] = statement
    return ddl


def version_1_to_2_steps(applied_at: str) -> list[Step]:
    """The statements that turn a verified version 1 journal into version 2."""

    return _rebuild_steps(1, 2, applied_at)


def version_2_to_3_steps(applied_at: str) -> list[Step]:
    """The statements that turn a verified version 2 journal into version 3 (the same two tables)."""

    return _rebuild_steps(2, 3, applied_at)


def version_3_to_4_steps(applied_at: str) -> list[Step]:
    """The statements that turn a verified version 3 journal into version 4 (Phase 5 spec P5-R6).

    ``schema_meta`` is rebuilt for its new CHECK, ``compensation_events`` is new, and the snapshot trigger is
    replaced by the set-once version. ``compensation_calls`` is a foreign key parent and is not rebuilt.
    """

    ddl = _ddl(4)
    return [
        Step("ALTER TABLE schema_meta RENAME TO schema_meta_v3"),
        Step(ddl[("TABLE", "schema_meta")]),
        Step(
            "INSERT INTO schema_meta (id, schema_version, applied_at) SELECT id, 4, ? FROM schema_meta_v3",
            (applied_at,),
        ),
        Step("DROP TABLE schema_meta_v3"),
        Step(ddl[("TABLE", "compensation_events")]),
        Step(ddl[("INDEX", "idx_compensation_events_parent")]),
        Step(ddl[("TRIGGER", "prevent_compensation_events_update")]),
        Step(ddl[("TRIGGER", "prevent_compensation_events_delete")]),
        Step("DROP TRIGGER prevent_compensation_snapshot_update"),
        Step(ddl[("TRIGGER", "prevent_compensation_snapshot_update")]),
    ]


def _rebuild_steps(source: int, target: int, applied_at: str) -> list[Step]:
    """Rename ``journal_events`` and ``schema_meta`` away and recreate them from the ``target`` text."""

    ddl = _ddl(target)
    old = f"_v{source}"
    return [
        Step(f"ALTER TABLE journal_events RENAME TO journal_events{old}"),
        Step("DROP TRIGGER prevent_journal_events_update"),
        Step("DROP TRIGGER prevent_journal_events_delete"),
        Step("DROP INDEX idx_journal_events_call"),
        Step(ddl[("TABLE", "journal_events")]),
        Step(f"INSERT INTO journal_events ({_EVENT_COLUMNS}) SELECT {_EVENT_COLUMNS} FROM journal_events{old}"),
        Step(f"DROP TABLE journal_events{old}"),
        Step(ddl[("INDEX", "idx_journal_events_call")]),
        Step(ddl[("TRIGGER", "prevent_journal_events_update")]),
        Step(ddl[("TRIGGER", "prevent_journal_events_delete")]),
        Step(f"ALTER TABLE schema_meta RENAME TO schema_meta{old}"),
        Step(ddl[("TABLE", "schema_meta")]),
        Step(
            f"INSERT INTO schema_meta (id, schema_version, applied_at) SELECT id, {target}, ? FROM schema_meta{old}",
            (applied_at,),
        ),
        Step(f"DROP TABLE schema_meta{old}"),
    ]


# Source version -> the statements from that version to the next one. A journal runs every entry from its own
# version up to the latest, in one transaction.
_STEP_TABLE = {1: version_1_to_2_steps, 2: version_2_to_3_steps, 3: version_3_to_4_steps}


def migration_steps(from_version: int, applied_at: str) -> list[Step]:
    """Every statement that takes a verified ``from_version`` journal to the latest version."""

    if from_version not in _STEP_TABLE or from_version >= LATEST_SCHEMA_VERSION:
        raise MigrationError(f"MigrationError: category=migration: no migration path from version {from_version}")
    steps: list[Step] = []
    for version in range(from_version, LATEST_SCHEMA_VERSION):
        steps.extend(_STEP_TABLE[version](applied_at))
    return steps


def run_migration(journal: Journal, from_version: int) -> MigrationResult:
    """Back up and migrate. Returns the outcome; ``journal`` is left holding the lease."""

    if from_version not in _STEP_TABLE or from_version >= LATEST_SCHEMA_VERSION:
        raise MigrationError(f"MigrationError: category=migration: no migration path from version {from_version}")
    assert journal.db_path is not None
    conn = journal.connection
    warnings = tuple(
        f"leftover temporary backup file from an interrupted run was not deleted: {path}"
        for path in leftover_temporaries(journal.db_path)
    )
    epoch_before = _precheck(conn, from_version)
    backup = create_backup(conn, journal.db_path, epoch=epoch_before, version=from_version)
    applied_at = utc_now()
    token = _migrate_transaction(journal, conn, from_version, epoch_before, applied_at)
    return MigrationResult(
        from_version=from_version,
        to_version=LATEST_SCHEMA_VERSION,
        epoch_before=epoch_before,
        epoch_after=epoch_before + 1,
        backup_path=backup,
        applied_at=applied_at,
        warnings=warnings,
        fence_token=token,
    )


def _precheck(conn: sqlite3.Connection, version: int) -> int:
    """Verify as the source version before anything is written, so a damaged journal gets no backup."""

    reference = build_reference_connection(version)
    try:
        verify_connection(conn, reference, version)
        row = conn.execute("SELECT epoch FROM proxy_leases WHERE id = 1").fetchone()
    except sqlite3.Error as exc:
        raise classify_sqlite_error(exc) from exc
    finally:
        reference.close()
    return int(row[0])


def _migrate_transaction(
    journal: Journal, conn: sqlite3.Connection, from_version: int, epoch_before: int, applied_at: str
) -> str:
    token = secrets.token_hex(32)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _verify_source(conn, from_version, epoch_before)
        steps = migration_steps(from_version, applied_at)
        for index, step in enumerate(steps):
            _execute_step(conn, index, step.sql, step.params)
        _verify_latest(conn)
        _execute_step(
            conn, len(steps), _LEASE_UPDATE, (token, journal.lock_dev, journal.lock_ino, os.getpid(), applied_at)
        )
        _check_lease(conn, epoch_before + 1, token)
        _commit(conn)
    except BaseException as exc:
        _rollback_quietly(conn)
        if isinstance(exc, Exception):
            raise classify_migration_failure(exc) from exc
        raise
    return token


_LEASE_UPDATE = """
    UPDATE proxy_leases
       SET epoch = epoch + 1,
           fence_token = ?,
           lock_dev = ?,
           lock_ino = ?,
           holder_pid = ?,
           acquired_at = ?
     WHERE id = 1
"""


def _verify_source(conn: sqlite3.Connection, version: int, epoch_before: int) -> None:
    reference = build_reference_connection(version)
    try:
        verify_connection(conn, reference, version)
    finally:
        reference.close()
    row = conn.execute("SELECT epoch FROM proxy_leases WHERE id = 1").fetchone()
    if int(row[0]) != epoch_before:
        raise MigrationError("MigrationError: category=migration: the lease epoch changed during migration")


def _execute_step(conn: sqlite3.Connection, index: int, sql: str, params: tuple[Any, ...]) -> None:
    """Run one statement. ``index`` names the statement for fault-injection tests."""

    conn.execute(sql, params)


def _verify_latest(conn: sqlite3.Connection) -> None:
    """The migrated database must verify exactly like a freshly bootstrapped latest-version database."""

    reference = build_reference_connection(LATEST_SCHEMA_VERSION)
    try:
        verify_connection(conn, reference, LATEST_SCHEMA_VERSION)
    except JournalCorruptionError as exc:
        raise MigrationError(
            f"MigrationError: category=migration: version {LATEST_SCHEMA_VERSION} verification failed: {exc}",
            category="migration",
        ) from exc
    finally:
        reference.close()


def _check_lease(conn: sqlite3.Connection, epoch: int, token: str) -> None:
    row = conn.execute("SELECT epoch, fence_token FROM proxy_leases WHERE id = 1").fetchone()
    if row is None or int(row[0]) != epoch or row[1] != token:
        raise MigrationError("MigrationError: category=migration: failed to install the new lease")


def _commit(conn: sqlite3.Connection) -> None:
    conn.execute("COMMIT")


def _rollback_quietly(conn: sqlite3.Connection) -> None:
    # The original failure is what the caller must see; closing the connection
    # rolls back anything that this ROLLBACK could not.
    try:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass
