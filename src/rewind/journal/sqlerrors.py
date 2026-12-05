"""Classify SQLite exceptions into journal error types (spec P2-R25).

Only a primary code of ``SQLITE_CORRUPT`` or ``SQLITE_NOTADB`` is reported as
corruption. Operational failures (busy, full, I/O, ...) are never corruption,
and an error whose code cannot be determined is reported as unclassified.
"""

from __future__ import annotations

import errno
import sqlite3

from rewind.errors import (
    JournalCorruptionError,
    JournalError,
    JournalOperationalError,
    MigrationError,
    RewindError,
)

_PRIMARY_NAMES: dict[str, int] = {
    "SQLITE_ERROR": 1,
    "SQLITE_INTERNAL": 2,
    "SQLITE_PERM": 3,
    "SQLITE_ABORT": 4,
    "SQLITE_BUSY": 5,
    "SQLITE_LOCKED": 6,
    "SQLITE_NOMEM": 7,
    "SQLITE_READONLY": 8,
    "SQLITE_INTERRUPT": 9,
    "SQLITE_IOERR": 10,
    "SQLITE_CORRUPT": 11,
    "SQLITE_NOTFOUND": 12,
    "SQLITE_FULL": 13,
    "SQLITE_CANTOPEN": 14,
    "SQLITE_PROTOCOL": 15,
    "SQLITE_EMPTY": 16,
    "SQLITE_SCHEMA": 17,
    "SQLITE_TOOBIG": 18,
    "SQLITE_CONSTRAINT": 19,
    "SQLITE_MISMATCH": 20,
    "SQLITE_MISUSE": 21,
    "SQLITE_NOLFS": 22,
    "SQLITE_AUTH": 23,
    "SQLITE_FORMAT": 24,
    "SQLITE_RANGE": 25,
    "SQLITE_NOTADB": 26,
    "SQLITE_NOTICE": 27,
    "SQLITE_WARNING": 28,
}
_CORRUPTION_CODES = frozenset({11, 26})
_OPERATIONAL_CODES = frozenset({3, 5, 6, 7, 8, 9, 10, 13, 14, 15, 22})
_OS_OPERATIONAL = {
    errno.ENOSPC: "ENOSPC",
    errno.EIO: "EIO",
    errno.EROFS: "EROFS",
    errno.EACCES: "EACCES",
    errno.EPERM: "EPERM",
}


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _primary_code(exc: BaseException) -> tuple[int | None, str]:
    """Return ``(primary code or None, label for messages)``."""

    code = getattr(exc, "sqlite_errorcode", None)
    name = getattr(exc, "sqlite_errorname", None)
    name = name if isinstance(name, str) and name else None
    if isinstance(code, int) and not isinstance(code, bool):
        return code & 0xFF, name or f"sqlite_errorcode={code}"
    if name is not None:
        matches = [prefix for prefix in _PRIMARY_NAMES if name == prefix or name.startswith(prefix + "_")]
        if matches:
            return _PRIMARY_NAMES[max(matches, key=len)], name
    return None, name or ""


def _describe(exc: BaseException, label: str) -> str:
    detail = _one_line(str(exc))
    return f"({label}): {detail}" if label else f": {detail}"


def classify_sqlite_error(exc: sqlite3.Error) -> JournalError:
    """Map a ``sqlite3.Error`` raised outside migration to a journal error."""

    primary, label = _primary_code(exc)
    where = _describe(exc, label)
    if primary in _CORRUPTION_CODES:
        return JournalCorruptionError(f"journal corruption {where}")
    if primary in _OPERATIONAL_CODES:
        return JournalOperationalError(f"journal operational failure {where}")
    return JournalError(f"unclassified SQLite error {where}")


def classify_migration_failure(exc: BaseException) -> RewindError:
    """Map any failure inside backup or migration to its error type.

    Rewind errors pass through unchanged. Confirmed corruption stays
    corruption, operational SQLite and OS failures become a ``MigrationError``
    with category ``operational``, and everything else (including non-SQLite
    exceptions) becomes a ``MigrationError`` with category ``migration``.
    """

    if isinstance(exc, RewindError):
        return exc
    if isinstance(exc, sqlite3.Error):
        primary, label = _primary_code(exc)
        where = _describe(exc, label)
        if primary in _CORRUPTION_CODES:
            return JournalCorruptionError(f"journal corruption {where}")
        if primary in _OPERATIONAL_CODES:
            return MigrationError(f"MigrationError: category=operational {where}", category="operational")
        return MigrationError(f"MigrationError: category=migration {where}", category="migration")
    if isinstance(exc, OSError) and exc.errno in _OS_OPERATIONAL:
        label = _OS_OPERATIONAL[exc.errno]
        return MigrationError(
            f"MigrationError: category=operational ({label}): {_one_line(exc.strerror or str(exc))}",
            category="operational",
        )
    detail = _one_line(str(exc)) or type(exc).__name__
    return MigrationError(f"MigrationError: category=migration: {detail}", category="migration")
