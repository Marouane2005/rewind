"""P2-80: classification of SQLite exceptions (spec P2-R25, section 8)."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from rewind.errors import (
    JournalCorruptionError,
    JournalError,
    JournalOperationalError,
    MigrationError,
)
from rewind.journal.sqlerrors import classify_migration_failure, classify_sqlite_error

_UNSET: Any = object()


def _make(
    cls: type[sqlite3.Error] = sqlite3.OperationalError,
    *,
    code: Any = _UNSET,
    name: Any = _UNSET,
) -> sqlite3.Error:
    exc = cls("boom")
    if code is not _UNSET:
        exc.sqlite_errorcode = code  # type: ignore[attr-defined]
    if name is not _UNSET:
        exc.sqlite_errorname = name  # type: ignore[attr-defined]
    return exc


CORRUPTION = [11, 26, 779]
OPERATIONAL = [3, 5, 6, 7, 8, 9, 10, 13, 14, 15, 22, 778, 517]


@pytest.mark.parametrize("code", CORRUPTION)
def test_p2_80_corruption_codes(code: int) -> None:
    result = classify_sqlite_error(_make(code=code, name="SQLITE_X"))
    assert type(result) is JournalCorruptionError


@pytest.mark.parametrize("code", OPERATIONAL)
def test_p2_80_operational_codes(code: int) -> None:
    result = classify_sqlite_error(_make(code=code))
    assert type(result) is JournalOperationalError
    assert "operational" in str(result)
    assert "corruption" not in str(result)


@pytest.mark.parametrize(
    ("code", "name"),
    [
        (19, "SQLITE_CONSTRAINT"),
        (1, "SQLITE_ERROR"),
        (19, _UNSET),
        ("bad", _UNSET),
        (None, "SQLITE_UNKNOWN"),
        (_UNSET, _UNSET),
        (True, _UNSET),
        (_UNSET, "SQLITE_NOT_A_CODE"),
    ],
)
def test_p2_80_unclassified(code: Any, name: Any) -> None:
    result = classify_sqlite_error(_make(code=code, name=name))
    assert type(result) is JournalError
    assert "unclassified SQLite error" in str(result)
    assert "corruption" not in str(result)


def test_p2_80_unclassified_names_the_code_when_the_name_is_absent() -> None:
    assert "sqlite_errorcode=19" in str(classify_sqlite_error(_make(code=19)))
    assert "SQLITE_CONSTRAINT" in str(classify_sqlite_error(_make(code=19, name="SQLITE_CONSTRAINT")))


@pytest.mark.parametrize("code", [_UNSET, "bad", None])
def test_p2_80_name_only_full_is_operational(code: Any) -> None:
    result = classify_sqlite_error(_make(code=code, name="SQLITE_FULL"))
    assert type(result) is JournalOperationalError
    assert "SQLITE_FULL" in str(result)


def test_p2_80_name_only_extended_name_uses_its_primary_prefix() -> None:
    assert type(classify_sqlite_error(_make(name="SQLITE_IOERR_WRITE"))) is JournalOperationalError
    assert type(classify_sqlite_error(_make(sqlite3.DatabaseError, name="SQLITE_CORRUPT_INDEX"))) is (
        JournalCorruptionError
    )
    assert type(classify_sqlite_error(_make(sqlite3.DatabaseError, name="SQLITE_NOTADB"))) is JournalCorruptionError


def test_p2_80_programming_error_is_unclassified() -> None:
    assert type(classify_sqlite_error(sqlite3.ProgrammingError("misuse"))) is JournalError


def test_p2_80_extended_code_masks_to_the_primary_code() -> None:
    # 778 is SQLITE_IOERR_WRITE; the name is reported as given.
    result = classify_sqlite_error(_make(code=778, name="SQLITE_IOERR_WRITE"))
    assert type(result) is JournalOperationalError
    assert "SQLITE_IOERR_WRITE" in str(result)


def test_p2_80_message_is_one_line() -> None:
    exc = sqlite3.OperationalError("first\nsecond")
    exc.sqlite_errorcode = 5  # type: ignore[attr-defined]
    assert "\n" not in str(classify_sqlite_error(exc))


# --- inside migration -----------------------------------------------------


def test_p2_72_migration_operational_is_migration_error_with_category() -> None:
    result = classify_migration_failure(_make(code=778, name="SQLITE_IOERR_WRITE"))
    assert type(result) is MigrationError
    assert result.category == "operational"
    assert "MigrationError" in str(result)
    assert "SQLITE_IOERR_WRITE" in str(result)


@pytest.mark.parametrize("code", [11, 26])
def test_p2_73_migration_corruption_stays_corruption(code: int) -> None:
    result = classify_migration_failure(_make(sqlite3.DatabaseError, code=code, name="SQLITE_CORRUPT"))
    assert type(result) is JournalCorruptionError


@pytest.mark.parametrize(
    "exc",
    [
        _make(code=1, name="SQLITE_ERROR"),
        _make(code=19, name="SQLITE_CONSTRAINT"),
        _make(),
        RuntimeError("not sqlite"),
    ],
)
def test_p2_72_migration_other_failures_are_category_migration(exc: Exception) -> None:
    result = classify_migration_failure(exc)
    assert type(result) is MigrationError
    assert result.category == "migration"
    assert "corruption" not in str(result)
    assert "operational" not in str(result)


@pytest.mark.parametrize(
    ("errno", "label"),
    [(28, "ENOSPC"), (5, "EIO"), (30, "EROFS"), (13, "EACCES"), (1, "EPERM")],
)
def test_p2_74_migration_os_errors_are_operational(errno: int, label: str) -> None:
    result = classify_migration_failure(OSError(errno, "os failure"))
    assert type(result) is MigrationError
    assert result.category == "operational"
    assert label in str(result)


def test_migration_failure_passes_rewind_errors_through() -> None:
    original = JournalCorruptionError("v1 pre-check")
    assert classify_migration_failure(original) is original
