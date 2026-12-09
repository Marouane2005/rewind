"""Opening a journal fails closed with a ``JournalError``, never a raw OS error."""

from __future__ import annotations

import os
import sqlite3
import stat
from pathlib import Path

import pytest

from rewind.errors import JournalCorruptionError, JournalError, JournalOperationalError, LeaseBusyError
from rewind.journal import store
from rewind.journal.store import Journal, effective_compensation


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_new_database_and_lock_are_private(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db) as journal:
        assert journal.epoch == 1
        assert _mode(db) == 0o600
        assert _mode(Path(str(db) + ".lock")) == 0o600


def test_close_releases_the_lease(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    first = Journal.open(db)
    with pytest.raises(LeaseBusyError):
        Journal.open(db)
    first.close()
    first.close()  # closing twice is harmless
    with Journal.open(db) as second:
        assert second.epoch == 2


def test_missing_database_without_create(tmp_path: Path) -> None:
    with pytest.raises(JournalError, match="does not exist"):
        Journal.open(tmp_path / "absent.sqlite", create=False)
    assert not (tmp_path / "absent.sqlite").exists()


def test_missing_parent_directory_is_not_created(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "journal.sqlite"
    with pytest.raises(JournalError, match="directory does not exist"):
        Journal.open(target)
    assert not target.parent.exists()


def test_directory_in_place_of_database(tmp_path: Path) -> None:
    (tmp_path / "journal.sqlite").mkdir()
    with pytest.raises(JournalError, match="not a file"):
        Journal.open(tmp_path / "journal.sqlite")


def test_damaged_database_is_kept(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    db.write_bytes(b"this is not sqlite\n" * 64)
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
    assert db.read_bytes().startswith(b"this is not sqlite")


def test_foreign_database_is_rejected_not_adopted(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE unrelated (id INTEGER)")
    conn.commit()
    conn.close()
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
    conn = sqlite3.connect(db)
    names = [row[0] for row in conn.execute("SELECT name FROM sqlite_master")]
    conn.close()
    assert names == ["unrelated"]


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory permissions")
def test_unwritable_directory_raises_journal_error(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        with pytest.raises(JournalError, match="Permission denied") as info:
            Journal.open(locked / "journal.sqlite")
        assert isinstance(info.value.__cause__, PermissionError)
    finally:
        locked.chmod(0o755)


def test_sqlite_open_failure_is_wrapped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> sqlite3.Connection:
        error = sqlite3.OperationalError("unable to open database file")
        error.sqlite_errorcode = 14  # SQLITE_CANTOPEN
        error.sqlite_errorname = "SQLITE_CANTOPEN"
        raise error

    monkeypatch.setattr(store.sqlite3, "connect", refuse)
    # Spec P2-R25: SQLITE_CANTOPEN is an operational failure, not a bare JournalError.
    with pytest.raises(JournalOperationalError, match="unable to open database file"):
        Journal.open(tmp_path / "journal.sqlite")
    monkeypatch.undo()
    # The lock from the failed attempt was released.
    with Journal.open(tmp_path / "journal.sqlite") as journal:
        assert journal.epoch == 1


def test_status_does_not_expose_the_fence_token(journal: Journal) -> None:
    status = journal.status()
    assert journal.token is not None
    assert journal.token not in repr(status)
    assert status["guarantees"] == {
        "exactly_once": False,
        "automatic_retry": False,
        "automatic_compensation": False,
        "compensation_execution": "operator-run",
    }


def test_effective_compensation_requires_an_existing_row(journal: Journal) -> None:
    with pytest.raises(JournalError, match="does not exist"):
        effective_compensation(journal.connection, "missing")


def test_closed_journal_refuses_writes(tmp_path: Path) -> None:
    journal = Journal.open(tmp_path / "journal.sqlite")
    journal.close()
    with pytest.raises(JournalError, match="closed"), journal.write():
        pass
