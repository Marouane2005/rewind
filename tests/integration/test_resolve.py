"""The fenced resolution write path (P3-20 to P3-30, Journal API level).

The command line is built in step 3, so every test here calls ``Journal.resolve_in_doubt`` directly. The
test plan rows that name the ``rewind journal resolve`` command (P3-22 usage errors, P3-24 missing option,
P3-28 b, P3-30 CLI halves, P3-31 option scan) are not covered here.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.support import snapshots
from tests.support.damage import FileState, corrupt_freeblock_pointer
from tests.support.in_doubt import CALLS, build_in_doubt_journal
from tests.support.invariants import assert_valid

from rewind.errors import FencingError, JournalCorruptionError, JournalError, LeaseError, ResolutionRefusedError
from rewind.journal import store
from rewind.journal.store import Journal

REPO = Path(__file__).resolve().parents[2]
LOST = CALLS["lost"]
RESTART = CALLS["restart"]


@pytest.fixture
def doubt(tmp_path: Path) -> Journal:
    journal = build_in_doubt_journal(tmp_path / "journal.sqlite")
    try:
        yield journal
    finally:
        journal.close()


def _db(journal: Journal) -> Path:
    assert journal.db_path is not None
    return journal.db_path


def _resolve(journal: Journal, call: tuple[str, str], **overrides: Any) -> int:
    args: dict[str, Any] = {
        "call_id": call[0],
        "tx_id": call[1],
        "decision": "CONFIRMED_APPLIED",
        "evidence": "EXTERNALLY_RECONCILED",
        "note": "checked in the target system",
        "supersede": False,
    }
    args.update(overrides)
    return journal.resolve_in_doubt(**args)


def _rows(db: Path, table: str) -> list[dict[str, Any]]:
    conn = snapshots.ro_connect(db)
    try:
        return snapshots.table_rows(conn, table)
    finally:
        conn.close()


def _call_row(db: Path, call: tuple[str, str]) -> dict[str, Any]:
    return next(r for r in _rows(db, "tool_calls") if (r["call_id"], r["tx_id"]) == call)


def _digests(db: Path) -> dict[str, str]:
    return snapshots.preserved_digests(db)


def _epoch(db: Path) -> int:
    return int(snapshots.lease_row(db)["epoch"])


def test_p3_20_resolve_appends_one_row_and_one_event_and_leaves_the_call_alone(doubt: Journal) -> None:
    db = _db(doubt)
    before_call = _call_row(db, RESTART)
    before_events = snapshots.events(db)
    before_digests = _digests(db)
    assert before_call["state"] == "IN_DOUBT"

    resolution_id = _resolve(doubt, RESTART, note="found the record in the ledger")

    rows = _rows(db, "operator_resolutions")
    assert len(rows) == 1 and rows[0]["resolution_id"] == resolution_id
    row = rows[0]
    assert (row["call_id"], row["tx_id"], row["compensation_id"]) == (*RESTART, None)
    assert (row["decision"], row["evidence"], row["note"]) == (
        "CONFIRMED_APPLIED",
        "EXTERNALLY_RECONCILED",
        "found the record in the ledger",
    )
    events = snapshots.events(db)
    assert events[: len(before_events)] == before_events  # earlier events unchanged
    added = events[len(before_events) :]
    assert len(added) == 1
    event = added[0]
    previous = max(e["seq"] for e in before_events if (e["call_id"], e["tx_id"]) == RESTART)
    assert (event["call_id"], event["tx_id"], event["seq"]) == (*RESTART, previous + 1)
    assert event["event_type"] == "OPERATOR_RESOLVED"
    assert event["evidence_kind"] == "EXTERNALLY_RECONCILED" and event["payload_sha256"] is None
    assert event["created_at"] == row["created_at"]  # one clock reading for both
    assert _call_row(db, RESTART) == before_call  # the tool_calls row is byte-identical
    after = _digests(db)
    assert {t for t in after if after[t] != before_digests[t]} == {"journal_events", "operator_resolutions"}
    assert_valid(db, expect_epoch=doubt.epoch)


@pytest.mark.parametrize(
    ("decision", "evidence"),
    [
        ("CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED"),
        ("CONFIRMED_APPLIED", "RESPONSE_CONFIRMED"),
        ("CONFIRMED_NOT_APPLIED", "EXTERNALLY_RECONCILED"),
        ("CONFIRMED_NOT_APPLIED", "RESPONSE_CONFIRMED"),
        ("ACCEPTED_UNKNOWN", None),
    ],
)
def test_p3_21_every_valid_decision_and_evidence_combination(
    doubt: Journal, decision: str, evidence: str | None
) -> None:
    db = _db(doubt)
    _resolve(doubt, LOST, decision=decision, evidence=evidence)
    (row,) = _rows(db, "operator_resolutions")
    assert (row["decision"], row["evidence"]) == (decision, evidence)
    event = next(e for e in snapshots.events(db) if e["event_type"] == "OPERATOR_RESOLVED")
    assert event["evidence_kind"] == evidence
    assert_valid(db, expect_epoch=doubt.epoch)


def _unchanged_after_refusal(doubt: Journal, action: Any) -> str:
    """Run ``action`` expecting ``ResolutionRefusedError``; nothing may be written. Returns the message."""

    db = _db(doubt)
    before = _digests(db)
    lease = snapshots.lease_row(db)
    with pytest.raises(ResolutionRefusedError) as raised:
        action()
    assert _digests(db) == before
    assert snapshots.lease_row(db) == lease
    assert not doubt.connection.in_transaction
    assert_valid(db, expect_epoch=doubt.epoch)
    return str(raised.value)


@pytest.mark.parametrize(
    ("overrides", "needle"),
    [
        ({"decision": "ACCEPTED_UNKNOWN", "evidence": "RESPONSE_CONFIRMED"}, "ACCEPTED_UNKNOWN"),
        ({"decision": "CONFIRMED_APPLIED", "evidence": None}, "evidence"),
        ({"decision": "CONFIRMED_NOT_APPLIED", "evidence": None}, "evidence"),
        ({"decision": "CONFIRMED_APPLIED", "evidence": "TRANSPORT_LOST"}, "evidence"),
        ({"decision": "MAYBE", "evidence": None}, "decision"),
        ({"decision": "confirmed_applied"}, "decision"),
        ({"note": ""}, "note"),
        ({"note": "   \t "}, "note"),
        ({"note": "x" * 2001}, "2000"),
    ],
    ids=[
        "unknown-with-evidence",
        "applied-without-evidence",
        "not-applied-without-evidence",
        "evidence-outside-vocabulary",
        "unknown-decision",
        "decision-is-case-sensitive",
        "empty-note",
        "blank-note",
        "note-2001",
    ],
)
def test_p3_22_argument_rules_refuse_before_any_write(doubt: Journal, overrides: dict[str, Any], needle: str) -> None:
    message = _unchanged_after_refusal(doubt, lambda: _resolve(doubt, LOST, **overrides))
    assert needle in message
    assert "\n" not in message


@pytest.mark.parametrize("code", [*range(0x20), 0x7F], ids=lambda c: f"U+{c:04X}")
def test_p3_22_every_control_character_in_a_note_is_refused(doubt: Journal, code: int) -> None:
    message = _unchanged_after_refusal(doubt, lambda: _resolve(doubt, LOST, note=f"before{chr(code)}after"))
    assert "control character" in message
    assert "\n" not in message and chr(code) not in message if code >= 0x20 else "\n" not in message


def test_p3_22_a_note_of_exactly_2000_characters_is_accepted_and_stored_verbatim(doubt: Journal) -> None:
    note = " é" + "x" * 1996 + "ü "
    assert len(note) == 2000
    _resolve(doubt, LOST, note=note)
    assert _rows(_db(doubt), "operator_resolutions")[0]["note"] == note


@pytest.mark.parametrize("name", ["intent", "forwarded", "cancel", "response"])
def test_p3_23_a_call_that_is_not_in_doubt_is_refused_and_the_message_names_the_state(
    doubt: Journal, name: str
) -> None:
    state = _call_row(_db(doubt), CALLS[name])["state"]
    assert state != "IN_DOUBT"
    message = _unchanged_after_refusal(doubt, lambda: _resolve(doubt, CALLS[name]))
    assert state in message and "IN_DOUBT" in message
    assert "\n" not in message


def test_p3_24_an_unknown_call_or_another_transaction_is_refused(doubt: Journal) -> None:
    assert "does not exist" in _unchanged_after_refusal(doubt, lambda: _resolve(doubt, ("c-nope", "t1")))
    # c-lost exists, but only under t1.
    assert "does not exist" in _unchanged_after_refusal(doubt, lambda: _resolve(doubt, ("c-lost", "t0")))
    assert "does not exist" in _unchanged_after_refusal(doubt, lambda: _resolve(doubt, ("c-restart", "t1")))


def test_p3_25_a_second_resolution_needs_supersede_and_history_is_kept(doubt: Journal) -> None:
    db = _db(doubt)
    first = _resolve(doubt, LOST, note="first look")
    first_row = _rows(db, "operator_resolutions")[0]
    message = _unchanged_after_refusal(doubt, lambda: _resolve(doubt, LOST, note="second look"))
    assert "supersede" in message
    second = _resolve(
        doubt, LOST, decision="CONFIRMED_NOT_APPLIED", evidence="RESPONSE_CONFIRMED", note="second look", supersede=True
    )
    third = _resolve(doubt, LOST, decision="ACCEPTED_UNKNOWN", evidence=None, note="giving up", supersede=True)
    assert first < second < third
    rows = _rows(db, "operator_resolutions")
    assert [r["resolution_id"] for r in rows] == [first, second, third]
    assert rows[0] == first_row  # earlier rows byte-identical
    events = [e for e in snapshots.events(db) if e["event_type"] == "OPERATOR_RESOLVED" and e["call_id"] == "c-lost"]
    assert [e["evidence_kind"] for e in events] == [None if r["evidence"] is None else r["evidence"] for r in rows]
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)
    assert _call_row(db, LOST)["state"] == "IN_DOUBT"
    assert_valid(db, expect_epoch=doubt.epoch)


def test_p3_25_supersede_without_a_first_resolution_is_allowed(doubt: Journal) -> None:
    """The flag only lifts the refusal; it does not require an earlier resolution."""

    _resolve(doubt, LOST, supersede=True)
    assert len(_rows(_db(doubt), "operator_resolutions")) == 1


def test_p3_26_resolutions_and_events_are_append_only_for_a_raw_connection(doubt: Journal) -> None:
    db = _db(doubt)
    _resolve(doubt, LOST)
    counts = {t: len(_rows(db, t)) for t in ("operator_resolutions", "journal_events")}
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        for statement in (
            "UPDATE operator_resolutions SET note = 'edited'",
            "DELETE FROM operator_resolutions",
            "UPDATE journal_events SET evidence_kind = NULL WHERE event_type = 'OPERATOR_RESOLVED'",
            "DELETE FROM journal_events WHERE event_type = 'OPERATOR_RESOLVED'",
        ):
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                raw.execute(statement)
    finally:
        raw.close()
    assert {t: len(_rows(db, t)) for t in counts} == counts
    assert_valid(db, expect_epoch=doubt.epoch)


@pytest.mark.parametrize("point", ["RP1", "RP2"])
def test_p3_27_raise_inside_the_transaction_leaves_neither_row_nor_event(
    doubt: Journal, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    db = _db(doubt)
    before = _digests(db)
    real = store._append_event

    def boom(*args: Any, **kwargs: Any) -> None:
        if args[3] != "OPERATOR_RESOLVED":
            real(*args, **kwargs)
            return
        if point == "RP2":
            real(*args, **kwargs)
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(store, "_append_event", boom)
    with pytest.raises(sqlite3.OperationalError):
        _resolve(doubt, LOST)
    monkeypatch.undo()
    assert _digests(db) == before
    assert not doubt.connection.in_transaction
    _resolve(doubt, LOST)  # a retry succeeds
    assert len(_rows(db, "operator_resolutions")) == 1
    assert_valid(db, expect_epoch=doubt.epoch)


_KILL_CHILD = r"""
import os, signal, sys
sys.path.insert(0, sys.argv[1])
from rewind.journal import store
from rewind.journal.store import Journal

db, point = sys.argv[2], sys.argv[3]
real_append = store._append_event
def append(*args, **kwargs):
    if args[3] == "OPERATOR_RESOLVED":
        if point == "RP1":
            os.kill(os.getpid(), signal.SIGKILL)
        real_append(*args, **kwargs)
        if point == "RP2":
            os.kill(os.getpid(), signal.SIGKILL)
        return
    real_append(*args, **kwargs)
store._append_event = append
journal = Journal.open(db)
journal.resolve_in_doubt(call_id="c-lost", tx_id="t1", decision="CONFIRMED_APPLIED",
    evidence="EXTERNALLY_RECONCILED", note="n", supersede=False)
if point == "RP3":
    os.kill(os.getpid(), signal.SIGKILL)
"""


@pytest.mark.parametrize("point", ["RP1", "RP2", "RP3"])
def test_p3_27_kill_at_each_resolve_point(tmp_path: Path, point: str) -> None:
    db = tmp_path / "journal.sqlite"
    build_in_doubt_journal(db).close()
    before = _digests(db)
    epoch = _epoch(db)
    completed = subprocess.run(
        [sys.executable, "-c", _KILL_CHILD, str(REPO / "src"), str(db), point],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == -9, (completed.returncode, completed.stderr)  # a real SIGKILL
    resolutions = _rows(db, "operator_resolutions")
    events = [e for e in snapshots.events(db) if e["event_type"] == "OPERATOR_RESOLVED"]
    if point == "RP3":
        assert len(resolutions) == 1 and len(events) == 1
    else:
        assert resolutions == [] and events == []
        assert _digests(db) == before
    assert _epoch(db) == epoch + 1  # adoption committed, the resolution did or did not
    assert_valid(db, expect_epoch=epoch + 1)
    with Journal.open(db) as again:
        if point != "RP3":
            _resolve(again, LOST)  # a retry succeeds
        else:
            with pytest.raises(ResolutionRefusedError, match="supersede"):
                _resolve(again, LOST)
    assert_valid(db, expect_epoch=epoch + 2)


def test_p3_28_a_stale_token_or_epoch_is_a_fencing_error_and_nothing_is_written(doubt: Journal) -> None:
    db = _db(doubt)
    before = _digests(db)
    ran: list[str] = []
    doubt.after_fence = lambda: ran.append("body would run")
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        raw.execute("UPDATE proxy_leases SET epoch = epoch + 1, fence_token = 't' || hex(randomblob(32)) WHERE id = 1")
    finally:
        raw.close()
    with pytest.raises(FencingError):
        _resolve(doubt, LOST)
    assert ran == []  # refused at the fence, before the body
    assert _digests(db) == before
    assert not doubt.connection.in_transaction


def test_p3_28_a_replaced_lock_file_refuses_the_write(doubt: Journal) -> None:
    db = _db(doubt)
    before = _digests(db)
    lock = Path(str(db) + ".lock")
    lock.rename(str(lock) + ".moved")
    lock.write_bytes(b"")
    with pytest.raises(LeaseError, match="inode"):
        _resolve(doubt, LOST)
    assert _digests(db) == before


def test_p3_28_a_closed_journal_cannot_resolve(doubt: Journal) -> None:
    doubt.close()
    with pytest.raises(JournalError):
        _resolve(doubt, LOST)


def test_p3_29_damage_that_only_quick_check_sees_is_refused_before_a_resolve(tmp_path: Path) -> None:
    """UD-26. The command opens with ``quick_check=True`` (step 3); here the library open it relies on is tested."""

    db = tmp_path / "journal.sqlite"
    build_in_doubt_journal(db).close()
    corrupt_freeblock_pointer(db, "journal_events")
    before = FileState.of(db)
    with pytest.raises(JournalCorruptionError, match="quick_check"):
        Journal.open(db, quick_check=True)
    assert FileState.of(db) == before  # refused, not repaired, epoch not raised
    # Without quick_check the damage is not read, so an ordinary open adopts the journal (UD-26: in-doubt and
    # the report do not run it). Nothing is repaired either way.
    with Journal.open(db) as journal:
        assert journal.epoch == snapshots.lease_row(db)["epoch"]
