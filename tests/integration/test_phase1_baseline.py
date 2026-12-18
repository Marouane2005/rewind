"""Characterization tests for the Phase 1 journal.

These lock behaviour that Phase 2 must preserve. They are baseline guards and
carry no Phase 2 test IDs. Behaviour that Phase 2 changes on purpose is left out
(see docs/PHASE_2_SPEC.md section 7): the CLI traceback on damaged pages, the
proxy accepting a version 1 journal, the schema version value and the exact
event-type list of a freshly created journal, and the ``phase`` field of the
schema report.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from rewind.cli import main
from rewind.errors import (
    FencingError,
    JournalCorruptionError,
    JournalError,
    LeaseBusyError,
    LeaseError,
    StateTransitionError,
)
from rewind.journal.sqlsplit import split_sql_statements
from rewind.journal.store import Journal, _configure_pragmas

SCHEMA_V1 = Path(__file__).resolve().parents[1] / "support" / "schema_v1.sql"
# Byte-identical copy of src/rewind/journal/schema.sql at 8a80384, the frozen Phase 1 DDL.
SCHEMA_V1_SHA256 = "f31939ed95d8dec8f23d5aa9b90a05a1fe539caaac91110f35d65debdc40dea6"

V1_TABLES = [
    "compensation_adjustments",
    "compensation_calls",
    "journal_events",
    "operator_resolutions",
    "proxy_leases",
    "proxy_sessions",
    "schema_meta",
    "tool_calls",
    "transactions",
]
V1_TRIGGERS = [
    "prevent_comp_adjustments_delete",
    "prevent_comp_adjustments_update",
    "prevent_compensation_snapshot_update",
    "prevent_journal_events_delete",
    "prevent_journal_events_update",
    "prevent_operator_resolutions_delete",
    "prevent_operator_resolutions_update",
    "validate_comp_adjustment_insert",
]
V1_INDEXES = [
    "idx_compensation_adjustments_parent",
    "idx_journal_events_call",
    "idx_operator_resolutions_call",
    "idx_tool_calls_business_key",
]
TOOL_CALL_STATES = {"INTENT_RECORDED", "FORWARDED", "RESPONSE_OBSERVED", "IN_DOUBT", "CANCEL_REQUESTED"}


def _raw(db: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(db)
    try:
        return [tuple(row) for row in conn.execute(sql, params)]
    finally:
        conn.close()


def _epoch(db: Path) -> int:
    return int(_raw(db, "SELECT epoch FROM proxy_leases WHERE id = 1")[0][0])


def _new_call(journal: Journal, call_id: str, tx_id: str = "tx") -> None:
    journal.record_tool_intent(
        call_id=call_id,
        tx_id=tx_id,
        jsonrpc_id=call_id,
        tool_name="echo",
        business_key=None,
        business_key_trust="CALL_ID_FALLBACK",
        arguments_sha256=None,
    )


def _history(journal: Journal, call_id: str) -> list[tuple[int, str]]:
    return [
        (int(row[0]), str(row[1]))
        for row in journal.connection.execute(
            "SELECT seq, event_type FROM journal_events WHERE call_id = ? ORDER BY seq", (call_id,)
        )
    ]


def _state(journal: Journal, call_id: str) -> str:
    return str(journal.connection.execute("SELECT state FROM tool_calls WHERE call_id = ?", (call_id,)).fetchone()[0])


@pytest.fixture
def sessioned(journal: Journal) -> Journal:
    journal.record_proxy_session(session_id="s", tx_id="tx")
    return journal


# --- lease, flock and epoch fencing -------------------------------------------------------------


def test_epoch_is_one_at_bootstrap_and_increments_by_one_per_open(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    seen = []
    for _ in range(4):
        with Journal.open(db) as opened:
            seen.append(opened.epoch)
    assert seen == [1, 2, 3, 4]
    assert _epoch(db) == 4


def test_adoption_installs_lease_identity(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db) as first:
        first_token = first.token
    with Journal.open(db) as second:
        row = second.connection.execute(
            "SELECT epoch, fence_token, lock_dev, lock_ino, holder_pid FROM proxy_leases WHERE id = 1"
        ).fetchone()
        lock = os.stat(str(db) + ".lock")
        assert row[0] == 2
        assert row[1] == second.token != first_token
        assert len(row[1]) == 64
        assert (row[2], row[3]) == (lock.st_dev, lock.st_ino)
        assert row[4] == os.getpid()


def test_failed_open_does_not_increment_epoch(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    Journal.open(db).close()
    assert _epoch(db) == 1
    conn = sqlite3.connect(db)
    conn.execute("DROP INDEX idx_tool_calls_business_key")
    conn.commit()
    conn.close()
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
    assert _epoch(db) == 1


_HOLDER = textwrap.dedent(
    """
    import sys
    from rewind.journal.store import Journal

    journal = Journal.open(sys.argv[1])
    print(journal.epoch, flush=True)
    sys.stdin.readline()
    journal.close()
    """
)


@pytest.fixture
def held_by_other_process(tmp_path: Path) -> Iterator[Path]:
    db = tmp_path / "journal.sqlite"
    proc = subprocess.Popen(
        [sys.executable, "-c", _HOLDER, str(db)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "1"
        yield db
    finally:
        if proc.stdin is not None:
            proc.stdin.write("\n")
            proc.stdin.close()
        proc.wait(timeout=10)
        if proc.stdout is not None:
            proc.stdout.close()


def test_flock_excludes_a_second_process_and_leaves_the_journal_untouched(held_by_other_process: Path) -> None:
    db = held_by_other_process
    before = _epoch(db)
    with pytest.raises(LeaseBusyError, match="journal lock is held"):
        Journal.open(db)
    assert _epoch(db) == before
    assert main(["journal", "verify", "--db", str(db)]) == 2
    assert _epoch(db) == before


def test_flock_is_released_when_the_holder_exits(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    code = "import sys; from rewind.journal.store import Journal; Journal.open(sys.argv[1])"
    subprocess.run([sys.executable, "-c", code, str(db)], check=True, timeout=30)
    with Journal.open(db) as reopened:
        assert reopened.epoch == 2


def test_every_write_checks_the_fence_inside_its_transaction(sessioned: Journal) -> None:
    observed: list[bool] = []
    sessioned.after_fence = lambda: observed.append(sessioned.connection.in_transaction)
    _new_call(sessioned, "c1")
    sessioned.mark_tool_state(
        call_id="c1", tx_id="tx", state="FORWARDED", event_type="FORWARDED", only_from="INTENT_RECORDED"
    )
    assert observed == [True, True]


def test_replaced_fence_row_refuses_every_mutation_helper(sessioned: Journal) -> None:
    _new_call(sessioned, "c1")
    sessioned.connection.execute("UPDATE proxy_leases SET epoch = epoch + 1 WHERE id = 1")
    with pytest.raises(FencingError):
        sessioned.mark_tool_state(call_id="c1", tx_id="tx", state="FORWARDED", event_type="FORWARDED")
    with pytest.raises(FencingError):
        _new_call(sessioned, "c2")
    with pytest.raises(FencingError):
        sessioned.record_proxy_session(session_id="s2", tx_id="tx2")
    assert _state(sessioned, "c1") == "INTENT_RECORDED"
    assert _history(sessioned, "c1") == [(1, "INTENT_RECORDED")]


def test_closed_journal_refuses_writes_with_lease_error(tmp_path: Path) -> None:
    opened = Journal.open(tmp_path / "journal.sqlite")
    opened.close()
    with pytest.raises(LeaseError), opened.write():
        pass


# --- append-only triggers -----------------------------------------------------------------------


def _seed_all_append_only_rows(journal: Journal) -> None:
    journal.record_proxy_session(session_id="s", tx_id="tx")
    _new_call(journal, "c1")
    with journal.write() as conn:
        conn.execute(
            """
            INSERT INTO compensation_calls (
                compensation_id, call_id, tx_id, state, target_amount_minor,
                reversed_amount_minor, remaining_amount_minor, currency_code,
                minor_unit_exponent, dispatch_recorded, resolution_recorded,
                terminal_evidence, resolved_at, created_at
            ) VALUES ('comp', 'c1', 'tx', 'COMPENSATION_PARTIAL', 100, 40, 60, 'USD', 2, 1, 0, NULL, NULL, 'now')
            """
        )
        conn.execute(
            """
            INSERT INTO compensation_adjustments (
                compensation_id, currency_code, adjustment_amount_minor,
                cumulative_reversed_minor, remaining_after_minor, created_at
            ) VALUES ('comp', 'USD', 10, 50, 50, 'now')
            """
        )
        conn.execute(
            """
            INSERT INTO operator_resolutions (call_id, tx_id, decision, evidence, created_at)
            VALUES ('c1', 'tx', 'accept', 'EXTERNALLY_RECONCILED', 'now')
            """
        )


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("UPDATE journal_events SET seq = seq", "journal_events are append-only"),
        ("UPDATE journal_events SET payload_sha256 = 'x'", "journal_events are append-only"),
        ("DELETE FROM journal_events", "journal_events are append-only"),
        ("UPDATE compensation_adjustments SET created_at = 'later'", "compensation_adjustments are append-only"),
        ("DELETE FROM compensation_adjustments", "compensation_adjustments are append-only"),
        ("UPDATE operator_resolutions SET note = 'edited'", "operator_resolutions are append-only"),
        ("DELETE FROM operator_resolutions", "operator_resolutions are append-only"),
        ("UPDATE compensation_calls SET target_amount_minor = 1", "compensation snapshot columns are immutable"),
        ("UPDATE compensation_calls SET currency_code = 'EUR'", "compensation snapshot columns are immutable"),
    ],
)
def test_append_only_triggers_abort_and_keep_the_rows(journal: Journal, statement: str, message: str) -> None:
    _seed_all_append_only_rows(journal)
    counts = {
        table: journal.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in ("journal_events", "compensation_adjustments", "operator_resolutions")
    }
    with pytest.raises(sqlite3.IntegrityError, match=message), journal.write() as conn:
        conn.execute(statement)
    for table, count in counts.items():
        assert journal.connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == count


def test_append_only_triggers_also_bind_a_raw_connection(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db) as opened:
        opened.record_proxy_session(session_id="s", tx_id="tx")
        _new_call(opened, "c1")
    conn = sqlite3.connect(db)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM journal_events")
    finally:
        conn.close()


# --- tool-call state machine --------------------------------------------------------------------


def test_forward_then_response_path(sessioned: Journal) -> None:
    _new_call(sessioned, "c1")
    assert _state(sessioned, "c1") == "INTENT_RECORDED"
    sessioned.mark_tool_state(
        call_id="c1", tx_id="tx", state="FORWARDED", event_type="FORWARDED", only_from="INTENT_RECORDED"
    )
    sessioned.mark_tool_state(
        call_id="c1",
        tx_id="tx",
        state="RESPONSE_OBSERVED",
        event_type="RESPONSE_OBSERVED",
        evidence_kind="RESPONSE_CONFIRMED",
        payload_sha256="a" * 64,
        only_from="FORWARDED",
    )
    assert _state(sessioned, "c1") == "RESPONSE_OBSERVED"
    assert _history(sessioned, "c1") == [(1, "INTENT_RECORDED"), (2, "FORWARDED"), (3, "RESPONSE_OBSERVED")]


@pytest.mark.parametrize("start", [(), ("FORWARDED",), ("CANCEL_REQUESTED",), ("FORWARDED", "CANCEL_REQUESTED")])
def test_every_pending_state_can_become_in_doubt_with_transport_lost(
    sessioned: Journal, start: tuple[str, ...]
) -> None:
    _new_call(sessioned, "c1")
    for step in start:
        sessioned.mark_tool_state(call_id="c1", tx_id="tx", state=step, event_type=step)
    sessioned.mark_tool_state(
        call_id="c1",
        tx_id="tx",
        state="IN_DOUBT",
        event_type="TRANSPORT_LOST",
        evidence_kind="TRANSPORT_LOST",
        only_from=("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED"),
    )
    assert _state(sessioned, "c1") == "IN_DOUBT"
    assert [event for _, event in _history(sessioned, "c1")][-1] == "TRANSPORT_LOST"
    assert [seq for seq, _ in _history(sessioned, "c1")] == list(range(1, len(start) + 3))


@pytest.mark.parametrize("origin", ["INTENT_RECORDED", "FORWARDED"])
def test_cancel_requested_from_intent_or_forwarded(sessioned: Journal, origin: str) -> None:
    _new_call(sessioned, "c1")
    if origin == "FORWARDED":
        sessioned.mark_tool_state(call_id="c1", tx_id="tx", state="FORWARDED", event_type="FORWARDED")
    sessioned.mark_tool_state(
        call_id="c1",
        tx_id="tx",
        state="CANCEL_REQUESTED",
        event_type="CANCEL_REQUESTED",
        only_from=("INTENT_RECORDED", "FORWARDED"),
    )
    assert _state(sessioned, "c1") == "CANCEL_REQUESTED"


@pytest.mark.parametrize("terminal", ["RESPONSE_OBSERVED", "IN_DOUBT"])
def test_terminal_states_have_no_outgoing_transition_through_the_guarded_paths(
    sessioned: Journal, terminal: str
) -> None:
    _new_call(sessioned, "c1")
    sessioned.mark_tool_state(call_id="c1", tx_id="tx", state="FORWARDED", event_type="FORWARDED")
    if terminal == "RESPONSE_OBSERVED":
        sessioned.mark_tool_state(
            call_id="c1",
            tx_id="tx",
            state=terminal,
            event_type=terminal,
            evidence_kind="RESPONSE_CONFIRMED",
            payload_sha256="b" * 64,
        )
    else:
        sessioned.mark_tool_state(
            call_id="c1", tx_id="tx", state=terminal, event_type="TRANSPORT_LOST", evidence_kind="TRANSPORT_LOST"
        )
    before = _history(sessioned, "c1")
    guards = [
        ("FORWARDED", "FORWARDED", "INTENT_RECORDED"),
        ("RESPONSE_OBSERVED", "RESPONSE_OBSERVED", "FORWARDED"),
        ("CANCEL_REQUESTED", "CANCEL_REQUESTED", ("INTENT_RECORDED", "FORWARDED")),
        ("IN_DOUBT", "TRANSPORT_LOST", ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")),
    ]
    for state, event, only_from in guards:
        with pytest.raises(StateTransitionError):
            sessioned.mark_tool_state(call_id="c1", tx_id="tx", state=state, event_type=event, only_from=only_from)
    assert _state(sessioned, "c1") == terminal
    assert _history(sessioned, "c1") == before


def test_unknown_row_is_a_journal_error_not_a_transition_error(sessioned: Journal) -> None:
    with pytest.raises(JournalError, match="missing") as info:
        sessioned.mark_tool_state(call_id="nope", tx_id="tx", state="FORWARDED", event_type="FORWARDED")
    assert not isinstance(info.value, StateTransitionError)


def test_tool_call_state_check_accepts_exactly_the_five_states(sessioned: Journal) -> None:
    _new_call(sessioned, "c1")
    for state in sorted(TOOL_CALL_STATES):
        with sessioned.write() as conn:
            conn.execute("UPDATE tool_calls SET state = ? WHERE call_id = 'c1'", (state,))
    with pytest.raises(sqlite3.IntegrityError), sessioned.write() as conn:
        conn.execute("UPDATE tool_calls SET state = 'CLOSED' WHERE call_id = 'c1'")


def test_state_change_and_event_commit_or_roll_back_together(sessioned: Journal) -> None:
    _new_call(sessioned, "c1")
    sessioned.fail_next_mutation(sqlite3.OperationalError("disk I/O error"))
    with pytest.raises(sqlite3.OperationalError):
        sessioned.mark_tool_state(call_id="c1", tx_id="tx", state="FORWARDED", event_type="FORWARDED")
    assert _state(sessioned, "c1") == "INTENT_RECORDED"
    assert _history(sessioned, "c1") == [(1, "INTENT_RECORDED")]


# --- version 1 schema inventory -----------------------------------------------------------------


def _inventory(conn: sqlite3.Connection) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {"table": [], "trigger": [], "index": []}
    for kind, name in conn.execute(
        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL ORDER BY name"
    ):
        result[str(kind)].append(str(name))
    return result


def test_frozen_v1_ddl_is_the_phase_1_inventory() -> None:
    assert hashlib.sha256(SCHEMA_V1.read_bytes()).hexdigest() == SCHEMA_V1_SHA256
    conn = sqlite3.connect(":memory:")
    try:
        for statement in split_sql_statements(SCHEMA_V1.read_text(encoding="utf-8")):
            conn.execute(statement)
        found = _inventory(conn)
        assert found == {"table": V1_TABLES, "trigger": V1_TRIGGERS, "index": V1_INDEXES}
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_v1_ddl_has_no_pragma_and_the_expected_statement_counts() -> None:
    text = SCHEMA_V1.read_text(encoding="utf-8").upper()
    assert "PRAGMA" not in text
    assert text.count("CREATE TABLE") == 9
    assert text.count("CREATE TRIGGER") == 8
    assert text.count("CREATE INDEX") == 4


def test_fresh_journal_keeps_the_v1_inventory_and_adds_the_v4_objects(journal: Journal) -> None:
    """The 21 Phase 1 objects are all still there; schema version 4 adds exactly four (P5-R4)."""

    added = {
        "table": ["compensation_events"],
        "trigger": ["prevent_compensation_events_delete", "prevent_compensation_events_update"],
        "index": ["idx_compensation_events_parent"],
    }
    found = _inventory(journal.connection)
    assert found == {
        kind: sorted([*names, *added[kind]])
        for kind, names in {"table": V1_TABLES, "trigger": V1_TRIGGERS, "index": V1_INDEXES}.items()
    }
    status = journal.status()
    assert status["counts"] == {"tables": 10, "triggers": 10, "indexes": 5}
    assert status["total_explicit_objects"] == 25
    assert status["tables"] == sorted([*V1_TABLES, "compensation_events"])


def test_seed_rows_and_preserved_table_columns(journal: Journal) -> None:
    conn = journal.connection
    assert conn.execute("SELECT COUNT(*) FROM schema_meta").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM proxy_leases").fetchone()[0] == 1
    columns = {
        table: [str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")]
        for table in ("proxy_leases", "schema_meta", "journal_events")
    }
    assert columns["proxy_leases"] == [
        "id",
        "epoch",
        "fence_token",
        "lock_dev",
        "lock_ino",
        "holder_pid",
        "acquired_at",
    ]
    assert columns["journal_events"] == [
        "event_id",
        "call_id",
        "tx_id",
        "seq",
        "event_type",
        "evidence_kind",
        "payload_sha256",
        "created_at",
    ]
    assert columns["schema_meta"][0] == "id"


def test_status_never_exposes_guarantee_claims_beyond_phase_1(journal: Journal) -> None:
    assert journal.status()["guarantees"] == {
        "exactly_once": False,
        "automatic_retry": False,
        "automatic_compensation": False,
        "compensation_execution": "operator-run",
    }


# --- CLI exit codes for existing error types ----------------------------------------------------


def _cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_cli_lease_busy_exits_two(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        code, out, err = _cli(capsys, "journal", "verify", "--db", str(db))
    assert (code, out) == (2, "")
    assert "journal lock is held" in err


def test_cli_missing_database_exits_two_without_creating_it(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    db = tmp_path / "missing.sqlite"
    for argv in (["journal", "verify"], ["report", "schema"]):
        code, _out, err = _cli(capsys, *argv, "--db", str(db))
        assert code == 2
        assert "database does not exist" in err
    assert not db.exists()


def test_cli_not_a_database_exits_two_and_keeps_the_file(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    db.write_bytes(b"this is not sqlite\n" * 64)
    before = db.read_bytes()
    for argv in (["journal", "init"], ["journal", "verify"], ["report", "schema"]):
        code, _out, err = _cli(capsys, *argv, "--db", str(db))
        assert code == 2
        # Spec P2-R25 (Phase 2): the message names the SQLite error instead of the Phase 1 wording.
        assert err == "rewind: journal corruption (SQLITE_NOTADB): file is not a database\n"
    assert db.read_bytes() == before


def test_cli_foreign_database_exits_two_and_is_not_adopted(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    db = tmp_path / "foreign.sqlite"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE unrelated (id INTEGER)")
    conn.commit()
    conn.close()
    code, _out, _err = _cli(capsys, "journal", "verify", "--db", str(db))
    assert code == 2
    assert [row[0] for row in _raw(db, "SELECT name FROM sqlite_master")] == ["unrelated"]


def test_cli_tampered_schema_exits_two_and_epoch_is_unchanged(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    db = tmp_path / "journal.sqlite"
    Journal.open(db).close()
    conn = sqlite3.connect(db)
    conn.execute("DROP TRIGGER prevent_journal_events_delete")
    conn.commit()
    conn.close()
    code, _out, _err = _cli(capsys, "journal", "verify", "--db", str(db))
    assert code == 2
    assert _epoch(db) == 1


def test_cli_journal_error_for_directory_in_place_of_database(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    target = tmp_path / "journal.sqlite"
    target.mkdir()
    code, _out, err = _cli(capsys, "journal", "init", "--db", str(target))
    assert code == 2
    assert "not a file" in err


def test_cli_keyboard_interrupt_exits_one(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(_argv: list[str]) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr("rewind.cli._journal", interrupted)
    assert main(["journal", "verify", "--db", "x"]) == 1


@pytest.mark.skipif(sys.platform != "linux" or not Path("/dev/shm").is_dir(), reason="needs a Linux tmpfs")
def test_cli_tmpfs_refusal_exits_two_unless_opted_in(capsys: pytest.CaptureFixture[str]) -> None:
    probe = Path("/dev/shm") / "rewind-baseline-probe.sqlite"
    code, _out, err = _cli(capsys, "fs", "check", str(probe))
    assert code == 2
    assert "tmpfs" in err
    code, out, _err = _cli(capsys, "fs", "check", str(probe), "--allow-tmpfs")
    assert code == 0
    assert out.startswith("filesystem ok")
    assert not probe.exists()


def test_cli_process_exit_code_for_a_rewind_error_has_no_traceback(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "rewind", "journal", "verify", "--db", str(tmp_path / "missing.sqlite")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert result.stdout == ""


# --- PRAGMA read-backs --------------------------------------------------------------------------


class _FakeConnection:
    """Answers PRAGMA reads from a table so each read-back can be made to disagree."""

    def __init__(self, reads: dict[str, Any]) -> None:
        self.reads = reads
        self.executed: list[str] = []

    def execute(self, sql: str) -> Any:
        self.executed.append(sql)
        name = sql.removeprefix("PRAGMA ").split("=")[0]
        outer = self

        class Cursor:
            def fetchone(self) -> tuple[Any]:
                return (outer.reads[name],)

        return Cursor()


_GOOD_READS = {"journal_mode": "wal", "synchronous": 2, "foreign_keys": 1, "busy_timeout": 5000}


def test_pragma_configuration_sets_then_reads_back_all_four() -> None:
    conn = _FakeConnection(dict(_GOOD_READS))
    _configure_pragmas(conn)  # type: ignore[arg-type]
    assert conn.executed[:4] == [
        "PRAGMA journal_mode=WAL",
        "PRAGMA synchronous=FULL",
        "PRAGMA foreign_keys=ON",
        "PRAGMA busy_timeout=5000",
    ]
    assert conn.executed[4:] == [
        "PRAGMA journal_mode",
        "PRAGMA synchronous",
        "PRAGMA foreign_keys",
        "PRAGMA busy_timeout",
    ]


@pytest.mark.parametrize(
    ("name", "wrong"),
    [("journal_mode", "delete"), ("synchronous", 1), ("foreign_keys", 0), ("busy_timeout", 0)],
)
def test_pragma_read_back_mismatch_refuses_the_connection(name: str, wrong: Any) -> None:
    conn = _FakeConnection({**_GOOD_READS, name: wrong})
    with pytest.raises(JournalError, match="refusing connection with"):
        _configure_pragmas(conn)  # type: ignore[arg-type]


def test_in_memory_database_cannot_be_configured_as_wal() -> None:
    conn = sqlite3.connect(":memory:")
    try:
        with pytest.raises(JournalError, match="journal_mode=memory"):
            _configure_pragmas(conn)
    finally:
        conn.close()


def test_open_connections_report_the_required_pragmas(journal: Journal) -> None:
    sibling = journal.sibling_writer()
    try:
        for conn in (journal.connection, sibling.connection):
            assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
            assert int(conn.execute("PRAGMA synchronous").fetchone()[0]) == 2
            assert int(conn.execute("PRAGMA foreign_keys").fetchone()[0]) == 1
            assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) == 5000
            assert conn.isolation_level is None
    finally:
        sibling.close()


# --- journal file set and modes -----------------------------------------------------------------


def _files(directory: Path) -> set[str]:
    return {entry.name for entry in directory.iterdir()}


def test_file_set_while_open_and_after_clean_close(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db) as opened:
        opened.record_proxy_session(session_id="s", tx_id="tx")
        assert _files(tmp_path) == {
            "journal.sqlite",
            "journal.sqlite-wal",
            "journal.sqlite-shm",
            "journal.sqlite.lock",
        }
    assert _files(tmp_path) == {"journal.sqlite", "journal.sqlite.lock"}
    with Journal.open(db):
        pass
    assert _files(tmp_path) == {"journal.sqlite", "journal.sqlite.lock"}


def test_database_and_lock_files_are_private_and_never_replaced(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    lock = Path(str(db) + ".lock")
    inode = lock.stat().st_ino
    for _ in range(2):
        with Journal.open(db):
            pass
    assert lock.stat().st_ino == inode
    assert db.stat().st_mode & 0o777 == 0o600
    assert lock.stat().st_mode & 0o777 == 0o600


def test_failed_bootstrap_leaves_no_schema(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with pytest.raises(JournalError):
        Journal.open(db, ddl_failure_at=5)
    assert _raw(db, "SELECT COUNT(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'") == [(0,)]
