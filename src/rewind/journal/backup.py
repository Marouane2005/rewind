"""Mandatory pre-migration backup (Phase 2 spec P2-R14, Phase 3 spec P3-R4).

The copy is written to a new private temporary file with the SQLite online
backup API, flushed, verified through a read-only connection, and only then
published with ``link(2)``, which cannot replace an existing file. Each step is
its own function so that tests can fail or kill the process between steps.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import os
import secrets
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from rewind.errors import MigrationError
from rewind.journal.integrity import build_reference_connection, verify_connection
from rewind.journal.sqlerrors import classify_migration_failure

# Tables whose content the backup must reproduce exactly: the seven tables a
# migration never changes, plus the lease and metadata rows.
COMPARED_TABLES = (
    "transactions",
    "proxy_sessions",
    "tool_calls",
    "journal_events",
    "compensation_calls",
    "compensation_adjustments",
    "operator_resolutions",
    "proxy_leases",
    "schema_meta",
)


def backup_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def backup_target(db_path: Path, *, epoch: int, version: int) -> Path:
    """The backup name carries the schema version of the journal as found (``.v1-backup-``, ``.v2-backup-``)."""

    return db_path.with_name(f"{db_path.name}.v{version}-backup-{backup_timestamp()}-e{epoch}")


def leftover_temporaries(db_path: Path) -> list[Path]:
    """Temporary backup files left by an interrupted run. They are reported, never deleted."""

    return sorted(db_path.parent.glob(f"{db_path.name}.v*-backup-*.tmp"))


def create_backup(source: sqlite3.Connection, db_path: Path, *, epoch: int, version: int) -> Path:
    """Write, verify and publish the backup. Return its path.

    On any failure the files this call created are removed and the failure is
    raised as the migration error type that spec P2-R25 assigns to it.
    """

    target = backup_target(db_path, epoch=epoch, version=version)
    temporary = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    created: list[Path] = []
    try:
        _check_target_is_free(target)
        _create_temp_file(temporary)
        created.append(temporary)
        _copy_database(source, temporary)
        _flush_file(temporary)
        _verify_backup(source, temporary, version)
        _publish(temporary, target)
        created.append(target)
        _finish_publish(temporary, target)
    except BaseException as exc:
        _remove_created(temporary, created)
        if isinstance(exc, Exception):
            raise classify_migration_failure(exc) from exc
        raise
    return target


def _check_target_is_free(target: Path) -> None:
    # lexists: a dangling or live symbolic link is an existing entry and is never followed.
    if os.path.lexists(target):
        raise MigrationError(
            f"MigrationError: category=migration: backup target already exists: {target}",
            category="migration",
        )


def _create_temp_file(path: Path) -> None:
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
    os.close(os.open(path, flags, 0o600))


def _copy_database(source: sqlite3.Connection, path: Path) -> None:
    destination = sqlite3.connect(path, isolation_level=None)
    try:
        source.backup(destination)
        # A self-contained single file: no -wal or -shm is needed to read the backup.
        destination.execute("PRAGMA journal_mode=DELETE")
    finally:
        destination.close()


def _fsync_fd(fd: int) -> None:
    os.fsync(fd)
    if sys.platform == "darwin" and hasattr(fcntl, "F_FULLFSYNC"):
        fcntl.fcntl(fd, fcntl.F_FULLFSYNC)


def _flush_file(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        _fsync_fd(fd)
    finally:
        os.close(fd)


def _table_digest(conn: sqlite3.Connection, table: str) -> str:
    digest = hashlib.sha256()
    for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
        digest.update(repr(tuple(row)).encode())
    return digest.hexdigest()


def _verify_backup(source: sqlite3.Connection, path: Path, version: int) -> None:
    """The copy must verify exactly as the source version and hold the source's rows."""

    copy = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, isolation_level=None)
    reference = build_reference_connection(version)
    try:
        verify_connection(copy, reference, version)
        for table in COMPARED_TABLES:
            if _table_digest(copy, table) != _table_digest(source, table):
                raise MigrationError(
                    f"MigrationError: category=migration: backup content differs from the journal in {table}",
                    category="migration",
                )
    finally:
        reference.close()
        copy.close()


def _publish(temporary: Path, target: Path) -> None:
    """Link the verified copy to its final name. Fails if the name appeared meanwhile."""

    try:
        os.link(temporary, target)
    except FileExistsError as exc:
        raise MigrationError(
            f"MigrationError: category=migration: backup target already exists: {target}",
            category="migration",
        ) from exc


def _finish_publish(temporary: Path, target: Path) -> None:
    os.unlink(temporary)
    fd = os.open(target.parent, os.O_RDONLY)
    try:
        _fsync_fd(fd)
    finally:
        os.close(fd)


def _remove_created(temporary: Path, created: list[Path]) -> None:
    for path in created:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
    # SQLite side files that the copy connection may have left next to the temporary file.
    for suffix in ("-wal", "-shm", "-journal"):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(str(temporary) + suffix)
