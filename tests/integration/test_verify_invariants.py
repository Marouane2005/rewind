"""P2-37 (UD-12, report-only): ``rewind journal verify`` lists violated data invariants and still exits 0.

Only invariants a single journal can show on its own are reported: I1 to I5 and I8. I6 and I9 need history
from another moment, I7 holds only after a classification, and I10 is the structural verification that
refuses the open. Pending rows left by a crash are valid input, not a violation.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.integration.test_restart_classification import SHA, make_orphans, states
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.invariants import violations

Plant = Callable[[sqlite3.Connection], None]


def _state_disagrees(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE tool_calls SET state = 'FORWARDED' WHERE call_id = 'done'")


def _seq_gap(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE tool_calls SET state = 'FORWARDED' WHERE call_id = 'o-intent'")
    conn.execute(
        "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
        "VALUES ('o-intent', 't1', 3, 'FORWARDED', 'now')"
    )


def _missing_seq_one(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO tool_calls (call_id, tx_id, jsonrpc_id, tool_name, state, arguments_sha256, created_at) "
        "VALUES ('late', 't1', 'late', 'echo', 'INTENT_RECORDED', ?, 'now')",
        (SHA,),
    )
    conn.execute(
        "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
        "VALUES ('late', 't1', 2, 'INTENT_RECORDED', 'now')"
    )


CASES = [
    ("state-disagrees-with-last-event", _state_disagrees, {("I3", ("done", "t1"))}),
    ("seq-gap", _seq_gap, {("I1", ("o-intent", "t1"))}),
    ("missing-seq-1", _missing_seq_one, {("I1", ("late", "t1"))}),
]


@pytest.fixture
def journal(tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    make_orphans(db)
    return db


@pytest.mark.parametrize(("name", "plant", "expected"), CASES, ids=[c[0] for c in CASES])
def test_p2_37_verify_reports_the_planted_violation_and_exits_zero(
    name: str, plant: Plant, expected: set[tuple[str, tuple[str, ...]]], journal: Path
) -> None:
    raw = sqlite3.connect(journal, isolation_level=None)
    try:
        plant(raw)
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.close()
    assert violations(journal) == expected  # H3, expected-violation mode
    before = states(journal)
    completed = run_cli("journal", "verify", "--db", journal)
    assert completed.returncode == 0, completed.stderr
    assert "invariants: 1 violation(s)" in completed.stdout
    (invariant, (call_id, tx_id)), *_ = expected
    assert f"invariant_violation: {invariant} call_id={call_id} tx_id={tx_id}" in completed.stdout
    assert states(journal) == before  # verify never changes tool-call rows (UD-3)


def test_verify_reports_ok_for_pending_rows_left_by_a_crash(journal: Path) -> None:
    completed = run_cli("journal", "verify", "--db", journal)
    assert completed.returncode == 0, completed.stderr
    assert "invariants: ok" in completed.stdout
    assert "invariant_violation" not in completed.stdout
    assert set(states(journal).values()) >= {"INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED"}


def test_report_schema_does_not_run_the_invariant_check(journal: Path) -> None:
    completed = run_cli("report", "schema", "--db", journal)
    assert completed.returncode == 0
    assert "invariants" not in completed.stdout
    assert snapshots.lease_row(journal)["epoch"] == 2
