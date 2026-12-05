"""Crash during classification (P2-17), repeated restarts (P2-18), takeover (P2-42), lease busy (P2-40).

The unrestarted fixture is a real killed session: two forwarded calls, one of them cancelled, then SIGKILL
(the CP4 and CP8 shapes). A call in INTENT_RECORDED (the CP2 shape) is added through the Journal API,
because only one process can die per session; the Journal API row is still left by a previous lease holder.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.crash import (
    Receipts,
    killed,
    mark_state_fault,
    pid_alive,
    restart,
    start_faulted_proxy,
    tool_call,
    transcript,
    wait_for,
)
from tests.support.invariants import assert_valid, check_no_false_completion, check_write_ahead_intent
from tests.support.launcher import Fault, run_launched
from tests.support.proc import ECHO_CONTRACT, FAKE_UPSTREAM, handshake

from rewind.journal.store import Journal

R = "RESTART_IN_DOUBT"


def _states(db: Path) -> dict[str, str]:
    conn = snapshots.ro_connect(db)
    try:
        return {str(r["jsonrpc_id"]): str(r["state"]) for r in snapshots.table_rows(conn, "tool_calls")}
    finally:
        conn.close()


@pytest.fixture
def unrestarted(tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [mark_state_fault("CANCEL_REQUESTED")], receipts=receipts.path, scenario="hold-call")
    try:
        handshake(proc)
        tool_call(proc, 7)
        tool_call(proc, 8)
        wait_for(lambda: list(_states(db).values()) == ["FORWARDED", "FORWARDED"])
        proc.send_json({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 8}})
        killed(proc)
    finally:
        proc.stop()
    with Journal.open(db) as journal:
        journal.record_proxy_session(session_id="s-extra", tx_id="t-extra")
        journal.record_tool_intent(
            call_id="c-extra",
            tx_id="t-extra",
            jsonrpc_id="9",
            tool_name="echo",
            business_key=None,
            business_key_trust=None,
            arguments_sha256="c" * 64,
        )
    assert _states(db) == {"7": "FORWARDED", "8": "CANCEL_REQUESTED", "9": "INTENT_RECORDED"}
    return db


def test_p2_17_kill_inside_classification_then_next_start_classifies(unrestarted: Path, tmp_path: Path) -> None:
    db = unrestarted
    rows, events = _states(db), snapshots.events(db)
    epoch = snapshots.lease_row(db)["epoch"]
    spawn = tmp_path / "spawn"
    # Before the second RESTART_IN_DOUBT insert: the first moved row exists only inside the open transaction.
    fault = Fault("sqlite3:connect", "kill_sql", "before", params={"contains": "INSERT INTO journal_events", "nth": 2})
    proc = start_faulted_proxy(db, [fault], receipts=tmp_path / "receipts-k", spawn_log=spawn)
    try:
        assert proc.wait(timeout=20) == -9
    finally:
        proc.stop()
    assert spawn.read_text() == ""  # the upstream never started
    assert _states(db) == rows
    assert snapshots.events(db) == events
    assert snapshots.lease_row(db)["epoch"] == epoch + 1  # adoption committed, classification did not
    again = restart(db, tmp_path / "receipts-b")
    assert again.classified == 3
    assert _states(db) == {"7": "IN_DOUBT", "8": "IN_DOUBT", "9": "IN_DOUBT"}
    assert sorted(e["call_id"] for e in snapshots.events(db) if e["event_type"] == R) == sorted(
        {e["call_id"] for e in events}
    )
    assert_valid(db, prior_events=events, classified_tx_ids=frozenset())


def test_p2_18_five_starts_classify_once(unrestarted: Path, tmp_path: Path) -> None:
    db = unrestarted
    prior = snapshots.events(db)
    epoch = snapshots.lease_row(db)["epoch"]
    counts = [restart(db, tmp_path / f"receipts-{n}").classified for n in range(5)]
    assert counts == [3, 0, 0, 0, 0]
    assert len([e for e in snapshots.events(db) if e["event_type"] == R]) == 3
    assert snapshots.lease_row(db)["epoch"] == epoch + 5
    assert_valid(db, prior_events=prior, previous_epoch=epoch, expect_epoch=epoch + 5, classified_tx_ids=frozenset())


def test_p2_42_takeover_after_sigkill_leaves_the_upstream_running(tmp_path: Path) -> None:
    """UD-19 (document only): A's upstream survives A's SIGKILL; B still takes the lease and classifies."""

    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [], receipts=receipts.path, scenario="hold-open")
    upstream_pid = 0
    try:
        handshake(proc)
        tool_call(proc, 7)
        wait_for(lambda: list(_states(db).values()) == ["FORWARDED"])
        upstream_pid = receipts.started_pids()[0]
        os.kill(proc.proc.pid, signal.SIGKILL)  # A only, not its upstream
        assert proc.wait(timeout=20) == -9
        frames = transcript(proc)
        epoch = snapshots.lease_row(db)["epoch"]
        assert pid_alive(upstream_pid)  # the lock descriptor is not inherited, and nothing killed the child
        again = restart(db, tmp_path / "receipts-b")  # immediately: no lease-busy error
        assert again.returncode == 0, again.stderr
        assert again.classified == 1
        assert pid_alive(upstream_pid)
    finally:
        proc.stop()
        if upstream_pid:
            try:
                os.kill(upstream_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    assert snapshots.lease_row(db)["epoch"] == epoch + 1
    assert [e["event_type"] for e in snapshots.events(db)] == ["INTENT_RECORDED", "FORWARDED", R]
    assert_valid(db, expect_epoch=epoch + 1, classified_tx_ids=frozenset())
    check_write_ahead_intent(db, receipts.tool_calls())
    check_no_false_completion(db, frames)


def test_p2_40_second_proxy_is_refused_and_the_first_is_unaffected(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [], receipts=receipts.path)
    try:
        handshake(proc)
        epoch = snapshots.lease_row(db)["epoch"]
        spawn = tmp_path / "spawn-b"
        started = time.monotonic()
        refused = run_launched(
            ["proxy", "--db", db, "--contract", ECHO_CONTRACT, "--upstream", sys.executable, FAKE_UPSTREAM],
            [Fault("asyncio:create_subprocess_exec", "spawn_log", params={"path": str(spawn)})],
        )
        elapsed = time.monotonic() - started
        assert refused.returncode == 2, refused.stderr
        assert "journal lock is held" in refused.stderr and "Traceback" not in refused.stderr
        assert elapsed < 2, elapsed
        assert spawn.read_text() == ""  # created empty by the launcher: the upstream was never spawned
        assert snapshots.lease_row(db)["epoch"] == epoch
        tool_call(proc, 7)
        reply = proc.read_json()
        assert reply["id"] == 7 and "result" in reply
        proc.close_stdin()
        assert proc.wait(timeout=20) == 0
    finally:
        proc.stop()
    assert_valid(db, expect_epoch=epoch)
