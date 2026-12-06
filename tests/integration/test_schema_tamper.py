"""P2-36 (tampered current version) and P2-67 (tampered version 1, migration refused)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import violations
from tests.support.tamper import CASES, apply_tamper
from tests.support.v1_fixture import V1Fixture

from rewind.errors import JournalCorruptionError
from rewind.journal.store import Journal


@pytest.fixture(scope="module")
def current_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("current-template") / "journal.sqlite"
    with Journal.open(db):
        pass
    return db


@pytest.mark.parametrize("case", CASES)
def test_p2_36_every_tamper_case_is_corruption_on_a_current_journal(
    case: str, current_template: Path, tmp_path: Path
) -> None:
    db = tmp_path / "journal.sqlite"
    shutil.copy2(current_template, db)
    apply_tamper(db, case)
    before = snapshots.file_sha256(db)
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
    line = assert_one_line_error(run_cli("journal", "verify", "--db", db))
    assert "Traceback" not in line
    assert snapshots.file_sha256(db) == before  # refused and not repaired
    assert violations(db) == {("I10", ("3",))} or case == "drop-schema_meta"
    if case == "drop-schema_meta":
        assert violations(db) == {("I10", ("None",))}


def _has_v1_leftovers(db: Path) -> bool:
    names = snapshots.object_names(db)
    return any(name.endswith(("_v1", "_v2")) for name in names)


@pytest.mark.parametrize("case", CASES)
def test_p2_67_tampered_v1_journal_is_not_migrated(case: str, v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    apply_tamper(db, case)
    before = snapshots.file_sha256(db)
    with pytest.raises(JournalCorruptionError):
        Journal.open(db, migrate=True)
    line = assert_one_line_error(run_cli("journal", "migrate", "--db", db))
    assert "Traceback" not in line
    assert snapshots.file_sha256(db) == before
    assert not list(db.parent.glob("*backup*"))
    assert not _has_v1_leftovers(db)
    expected = ("None",) if case == "drop-schema_meta" else ("1",)
    assert violations(db) == {("I10", expected)}
    if case != "drop-schema_meta":
        assert snapshots.declared_version(db) == 1


def test_p2_67_unreadable_file_is_not_migrated(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    db.write_bytes(b"not a database" * 64)
    before = snapshots.file_sha256(db)
    assert run_cli("journal", "migrate", "--db", db).returncode == 2
    assert snapshots.file_sha256(db) == before
    assert not list(tmp_path.glob("*backup*"))
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(db).execute("SELECT * FROM sqlite_master").fetchall()
