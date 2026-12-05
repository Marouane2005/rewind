"""Forward-only migration of a journal from schema version 1 to version 2 (spec S2).

Sequence, all under the single-writer ``flock``: read the declared version,
verify the journal as version 1, write and publish the backup, then run one
``BEGIN IMMEDIATE`` transaction that changes the schema, verifies the result
against the version 2 reference, installs the new lease epoch and commits.
Any failure rolls the whole transaction back; nothing is ever repaired.

The two tables that change (``schema_meta`` and ``journal_events``) are not
foreign key parents, so they are rebuilt by renaming the old table away and
creating the new one from the exact version 2 text. Renaming a new table into
place instead would leave a quoted name in ``sqlite_master`` and break the
fingerprint comparison (spec 5.3).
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


def _version_2_ddl() -> dict[tuple[str, str], str]:
    ddl: dict[tuple[str, str], str] = {}
    for statement in schema_statements(2):
        match = _CREATE.match(statement)
        if match is not None:
            ddl[(match.group(1).upper(), match.group(2))] = statement
    return ddl


def version_1_to_2_steps(applied_at: str) -> list[Step]:
    """The statements that turn a verified version 1 journal into version 2."""

    ddl = _version_2_ddl()
    return [
        Step("ALTER TABLE journal_events RENAME TO journal_events_v1"),
        Step("DROP TRIGGER prevent_journal_events_update"),
        Step("DROP TRIGGER prevent_journal_events_delete"),
        Step("DROP INDEX idx_journal_events_call"),
        Step(ddl[("TABLE", "journal_events")]),
        Step(f"INSERT INTO journal_events ({_EVENT_COLUMNS}) SELECT {_EVENT_COLUMNS} FROM journal_events_v1"),
        Step("DROP TABLE journal_events_v1"),
        Step(ddl[("INDEX", "idx_journal_events_call")]),
        Step(ddl[("TRIGGER", "prevent_journal_events_update")]),
        Step(ddl[("TRIGGER", "prevent_journal_events_delete")]),
        Step("ALTER TABLE schema_meta RENAME TO schema_meta_v1"),
        Step(ddl[("TABLE", "schema_meta")]),
        Step(
            "INSERT INTO schema_meta (id, schema_version, applied_at) SELECT id, 2, ? FROM schema_meta_v1",
            (applied_at,),
        ),
        Step("DROP TABLE schema_meta_v1"),
    ]


def run_migration(journal: Journal, from_version: int) -> MigrationResult:
    """Back up and migrate. Returns the outcome; ``journal`` is left holding the lease."""

    if from_version != 1 or LATEST_SCHEMA_VERSION != 2:
        raise MigrationError(f"MigrationError: category=migration: no migration path from version {from_version}")
    assert journal.db_path is not None
    conn = journal.connection
    warnings = tuple(
        f"leftover temporary backup file from an interrupted run was not deleted: {path}"
        for path in leftover_temporaries(journal.db_path)
    )
    epoch_before = _precheck(conn)
    backup = create_backup(conn, journal.db_path, epoch=epoch_before)
    applied_at = utc_now()
    token = _migrate_transaction(journal, conn, epoch_before, applied_at)
    return MigrationResult(
        from_version=1,
        to_version=2,
        epoch_before=epoch_before,
        epoch_after=epoch_before + 1,
        backup_path=backup,
        applied_at=applied_at,
        warnings=warnings,
        fence_token=token,
    )


def _precheck(conn: sqlite3.Connection) -> int:
    """Verify as version 1 before anything is written, so a damaged journal gets no backup."""

    reference = build_reference_connection(1)
    try:
        verify_connection(conn, reference, 1)
        row = conn.execute("SELECT epoch FROM proxy_leases WHERE id = 1").fetchone()
    except sqlite3.Error as exc:
        raise classify_sqlite_error(exc) from exc
    finally:
        reference.close()
    return int(row[0])


def _migrate_transaction(journal: Journal, conn: sqlite3.Connection, epoch_before: int, applied_at: str) -> str:
    token = secrets.token_hex(32)
    try:
        conn.execute("BEGIN IMMEDIATE")
        _verify_version_1(conn, epoch_before)
        steps = version_1_to_2_steps(applied_at)
        for index, step in enumerate(steps):
            _execute_step(conn, index, step.sql, step.params)
        _verify_version_2(conn)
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


def _verify_version_1(conn: sqlite3.Connection, epoch_before: int) -> None:
    reference = build_reference_connection(1)
    try:
        verify_connection(conn, reference, 1)
    finally:
        reference.close()
    row = conn.execute("SELECT epoch FROM proxy_leases WHERE id = 1").fetchone()
    if int(row[0]) != epoch_before:
        raise MigrationError("MigrationError: category=migration: the lease epoch changed during migration")


def _execute_step(conn: sqlite3.Connection, index: int, sql: str, params: tuple[Any, ...]) -> None:
    """Run one statement. ``index`` names the statement for fault-injection tests."""

    conn.execute(sql, params)


def _verify_version_2(conn: sqlite3.Connection) -> None:
    """The migrated database must verify exactly like a freshly bootstrapped version 2 database."""

    reference = build_reference_connection(2)
    try:
        verify_connection(conn, reference, 2)
    except JournalCorruptionError as exc:
        raise MigrationError(
            f"MigrationError: category=migration: version 2 verification failed: {exc}",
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
