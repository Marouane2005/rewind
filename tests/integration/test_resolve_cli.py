"""``rewind journal resolve`` through the command line: P3-22, P3-23, P3-24, P3-25, P3-29, P3-30, P3-31 (CLI half).

The library path is covered in ``test_resolve.py``. Here every error is one ``rewind:`` line with exit 2 and
no traceback, and a refusal leaves the journal as it was (the epoch rises by one, as for every open).
"""

from __future__ import annotations

import ast
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.damage import FileState, corrupt_freeblock_pointer
from tests.support.in_doubt import build_in_doubt_journal
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched

import rewind.cli
from rewind.journal.resolutions import NOTE_MAX_LENGTH

LOST = ("c-lost", "t1")


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("resolve-cli") / "journal.sqlite"
    build_in_doubt_journal(db).close()
    return db


@pytest.fixture
def db(template: Path, tmp_path: Path) -> Path:
    target = tmp_path / "journal.sqlite"
    shutil.copy2(template, target)
    return target


def _resolve(
    db: Path,
    call: tuple[str, str] = LOST,
    *,
    decision: str = "CONFIRMED_APPLIED",
    evidence: str | None = "EXTERNALLY_RECONCILED",
    note: str = "checked the ledger",
    supersede: bool = False,
) -> Any:
    args = ["journal", "resolve", call[0], "--db", db, "--tx", call[1], "--decision", decision, "--note", note]
    if evidence is not None:
        args += ["--evidence", evidence]
    if supersede:
        args.append("--supersede")
    return run_cli(*args)


def _counts(db: Path) -> tuple[int, int]:
    conn = snapshots.ro_connect(db)
    try:
        return (
            conn.execute("SELECT COUNT(*) FROM operator_resolutions").fetchone()[0],
            conn.execute("SELECT COUNT(*) FROM journal_events WHERE event_type = 'OPERATOR_RESOLVED'").fetchone()[0],
        )
    finally:
        conn.close()


def _assert_nothing_written(db: Path, digests: dict[str, str], epoch: int) -> None:
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == epoch + 1  # the open adopted the lease; nothing else moved
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1)


def test_success_prints_one_line_and_writes_one_row_and_one_event(db: Path) -> None:
    completed = _resolve(db)
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert completed.stdout == (
        "resolved call_id=c-lost tx_id=t1 decision=CONFIRMED_APPLIED evidence=EXTERNALLY_RECONCILED resolution_id=1\n"
    )
    assert _counts(db) == (1, 1)
    unknown = _resolve(db, ("c-restart", "t0"), decision="ACCEPTED_UNKNOWN", evidence=None)
    assert unknown.stdout.strip().endswith("decision=ACCEPTED_UNKNOWN evidence=none resolution_id=2")


# --- P3-22 ------------------------------------------------------------------------------------------------

REFUSED = {
    "unknown-with-evidence": {"decision": "ACCEPTED_UNKNOWN", "evidence": "RESPONSE_CONFIRMED"},
    "applied-without-evidence": {"decision": "CONFIRMED_APPLIED", "evidence": None},
    "not-applied-without-evidence": {"decision": "CONFIRMED_NOT_APPLIED", "evidence": None},
    "empty-note": {"note": ""},
    "blank-note": {"note": "   \t "},
    "note-2001": {"note": "x" * (NOTE_MAX_LENGTH + 1)},
    "trailing-newline": {"note": "ok\n"},
}


@pytest.mark.parametrize("name", list(REFUSED))
def test_p3_22_invalid_arguments_are_one_line_and_write_nothing(name: str, db: Path) -> None:
    digests, epoch = snapshots.preserved_digests(db), snapshots.lease_row(db)["epoch"]
    assert_one_line_error(_resolve(db, **REFUSED[name]))
    _assert_nothing_written(db, digests, epoch)


# U+0000 cannot be passed on a command line; the library test covers it.
@pytest.mark.parametrize("code", [*range(1, 0x20), 0x7F])
def test_p3_22_each_control_character_in_a_note_is_refused(code: int, db: Path) -> None:
    digests, epoch = snapshots.preserved_digests(db), snapshots.lease_row(db)["epoch"]
    line = assert_one_line_error(_resolve(db, note=f"a{chr(code)}b"))
    assert "control character" in line
    assert chr(code) not in line  # the refusal never echoes the note
    _assert_nothing_written(db, digests, epoch)


def test_p3_22_a_note_of_exactly_2000_characters_is_accepted(db: Path) -> None:
    assert _resolve(db, note="x" * NOTE_MAX_LENGTH).returncode == 0


USAGE = {
    "unknown-decision": ["--decision", "MAYBE", "--note", "n", "--tx", "t1"],
    "missing-tx": ["--decision", "ACCEPTED_UNKNOWN", "--note", "n"],
    "missing-note": ["--decision", "ACCEPTED_UNKNOWN", "--tx", "t1"],
    "missing-decision": ["--note", "n", "--tx", "t1"],
    "unknown-evidence": ["--decision", "CONFIRMED_APPLIED", "--evidence", "GUESS", "--note", "n", "--tx", "t1"],
}


@pytest.mark.parametrize("name", list(USAGE))
def test_p3_22_and_p3_24_usage_errors_exit_2_without_a_traceback(name: str, db: Path) -> None:
    before = FileState.of(db)
    completed = run_cli("journal", "resolve", "c-lost", "--db", db, *USAGE[name])
    assert completed.returncode == 2
    assert "usage:" in completed.stderr and "Traceback" not in completed.stderr
    assert FileState.of(db) == before  # refused before the journal was opened


def test_the_call_id_is_required(db: Path) -> None:
    completed = run_cli("journal", "resolve", "--db", db, "--tx", "t1", "--decision", "ACCEPTED_UNKNOWN", "--note", "n")
    assert completed.returncode == 2 and "usage:" in completed.stderr


def test_a_note_that_is_not_valid_text_is_one_line_not_a_traceback(
    db: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    digests, epoch = snapshots.preserved_digests(db), snapshots.lease_row(db)["epoch"]
    argv = ["journal", "resolve", "c-lost", "--db", str(db), "--tx", "t1", "--decision", "ACCEPTED_UNKNOWN"]
    code = rewind.cli.main([*argv, "--note", "bad\udcffbyte"])
    err = capsys.readouterr().err
    assert code == 2 and err.startswith("rewind: ") and err.count("\n") == 1 and "not valid UTF-8" in err
    code = rewind.cli.main(["journal", "resolve", "c-l\udcffost", *argv[3:], "--note", "n"])
    err = capsys.readouterr().err
    assert code == 2 and err.startswith("rewind: ") and err.count("\n") == 1
    assert snapshots.preserved_digests(db) == digests
    assert snapshots.lease_row(db)["epoch"] == epoch + 2


# --- P3-23, P3-24 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("call", "state"),
    [
        (("c-response", "t1"), "RESPONSE_OBSERVED"),
        (("c-intent", "t1"), "INTENT_RECORDED"),
        (("c-forwarded", "t1"), "FORWARDED"),
        (("c-cancel", "t1"), "CANCEL_REQUESTED"),
    ],
)
def test_p3_23_a_call_that_is_not_in_doubt_is_refused_and_named(call: tuple[str, str], state: str, db: Path) -> None:
    digests, epoch = snapshots.preserved_digests(db), snapshots.lease_row(db)["epoch"]
    line = assert_one_line_error(_resolve(db, call))
    assert state in line and "not IN_DOUBT" in line
    _assert_nothing_written(db, digests, epoch)


@pytest.mark.parametrize("call", [("nope", "t1"), ("c-lost", "t0"), ("c-restart", "t1")])
def test_p3_24_unknown_call_or_other_transaction(call: tuple[str, str], db: Path) -> None:
    digests, epoch = snapshots.preserved_digests(db), snapshots.lease_row(db)["epoch"]
    assert "does not exist" in assert_one_line_error(_resolve(db, call))
    _assert_nothing_written(db, digests, epoch)


# --- P3-25 ------------------------------------------------------------------------------------------------


def test_p3_25_a_second_resolution_needs_supersede(db: Path) -> None:
    assert _resolve(db).returncode == 0
    digests, epoch = snapshots.preserved_digests(db), snapshots.lease_row(db)["epoch"]
    line = assert_one_line_error(_resolve(db, decision="ACCEPTED_UNKNOWN", evidence=None))
    assert "--supersede" in line
    _assert_nothing_written(db, digests, epoch)
    first_rows = snapshots.table_rows(snapshots.ro_connect(db), "operator_resolutions")
    second = _resolve(db, decision="ACCEPTED_UNKNOWN", evidence=None, supersede=True)
    assert second.returncode == 0 and second.stdout.strip().endswith("resolution_id=2")
    third = _resolve(db, decision="CONFIRMED_NOT_APPLIED", evidence="RESPONSE_CONFIRMED", supersede=True)
    assert third.stdout.strip().endswith("resolution_id=3")
    rows = snapshots.table_rows(snapshots.ro_connect(db), "operator_resolutions")
    assert rows[:1] == first_rows  # earlier rows are byte-identical
    assert [r["resolution_id"] for r in rows] == [1, 2, 3]
    assert _counts(db) == (3, 3)
    assert_valid(db)


# --- P3-29 ------------------------------------------------------------------------------------------------


def test_p3_29_damage_only_quick_check_sees_is_refused_by_resolve_but_not_by_the_readers(db: Path) -> None:
    corrupt_freeblock_pointer(db, "journal_events")
    before = FileState.of(db)
    line = assert_one_line_error(_resolve(db))
    assert "journal corruption" in line and "quick_check" in line
    assert FileState.of(db) == before  # refused, not repaired, nothing written (not even the epoch)
    for command in (["journal", "in-doubt"], ["report", "reconciliation"]):
        completed = run_cli(*command, "--db", db)
        assert completed.returncode == 0, completed.stderr  # UD-26: the readers do not run quick_check
    assert _counts(db) == (0, 0)


# --- P3-30 ------------------------------------------------------------------------------------------------


def _sqlite_error(cls: str, code: int, name: str, label: str) -> tuple[dict[str, Any], str]:
    return {"class": f"sqlite3.{cls}", "sqlite_errorcode": code, "sqlite_errorname": name}, label


ERRORS = {
    "busy": _sqlite_error("OperationalError", 5, "SQLITE_BUSY", "SQLITE_BUSY"),
    "full": _sqlite_error("OperationalError", 13, "SQLITE_FULL", "SQLITE_FULL"),
    "io": _sqlite_error("OperationalError", 778, "SQLITE_IOERR_WRITE", "SQLITE_IOERR_WRITE"),
    "constraint": _sqlite_error("IntegrityError", 19, "SQLITE_CONSTRAINT_CHECK", "SQLITE_CONSTRAINT"),
    "corrupt": _sqlite_error("DatabaseError", 11, "SQLITE_CORRUPT", "corruption"),
    "notadb": _sqlite_error("DatabaseError", 26, "SQLITE_NOTADB", "corruption"),
}
COMMANDS = {
    "in-doubt": ["journal", "in-doubt"],
    "report-reconciliation": ["report", "reconciliation"],
    "resolve": ["journal", "resolve", *LOST[:1], "--tx", "t1", "--decision", "ACCEPTED_UNKNOWN", "--note", "n"],
}


@pytest.mark.parametrize("command", list(COMMANDS))
@pytest.mark.parametrize("error", list(ERRORS))
def test_p3_30_sqlite_errors_end_in_one_classified_line(command: str, error: str, db: Path) -> None:
    params, label = ERRORS[error]
    # Inside the adoption transaction every command passes through; a resolve is also hit inside its own write.
    target = "rewind.journal.store:_append_event" if command == "resolve" else "rewind.journal.store:verify_connection"
    fault = Fault(target, "raise", "before", params={**params, "message": "injected"})
    digests = snapshots.preserved_digests(db)
    completed = run_launched([*COMMANDS[command], "--db", db], [fault])
    line = assert_one_line_error(completed)
    assert label in line
    assert snapshots.preserved_digests(db) == digests  # nothing written, whichever command


# --- P3-31 (CLI half) --------------------------------------------------------------------------------------


def test_p3_31_resolve_accepts_no_upstream_or_contract_option_and_never_imports_the_transport() -> None:
    completed = run_cli("journal", "resolve", "--help")
    assert completed.returncode == 0
    options = set(re.findall(r"--[a-z][a-z-]*", completed.stdout))
    assert options == {"--help", "--db", "--tx", "--decision", "--evidence", "--note", "--supersede", "--allow-tmpfs"}
    for name in ("upstream", "contract", "command", "retry", "replay", "send", "forward"):
        assert f"--{name}" not in options
    source = Path(rewind.cli.__file__).read_text()
    tree = ast.parse(source)
    resolve = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_resolve")
    names = {n.id for n in ast.walk(resolve) if isinstance(n, ast.Name)}
    assert not names & {"ProxySession", "asyncio", "load_contract", "open_reader", "open_writer", "ProxyConfig"}


def test_the_resolve_refusals_leave_the_sqlite_file_openable_by_the_next_command(db: Path) -> None:
    assert_one_line_error(_resolve(db, ("nope", "t1")))
    assert _resolve(db).returncode == 0
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        conn.close()
