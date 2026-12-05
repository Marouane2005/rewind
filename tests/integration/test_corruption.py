"""P2-30, P2-31, P2-32 (damaged files), P2-35 (orphan WAL) and the corrupt-page CLI regression."""

from __future__ import annotations

import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.damage import (
    FileState,
    corrupt_freeblock_pointer,
    corrupt_page_type,
    replace_with_random_bytes,
)
from tests.support.invariants import assert_valid

from rewind.errors import JournalCorruptionError
from rewind.journal.store import Journal

CONTRACT = Path(__file__).resolve().parents[2] / "examples" / "contracts" / "echo.yaml"


def _make_journal(db: Path) -> None:
    with Journal.open(db) as journal:
        journal.record_proxy_session(session_id="s1", tx_id="t1")
        journal.record_tool_intent(
            call_id="c1",
            tx_id="t1",
            jsonrpc_id="1",
            tool_name="echo",
            business_key=None,
            business_key_trust=None,
            arguments_sha256=None,
        )


@pytest.fixture
def pristine(tmp_path: Path) -> Path:
    """A cleanly closed v2 journal, kept untouched so that damage comes only from the test."""

    db = tmp_path / "pristine" / "journal.sqlite"
    db.parent.mkdir()
    _make_journal(db)
    return db


def _damaged_copy(pristine: Path, tmp_path: Path) -> Path:
    db = tmp_path / "damaged" / "journal.sqlite"
    db.parent.mkdir()
    shutil.copy2(pristine, db)
    return db


def _proxy_args(db: Path, marker: Path) -> list[str | Path]:
    return [
        "proxy", "--db", db, "--contract", CONTRACT, "--upstream",
        sys.executable, "-c", f"open({str(marker)!r}, 'w')",
    ]  # fmt: skip


def _refused(args: list[str | Path], db: Path, *, needle: str) -> str:
    before = FileState.of(db)
    line = assert_one_line_error(run_cli(*args))
    assert "corruption" in line
    assert needle in line
    assert FileState.of(db) == before  # bytes, size, mtime and the file set
    return line


@pytest.mark.parametrize("command", ["verify", "proxy"])
def test_p2_30_damaged_root_page_is_corruption_not_a_traceback(command: str, pristine: Path, tmp_path: Path) -> None:
    """P2-30: invalid page-type byte; one ``rewind:`` line, exit 2, byte-unchanged, nothing spawned."""

    db = _damaged_copy(pristine, tmp_path)
    corrupt_page_type(db, "tool_calls")
    marker = tmp_path / "upstream-started"
    args = _proxy_args(db, marker) if command == "proxy" else ["journal", "verify", "--db", db]
    _refused(args, db, needle="SQLITE_CORRUPT")
    assert not marker.exists()
    assert_valid(pristine, expect_epoch=1)  # the pristine copy is still valid


def test_p2_30_report_and_init_also_refuse_without_a_traceback(pristine: Path, tmp_path: Path) -> None:
    for index, args in enumerate((["journal", "init"], ["journal", "migrate"], ["report", "schema"])):
        folder = tmp_path / f"case{index}"
        folder.mkdir()
        db = folder / "journal.sqlite"
        shutil.copy2(pristine, db)
        corrupt_page_type(db, "tool_calls")
        _refused([*args, "--db", db], db, needle="SQLITE_CORRUPT")


def test_p2_30_library_raises_the_corruption_error(pristine: Path, tmp_path: Path) -> None:
    db = _damaged_copy(pristine, tmp_path)
    corrupt_page_type(db, "tool_calls")
    before = FileState.of(db)
    with pytest.raises(JournalCorruptionError, match="SQLITE_CORRUPT"):
        Journal.open(db)  # structural verification reads the damaged page; no quick_check needed
    assert FileState.of(db) == before
    # The lease was released by the failed open.
    shutil.copy2(pristine, db)
    with Journal.open(db) as journal:
        assert journal.epoch == 2


def test_p2_31_random_bytes_are_not_a_database(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    replace_with_random_bytes(db)
    assert db.stat().st_size == 64 * 1024
    _refused(["journal", "verify", "--db", db], db, needle="SQLITE_NOTADB")


def test_p2_31_proxy_and_report_refuse_random_bytes(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    replace_with_random_bytes(db)
    marker = tmp_path / "upstream-started"
    _refused(_proxy_args(db, marker), db, needle="SQLITE_NOTADB")
    assert not marker.exists()
    _refused(["report", "schema", "--db", db], db, needle="SQLITE_NOTADB")


def _quick_check(db: Path) -> list[str]:
    conn = snapshots.ro_connect(db)
    try:
        return [str(row[0]) for row in conn.execute("PRAGMA quick_check")]
    finally:
        conn.close()


@pytest.mark.parametrize("command", ["verify", "proxy"])
def test_p2_32_quick_check_catches_damage_that_schema_verification_does_not_read(
    command: str, pristine: Path, tmp_path: Path
) -> None:
    db = _damaged_copy(pristine, tmp_path)
    corrupt_freeblock_pointer(db, "journal_events")
    # Confirm independently: quick_check reports the damage, ordinary reads do not.
    assert _quick_check(db) != ["ok"]
    conn = snapshots.ro_connect(db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM journal_events").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()
    marker = tmp_path / "upstream-started"
    args = _proxy_args(db, marker) if command == "proxy" else ["journal", "verify", "--db", db]
    _refused(args, db, needle="quick_check")
    assert not marker.exists()
    assert _quick_check(pristine) == ["ok"]


def test_p2_32_quick_check_failure_leaves_the_epoch_alone(pristine: Path, tmp_path: Path) -> None:
    db = _damaged_copy(pristine, tmp_path)
    corrupt_freeblock_pointer(db, "journal_events")
    Journal.open(db).close()  # the library default does not pay for quick_check (UD-10 names two commands)
    shutil.copy2(pristine, db)
    corrupt_freeblock_pointer(db, "journal_events")
    for kwargs in ({}, {"allow_older": True}):
        with pytest.raises(JournalCorruptionError, match="quick_check"):
            Journal.open(db, quick_check=True, **kwargs)
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("SELECT epoch FROM proxy_leases").fetchone()[0] == 1
    finally:
        conn.close()


def test_p2_32_other_commands_do_not_pay_for_quick_check(pristine: Path, tmp_path: Path) -> None:
    """UD-10 limits quick_check to ``verify`` and ``proxy``; ``report`` still opens."""

    db = _damaged_copy(pristine, tmp_path)
    corrupt_freeblock_pointer(db, "journal_events")
    completed = run_cli("report", "schema", "--db", db)
    assert completed.returncode == 0, completed.stderr


@pytest.fixture
def orphan_wal(tmp_path: Path) -> tuple[Path, Path]:
    """A main file deleted while its WAL survives (the WAL may hold the only committed evidence)."""

    db = tmp_path / "journal.sqlite"
    _make_journal(db)
    wal = Path(str(db) + "-wal")
    wal.write_bytes(b"\x37\x7f\x06\x82" + b"\x00" * 4096)  # a non-empty WAL with a valid magic
    db.unlink()
    return db, wal


def test_p2_35_init_and_proxy_refuse_to_bootstrap_next_to_an_orphan_wal(
    orphan_wal: tuple[Path, Path], tmp_path: Path
) -> None:
    db, wal = orphan_wal
    wal_before = (wal.read_bytes(), wal.stat().st_mtime_ns)
    marker = tmp_path / "upstream-started"
    for args in (["journal", "init", "--db", db], _proxy_args(db, marker)):
        line = assert_one_line_error(run_cli(*args))
        assert "orphan" in line and "-wal" in line
        assert "corruption" in line
        assert not db.exists()  # no new database was created
        assert (wal.read_bytes(), wal.stat().st_mtime_ns) == wal_before
    assert not marker.exists()


def test_p2_35_library_raises_the_corruption_error_for_every_entry_point(orphan_wal: tuple[Path, Path]) -> None:
    db, wal = orphan_wal
    for kwargs in ({}, {"migrate": True}, {"quick_check": True}):
        with pytest.raises(JournalCorruptionError, match="orphan"):
            Journal.open(db, **kwargs)
        assert not db.exists()
    assert wal.exists()


def test_p2_35_an_empty_wal_does_not_block_a_new_journal(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    Path(str(db) + "-wal").write_bytes(b"")
    with Journal.open(db) as journal:
        assert journal.epoch == 1


def test_p2_35_an_existing_database_with_a_wal_is_not_an_orphan(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    _make_journal(db)
    with Journal.open(db) as first:
        assert first.epoch == 2
        # A second connection sees the live WAL beside a non-empty database; opening the
        # journal again after close must work.
    with Journal.open(db) as again:
        assert again.epoch == 3
