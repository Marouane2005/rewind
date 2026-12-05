"""Crash recovery with real SIGKILL subprocesses (test plan 5.2 and the crash-point table in section 4).

The proxy is launched through H1 with a named kill point (a wrapped journal function in the child, no
production hook), a fake upstream that logs every message it receives (H2), and a client transcript (H7).
After the kill a plain proxy is started on the same journal. Rows, events, receipts, the transcript and
invariants INTENT1-INTENT12 are then asserted. Waits are condition polls, never fixed sleeps.

P2-03, P2-10 to P2-16, P2-21, P2-22 (CP7 is the clean completion of P2-03 and P2-22).
"""

from __future__ import annotations

import os
import signal
from dataclasses import dataclass
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.crash import (
    STORE,
    Receipts,
    kill_at,
    killed,
    mark_state_fault,
    restart,
    start_faulted_proxy,
    tool_call,
    transcript,
    wait_for,
)
from tests.support.invariants import assert_valid, check_no_false_completion, check_write_ahead_intent
from tests.support.launcher import Fault
from tests.support.proc import handshake

INTENT, F, C, R, OBSERVED = (
    "INTENT_RECORDED",
    "FORWARDED",
    "CANCEL_REQUESTED",
    "RESTART_IN_DOUBT",
    "RESPONSE_OBSERVED",
)


@dataclass(frozen=True)
class CrashPoint:
    fault: Fault
    scenario: str
    before: str | None  # row state left by the killed process (None: no row)
    history: list[str]  # exact events after restart
    state: str | None  # row state after restart
    upstream_calls: int
    classified: int
    cancel: bool = False


CRASH_POINTS = {
    "CP1": CrashPoint(
        kill_at(f"{STORE}:_append_event", when="after", arg_index=3, arg_equals=INTENT), "echo", None, [], None, 0, 0
    ),
    "CP2": CrashPoint(
        kill_at(f"{STORE}:Journal.record_tool_intent", when="after"), "echo", INTENT, [INTENT, R], "IN_DOUBT", 0, 1
    ),
    "CP3": CrashPoint(mark_state_fault(F, when="before"), "echo", INTENT, [INTENT, R], "IN_DOUBT", 1, 1),
    "CP4": CrashPoint(mark_state_fault(F), "hold-call", F, [INTENT, F, R], "IN_DOUBT", 1, 1),
    "CP5": CrashPoint(
        kill_at(f"{STORE}:_append_event", when="after", arg_index=3, arg_equals=OBSERVED),
        "echo",
        F,
        [INTENT, F, R],
        "IN_DOUBT",
        1,
        1,
    ),
    "CP6": CrashPoint(mark_state_fault(OBSERVED), "echo", OBSERVED, [INTENT, F, OBSERVED], OBSERVED, 1, 0),
    "CP8": CrashPoint(mark_state_fault(C), "hold-call", C, [INTENT, F, C, R], "IN_DOUBT", 1, 1, cancel=True),
}
TEST_ID = {
    "CP1": "P2-10",
    "CP2": "P2-11",
    "CP3": "P2-12",
    "CP4": "P2-13",
    "CP5": "P2-14",
    "CP6": "P2-15",
    "CP8": "P2-16",
}


def _rows(db: Path) -> list[tuple[str, str]]:
    conn = snapshots.ro_connect(db)
    try:
        return [(str(r["call_id"]), str(r["state"])) for r in snapshots.table_rows(conn, "tool_calls")]
    finally:
        conn.close()


def _history(db: Path) -> list[str]:
    return [str(e["event_type"]) for e in snapshots.events(db)]


def _fresh_journal(tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    return db


def _assert_restart_receipts(restarted_receipts: Receipts) -> None:
    """P2-21: the restarted proxy sent the upstream only initialize and initialized."""

    lines = restarted_receipts.lines()
    assert [(x["kind"], x.get("method"), x.get("id")) for x in lines[1:]] == [
        ("request", "initialize", "1"),
        ("notification", "notifications/initialized", None),
    ]
    assert lines[0]["kind"] == "started"
    assert not restarted_receipts.tool_calls()


@pytest.mark.parametrize("name", list(CRASH_POINTS), ids=lambda n: f"{TEST_ID[n]}-{n}")
def test_crash_point_then_restart(name: str, tmp_path: Path) -> None:
    point = CRASH_POINTS[name]
    db = _fresh_journal(tmp_path)
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [point.fault], receipts=receipts.path, scenario=point.scenario)
    try:
        handshake(proc)
        tool_call(proc, 7)
        if point.cancel:
            wait_for(lambda: "FORWARDED" in {s for _c, s in _rows(db)})
            proc.send_json({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}})
        frames = killed(proc)
    finally:
        proc.stop()
    if point.upstream_calls:
        wait_for(lambda: len(receipts.tool_calls()) == point.upstream_calls)
    assert len(receipts.tool_calls()) == point.upstream_calls

    # State left by the killed process (Phase 1 behaviour, spec 2.7): nothing was classified yet.
    assert [s for _c, s in _rows(db)] == ([] if point.before is None else [point.before])
    before_events = snapshots.events(db)
    epoch_after_kill = snapshots.lease_row(db)["epoch"]

    again = restart(db, tmp_path / "receipts-b")
    assert again.returncode == 0, again.stderr
    assert again.classified == point.classified
    _assert_restart_receipts(again.receipts)

    assert [s for _c, s in _rows(db)] == ([] if point.state is None else [point.state])
    assert _history(db) == point.history
    for event in snapshots.events(db):
        if event["event_type"] == R:
            assert event["evidence_kind"] is None and event["payload_sha256"] is None
    assert snapshots.lease_row(db)["epoch"] == epoch_after_kill + 1
    # P2-14 / P2-15: no result frame reaches the client for a call that did not complete C3 before the kill.
    assert not [f for f in frames if "result" in f and f.get("id") == 7]
    assert_valid(
        db,
        prior_events=before_events,
        previous_epoch=epoch_after_kill,
        expect_epoch=epoch_after_kill + 1,
        classified_tx_ids=frozenset(),
    )
    check_write_ahead_intent(db, receipts.tool_calls())
    check_no_false_completion(db, frames)


def test_p2_03_clean_session_three_calls(tmp_path: Path) -> None:
    """P2-03 (CP7 and the completion path): exact history per call, I11, I12, then a restart changes nothing."""

    db = _fresh_journal(tmp_path)
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [], receipts=receipts.path)
    try:
        handshake(proc)
        for index in range(3):
            tool_call(proc, 10 + index, str(index))
        proc.close_stdin()
        assert proc.wait(timeout=20) == 0
        frames = transcript(proc)
    finally:
        proc.stop()
    conn = snapshots.ro_connect(db)
    try:
        events = snapshots.table_rows(conn, "journal_events")
    finally:
        conn.close()
    per_call: dict[str, list[str]] = {}
    for event in events:
        per_call.setdefault(str(event["call_id"]), []).append(str(event["event_type"]))
        if event["event_type"] == OBSERVED:
            assert event["evidence_kind"] == "RESPONSE_CONFIRMED" and len(str(event["payload_sha256"])) == 64
    assert list(per_call.values()) == [[INTENT, F, OBSERVED]] * 3
    assert sum(1 for f in frames if "result" in f and f.get("id") != 1) == 3
    assert_valid(db)
    check_write_ahead_intent(db, receipts.tool_calls())
    check_no_false_completion(db, frames)
    # P2-04 on the same journal: a later start logs 0 and appends nothing.
    before = snapshots.events(db)
    again = restart(db, tmp_path / "receipts-b")
    assert again.classified == 0 and snapshots.events(db) == before
    assert_valid(db)


@pytest.mark.parametrize("k", [1, 5, 10, 19])
def test_p2_22_external_sigkill_during_a_stream_of_calls(k: int, tmp_path: Path) -> None:
    """P2-22: 20 pipelined calls, replies gated by a release file; SIGKILL from the test after the k-th receipt."""

    db = _fresh_journal(tmp_path)
    receipts = Receipts(tmp_path / "receipts-a")
    release = tmp_path / "release"
    release.write_text("go")  # replies flow; the kill races them, and the invariants must hold either way
    proc = start_faulted_proxy(db, [], receipts=receipts.path, scenario="release-file", release=release)
    try:
        handshake(proc)
        for index in range(20):
            tool_call(proc, 100 + index, str(index))
        wait_for(lambda: len(receipts.tool_calls()) >= k)
        os.kill(proc.proc.pid, signal.SIGKILL)
        assert proc.wait(timeout=20) == -9
        frames = transcript(proc)
    finally:
        proc.stop()
    before_events = snapshots.events(db)
    epoch = snapshots.lease_row(db)["epoch"]
    again = restart(db, tmp_path / "receipts-b")
    assert again.returncode == 0, again.stderr

    received = receipts.tool_calls()
    ids = [x["id"] for x in received]
    assert len(ids) == len(set(ids)), "a JSON-RPC id reached the upstream twice"
    states = [s for _c, s in _rows(db)]
    assert set(states) <= {"IN_DOUBT", "RESPONSE_OBSERVED"}
    assert_valid(
        db, prior_events=before_events, previous_epoch=epoch, expect_epoch=epoch + 1, classified_tx_ids=frozenset()
    )
    check_write_ahead_intent(db, received)
    check_no_false_completion(db, frames)
    assert again.classified == states.count("IN_DOUBT")
