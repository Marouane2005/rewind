"""P2-08: self-test of the invariant checker (H3). One planted violation per invariant."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.invariants import InvariantViolation, assert_valid, violations

from rewind.journal.integrity import schema_statements
from rewind.journal.store import Journal

SHA = "b" * 64
Plant = Callable[[sqlite3.Connection], None]


@pytest.fixture(scope="module")
def valid_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("h3") / "journal.sqlite"
    with Journal.open(db) as journal:
        journal.record_proxy_session(session_id="s1", tx_id="t1")

        def intent(call: str) -> None:
            journal.record_tool_intent(
                call_id=call,
                tx_id="t1",
                jsonrpc_id=call,
                tool_name="echo",
                business_key=None,
                business_key_trust=None,
                arguments_sha256=SHA,
            )

        def mark(call: str, state: str, event: str, evidence: str | None = None, sha: str | None = None) -> None:
            journal.mark_tool_state(
                call_id=call,
                tx_id="t1",
                state=state,
                event_type=event,
                evidence_kind=evidence,
                payload_sha256=sha,
            )

        intent("c1")
        mark("c1", "FORWARDED", "FORWARDED")
        mark("c1", "RESPONSE_OBSERVED", "RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA)
        intent("c2")
        mark("c2", "FORWARDED", "FORWARDED")
        mark("c2", "IN_DOUBT", "TRANSPORT_LOST", "TRANSPORT_LOST")
        intent("c3")
        intent("c4")
        mark("c4", "CANCEL_REQUESTED", "CANCEL_REQUESTED")
        intent("c5")
        mark("c5", "IN_DOUBT", "RESTART_IN_DOUBT")
    return db


def _call(conn: sqlite3.Connection, call: str, state: str, tx: str = "t1") -> None:
    conn.execute(
        "INSERT INTO tool_calls (call_id, tx_id, jsonrpc_id, tool_name, state, created_at) "
        "VALUES (?, ?, ?, 'echo', ?, 'now')",
        (call, tx, call, state),
    )


def _event(
    conn: sqlite3.Connection, call: str, seq: int, kind: str, evidence: str | None = None, sha: str | None = None
) -> None:
    conn.execute(
        "INSERT INTO journal_events (call_id, tx_id, seq, event_type, evidence_kind, payload_sha256, created_at) "
        "VALUES (?, 't1', ?, ?, ?, ?, 'now')",
        (call, seq, kind, evidence, sha),
    )


def _i1_no_events(conn: sqlite3.Connection) -> None:
    _call(conn, "bad", "INTENT_RECORDED")


def _i1_gap(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE tool_calls SET state = 'FORWARDED' WHERE call_id = 'c3'")
    _event(conn, "c3", 3, "FORWARDED")


def _i2(conn: sqlite3.Connection) -> None:
    _call(conn, "bad", "FORWARDED")
    _event(conn, "bad", 1, "FORWARDED")


def _i3(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE tool_calls SET state = 'FORWARDED' WHERE call_id = 'c3'")


def _i4(conn: sqlite3.Connection) -> None:
    _call(conn, "bad", "RESPONSE_OBSERVED")
    _event(conn, "bad", 1, "INTENT_RECORDED")
    _event(conn, "bad", 2, "RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA)


def _i5(conn: sqlite3.Connection) -> None:
    _call(conn, "bad", "RESPONSE_OBSERVED")
    _event(conn, "bad", 1, "INTENT_RECORDED")
    _event(conn, "bad", 2, "FORWARDED")
    _event(conn, "bad", 3, "RESPONSE_OBSERVED", None, SHA)


def _i6(conn: sqlite3.Connection) -> None:
    # Rewrite committed history, then put the trigger back from the version 2 DDL so I10 still holds.
    trigger = next(s for s in schema_statements() if "TRIGGER prevent_journal_events_update" in s)
    conn.execute("DROP TRIGGER prevent_journal_events_update")
    conn.execute("UPDATE journal_events SET payload_sha256 = ? WHERE call_id = 'c1' AND seq = 1", ("c" * 64,))
    conn.execute(trigger)


def _i7(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO transactions (tx_id, session_id, state, created_at) VALUES ('t0', 's0', 'OPEN', 'now')")
    _call(conn, "stale", "FORWARDED", "t0")
    conn.execute(
        "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
        "VALUES ('stale', 't0', 1, 'INTENT_RECORDED', 'now')"
    )
    conn.execute(
        "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
        "VALUES ('stale', 't0', 2, 'FORWARDED', 'now')"
    )


def _i8(conn: sqlite3.Connection) -> None:
    _event(conn, "c5", 3, "RESTART_IN_DOUBT")


def _i10(conn: sqlite3.Connection) -> None:
    conn.execute("DROP INDEX idx_journal_events_call")


CASES: list[tuple[str, Plant, set[tuple[str, tuple[str, ...]]], dict[str, object]]] = [
    ("I1-no-events", _i1_no_events, {("I1", ("bad", "t1"))}, {}),
    ("I1-gap", _i1_gap, {("I1", ("c3", "t1"))}, {}),
    ("I2", _i2, {("I2", ("bad", "t1"))}, {}),
    ("I3", _i3, {("I3", ("c3", "t1"))}, {}),
    ("I4", _i4, {("I4", ("bad", "t1"))}, {}),
    ("I5", _i5, {("I5", ("bad", "t1"))}, {}),
    ("I6", _i6, set(), {}),  # filled in below: needs the event_id
    ("I7", _i7, {("I7", ("stale", "t0"))}, {"classified_tx_ids": frozenset({"t1"})}),
    # A second restart event is also an invalid path (IN_DOUBT has no outgoing edge), so I4 reports it too.
    ("I8", _i8, {("I4", ("c5", "t1")), ("I8", ("c5", "t1"))}, {}),
    ("I10", _i10, {("I10", ("2",))}, {}),
]


def test_p2_08_a_valid_journal_passes_strict_mode(valid_template: Path, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    shutil.copy2(valid_template, db)
    assert violations(db, previous_epoch=1, expect_epoch=1, classified_tx_ids=frozenset({"t1"})) == set()
    assert_valid(db, prior_events=snapshots.events(db))


@pytest.mark.parametrize(("name", "plant", "expected", "options"), CASES, ids=[c[0] for c in CASES])
def test_p2_08_each_invariant_detects_exactly_its_planted_violation(
    valid_template: Path,
    tmp_path: Path,
    name: str,
    plant: Plant,
    expected: set[tuple[str, tuple[str, ...]]],
    options: dict[str, object],
) -> None:
    db = tmp_path / "journal.sqlite"
    shutil.copy2(valid_template, db)
    prior = snapshots.events(db)
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        plant(conn)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    kwargs: dict[str, object] = dict(options)
    if name == "I6":
        kwargs["prior_events"] = prior
        victim = next(e for e in prior if e["call_id"] == "c1" and e["seq"] == 1)
        expected = {("I6", (str(victim["event_id"]),))}
    assert violations(db, **kwargs) == expected  # type: ignore[arg-type]
    with pytest.raises(InvariantViolation):
        assert_valid(db, **kwargs)  # type: ignore[arg-type]


def test_p2_08_i9_epoch_never_decreases_and_moves_as_expected(valid_template: Path, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    shutil.copy2(valid_template, db)
    assert violations(db, previous_epoch=99) == {("I9", ("1",))}
    assert violations(db, expect_epoch=2) == {("I9", ("1",))}
    assert violations(db, previous_epoch=1, expect_epoch=1) == set()


def test_p2_08_strict_mode_never_treats_an_unreadable_journal_as_valid(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    db.write_bytes(b"garbage" * 100)
    with pytest.raises(InvariantViolation):
        assert_valid(db)
    assert violations(db) == {("I10", ("None",))}
