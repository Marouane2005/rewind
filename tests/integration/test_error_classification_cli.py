"""P2-81 (Cases A, B), P2-82, P2-83, P2-84: SQLite error categories through the real CLI.

P2-81 Case C (inside the classification transaction) needs the restart classifier,
which is Phase 4 work.
"""

from __future__ import annotations

import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.damage import FileState
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched

from rewind.journal.store import Journal

CONTRACT = Path(__file__).resolve().parents[2] / "examples" / "contracts" / "echo.yaml"
# Adoption verifies the schema inside its BEGIN IMMEDIATE transaction.
INSIDE_ADOPTION = "rewind.journal.store:verify_connection"


@pytest.fixture
def journal_file(tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass  # epoch 1, cleanly closed
    return db


def _raise(exception: str, message: str, **codes: Any) -> Fault:
    return Fault(INSIDE_ADOPTION, "raise", "before", params={"class": exception, "message": message, **codes})


def _proxy(db: Path, marker: Path) -> list[str | Path]:
    return [
        "proxy", "--db", db, "--contract", CONTRACT, "--upstream",
        sys.executable, "-c", f"open({str(marker)!r}, 'w')",
    ]  # fmt: skip


def _assert_unchanged(db: Path, before: FileState) -> None:
    assert FileState.of(db) == before
    assert snapshots.lease_row(db)["epoch"] == 1
    assert_valid(db, expect_epoch=1)


@pytest.mark.parametrize("command", ["verify", "proxy"])
def test_p2_81_operational_failure_inside_adoption(command: str, journal_file: Path, tmp_path: Path) -> None:
    marker = tmp_path / "upstream-started"
    fault = _raise(
        "sqlite3.OperationalError", "disk I/O error", sqlite_errorcode=778, sqlite_errorname="SQLITE_IOERR_WRITE"
    )
    before = FileState.of(journal_file)
    args = _proxy(journal_file, marker) if command == "proxy" else ["journal", "verify", "--db", journal_file]
    line = assert_one_line_error(run_launched(args, [fault]))
    assert "operational failure" in line
    assert "SQLITE_IOERR_WRITE" in line
    assert "corruption" not in line
    assert not marker.exists()
    _assert_unchanged(journal_file, before)


def test_p2_82_real_busy_is_operational_not_corruption(journal_file: Path) -> None:
    holder = sqlite3.connect(journal_file, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")  # bypasses the lock file; test-only
        before = FileState.of(journal_file)
        started = time.monotonic()
        completed = run_cli("journal", "verify", "--db", journal_file)
        elapsed = time.monotonic() - started
    finally:
        holder.execute("ROLLBACK")
        holder.close()
    line = assert_one_line_error(completed)
    # The 5 s busy timeout must really be waited out; the upper bound only absorbs slow runner start-up.
    assert 4.5 <= elapsed < 20, elapsed
    assert "operational failure" in line
    assert "SQLITE_BUSY" in line
    assert "corruption" not in line
    assert FileState.of(journal_file).sha256 == before.sha256
    assert snapshots.lease_row(journal_file)["epoch"] == 1
    assert_valid(journal_file, expect_epoch=1)


@pytest.mark.parametrize(
    "codes",
    [
        pytest.param({}, id="no-code"),
        pytest.param({"sqlite_errorcode": "not-an-int"}, id="non-int-code"),
    ],
)
def test_p2_83_missing_or_non_integer_code_is_unclassified(codes: dict[str, Any], journal_file: Path) -> None:
    before = FileState.of(journal_file)
    line = assert_one_line_error(
        run_launched(["journal", "verify", "--db", journal_file], [_raise("sqlite3.DatabaseError", "x", **codes)])
    )
    assert "unclassified SQLite error" in line
    assert "corruption" not in line
    _assert_unchanged(journal_file, before)


@pytest.mark.parametrize(
    ("codes", "label"),
    [
        pytest.param(
            {"sqlite_errorcode": 19, "sqlite_errorname": "SQLITE_CONSTRAINT"}, "SQLITE_CONSTRAINT", id="named"
        ),
        pytest.param({"sqlite_errorcode": 19}, "sqlite_errorcode=19", id="code-only"),
    ],
)
def test_p2_84_other_integer_code_is_unclassified_and_named(
    codes: dict[str, Any], label: str, journal_file: Path
) -> None:
    before = FileState.of(journal_file)
    line = assert_one_line_error(
        run_launched(["journal", "verify", "--db", journal_file], [_raise("sqlite3.DatabaseError", "y", **codes)])
    )
    assert "unclassified SQLite error" in line
    assert label in line
    assert "corruption" not in line
    _assert_unchanged(journal_file, before)
