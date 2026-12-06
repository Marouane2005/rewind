"""Resolution after real killed sessions: P3-20 (real CP4 row), P3-31 (nothing is sent), P3-32 (restart classification).

The ``IN_DOUBT`` row comes from a proxy killed with SIGKILL after it forwarded a call (CP4) and from the next
proxy start that classifies it. The resolution is written through ``Journal.resolve_in_doubt`` in most tests and
through the real ``journal in-doubt`` and ``journal resolve`` commands in the last one.
"""

from __future__ import annotations

import inspect
import json
import subprocess
import sys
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
    wait_for,
)
from tests.support.invariants import assert_valid
from tests.support.proc import handshake

from rewind.journal.store import Journal

F = "FORWARDED"
INTENT, OBSERVED, CANCEL, RESTART = "INTENT_RECORDED", "RESPONSE_OBSERVED", "CANCEL_REQUESTED", "RESTART_IN_DOUBT"


@pytest.fixture
def cp4(tmp_path: Path) -> tuple[Path, Receipts]:
    """A journal whose only call was forwarded, whose proxy was killed, and which a restart then classified."""

    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [mark_state_fault(F)], receipts=receipts.path, scenario="hold-call")
    try:
        handshake(proc)
        tool_call(proc, 7)
        killed(proc)
    finally:
        proc.stop()
    wait_for(lambda: len(receipts.tool_calls()) == 1)
    again = restart(db, tmp_path / "receipts-b")
    assert again.returncode == 0 and again.classified == 1
    return db, receipts


def _only_call(db: Path) -> tuple[str, str]:
    conn = snapshots.ro_connect(db)
    try:
        (row,) = snapshots.table_rows(conn, "tool_calls")
    finally:
        conn.close()
    assert row["state"] == "IN_DOUBT"
    return str(row["call_id"]), str(row["tx_id"])


def test_p3_20_resolving_a_call_left_by_a_killed_session(cp4: tuple[Path, Receipts]) -> None:
    db, _receipts = cp4
    call_id, tx_id = _only_call(db)
    before_row = snapshots.table_rows(snapshots.ro_connect(db), "tool_calls")
    before_events = snapshots.events(db)
    assert [e["event_type"] for e in before_events] == ["INTENT_RECORDED", "FORWARDED", "RESTART_IN_DOUBT"]
    with Journal.open(db) as journal:
        resolution_id = journal.resolve_in_doubt(
            call_id=call_id,
            tx_id=tx_id,
            decision="CONFIRMED_APPLIED",
            evidence="EXTERNALLY_RECONCILED",
            note="the upstream record exists",
            supersede=False,
        )
    (resolution,) = snapshots.table_rows(snapshots.ro_connect(db), "operator_resolutions")
    assert resolution["resolution_id"] == resolution_id and resolution["compensation_id"] is None
    events = snapshots.events(db)
    assert events[:3] == before_events
    assert [e["event_type"] for e in events[3:]] == ["OPERATOR_RESOLVED"]
    assert events[3]["seq"] == 4 and events[3]["created_at"] == resolution["created_at"]
    assert snapshots.table_rows(snapshots.ro_connect(db), "tool_calls") == before_row
    assert_valid(db, prior_events=before_events, classified_tx_ids=frozenset())


def test_p3_31_nothing_is_ever_sent_after_a_resolution(cp4: tuple[Path, Receipts], tmp_path: Path) -> None:
    db, receipts = cp4
    sent_before = receipts.tool_calls()
    assert len(sent_before) == 1  # the one call the killed session forwarded
    call_id, tx_id = _only_call(db)
    with Journal.open(db) as journal:
        journal.resolve_in_doubt(
            call_id=call_id,
            tx_id=tx_id,
            decision="CONFIRMED_NOT_APPLIED",
            evidence="RESPONSE_CONFIRMED",
            note="not applied; recorded only",
            supersede=False,
        )
    assert receipts.tool_calls() == sent_before  # the first upstream's receipt log did not change
    later = restart(db, tmp_path / "receipts-c")  # a new session after the resolution
    assert later.returncode == 0 and later.classified == 0
    assert not later.receipts.tool_calls()  # and the new upstream received no tools/call either
    assert not run_cli("journal", "verify", "--db", db).returncode


def test_p3_31_the_resolve_path_has_no_upstream_inputs_and_does_not_load_the_proxy() -> None:
    parameters = set(inspect.signature(Journal.resolve_in_doubt).parameters) - {"self"}
    assert parameters == {"call_id", "tx_id", "decision", "evidence", "note", "supersede"}
    probe = (
        "import sys\n"
        "from rewind.journal.store import Journal\n"
        "loaded = sorted(m for m in sys.modules if m.startswith(('rewind.proxy', 'asyncio.subprocess')))\n"
        "raise SystemExit('loaded: ' + ', '.join(loaded) if loaded else 0)\n"
    )
    completed = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, timeout=60)
    assert completed.returncode == 0, completed.stderr


def test_p3_32_restart_classification_ignores_resolved_calls(cp4: tuple[Path, Receipts], tmp_path: Path) -> None:
    db, _receipts = cp4
    call_id, tx_id = _only_call(db)
    with Journal.open(db) as journal:
        journal.resolve_in_doubt(
            call_id=call_id,
            tx_id=tx_id,
            decision="ACCEPTED_UNKNOWN",
            evidence=None,
            note="closed without an outcome",
            supersede=False,
        )
        # A different, still pending call left by this (about to end) lease holder.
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
    events_before = snapshots.events(db)
    counts = [restart(db, tmp_path / f"receipts-{n}").classified for n in range(3)]
    assert counts == [1, 0, 0]  # only the other call is classified
    new = snapshots.events(db)[len(events_before) :]
    assert [(e["call_id"], e["event_type"]) for e in new] == [("c-extra", "RESTART_IN_DOUBT")]
    conn = snapshots.ro_connect(db)
    try:
        states = {str(r["call_id"]): str(r["state"]) for r in snapshots.table_rows(conn, "tool_calls")}
    finally:
        conn.close()
    assert set(states.values()) == {"IN_DOUBT"}
    restart_events = [e for e in snapshots.events(db) if e["event_type"] == "RESTART_IN_DOUBT"]
    assert sorted(e["call_id"] for e in restart_events) == sorted({e["call_id"] for e in restart_events})  # one each
    assert_valid(db, prior_events=events_before, classified_tx_ids=frozenset())


def test_p3_20_and_p3_31_the_commands_resolve_a_call_left_by_a_killed_session(
    cp4: tuple[Path, Receipts], tmp_path: Path
) -> None:
    """The same row as P3-20, now through ``in-doubt`` and ``resolve`` as real subprocesses."""

    db, receipts = cp4
    sent_before = receipts.tool_calls()
    call_id, tx_id = _only_call(db)
    listed = run_cli("journal", "in-doubt", "--db", db, "--format", "json")
    assert listed.returncode == 0, listed.stderr
    (call,) = json.loads(listed.stdout)["calls"]
    assert (call["call_id"], call["tx_id"]) == (call_id, tx_id)
    assert call["last_event"]["event_type"] == "RESTART_IN_DOUBT" and call["last_event"]["seq"] == 3
    assert call["cancel_requested"] is False and call["resolution_status"] == "UNRESOLVED"

    resolved = run_cli(
        "journal", "resolve", call_id, "--db", db, "--tx", tx_id, "--decision", "CONFIRMED_NOT_APPLIED",
        "--evidence", "EXTERNALLY_RECONCILED", "--note", "checked the upstream ledger by hand",
    )  # fmt: skip
    assert resolved.returncode == 0, resolved.stderr
    assert resolved.stdout == (
        f"resolved call_id={call_id} tx_id={tx_id} decision=CONFIRMED_NOT_APPLIED "
        "evidence=EXTERNALLY_RECONCILED resolution_id=1\n"
    )
    assert [e["event_type"] for e in snapshots.events(db)][-1] == "OPERATOR_RESOLVED"
    after = json.loads(run_cli("journal", "in-doubt", "--db", db, "--format", "json").stdout)
    assert after["calls"] == []  # resolved calls leave the default list
    report = json.loads(run_cli("report", "reconciliation", "--db", db, "--format", "json").stdout)
    assert (report["in_doubt_total"], report["unresolved"], report["resolved"]) == (1, 0, 1)
    assert receipts.tool_calls() == sent_before  # the upstream was never contacted
    later = restart(db, tmp_path / "receipts-cli")
    assert later.returncode == 0 and later.classified == 0 and not later.receipts.tool_calls()
    assert_valid(db, classified_tx_ids=frozenset())


# P3-43 over real killed sessions: (fault, upstream scenario, cancel first, events after restart).
ORIGINS = {
    "CP2": (kill_at(f"{STORE}:Journal.record_tool_intent", when="after"), "echo", False, [INTENT, RESTART]),
    "CP3": (mark_state_fault(F, when="before"), "echo", False, [INTENT, RESTART]),
    "CP4": (mark_state_fault(F), "hold-call", False, [INTENT, F, RESTART]),
    "CP5": (
        kill_at(f"{STORE}:_append_event", when="after", arg_index=3, arg_equals=OBSERVED),
        "echo",
        False,
        [INTENT, F, RESTART],
    ),
    "CP8": (mark_state_fault(CANCEL), "hold-call", True, [INTENT, F, CANCEL, RESTART]),
}


@pytest.mark.parametrize("name", list(ORIGINS))
def test_p3_43_in_doubt_reports_the_origin_of_each_killed_session(name: str, tmp_path: Path) -> None:
    """P3-43: ``last_event`` and ``cancel_requested`` are right for CP2, CP3, CP4, CP5 and CP8 (real SIGKILL)."""

    fault, scenario, cancel, history = ORIGINS[name]
    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    receipts = Receipts(tmp_path / "receipts-a")
    proc = start_faulted_proxy(db, [fault], receipts=receipts.path, scenario=scenario)
    try:
        handshake(proc)
        tool_call(proc, 7)
        if cancel:
            wait_for(lambda: "FORWARDED" in {str(e["event_type"]) for e in snapshots.events(db)})
            proc.send_json({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}})
        killed(proc)
    finally:
        proc.stop()
    again = restart(db, tmp_path / "receipts-b")
    assert again.returncode == 0 and again.classified == 1
    assert [e["event_type"] for e in snapshots.events(db)] == history

    listed = run_cli("journal", "in-doubt", "--db", db, "--format", "json")
    assert listed.returncode == 0, listed.stderr
    (call,) = json.loads(listed.stdout)["calls"]
    assert call["last_event"]["event_type"] == RESTART
    assert call["last_event"]["seq"] == len(history)
    assert call["cancel_requested"] is cancel
    assert call["resolution_status"] == "UNRESOLVED"
    text = run_cli("journal", "in-doubt", "--db", db).stdout
    assert f"cancel_requested: {'true' if cancel else 'false'}" in text
    assert_valid(db, classified_tx_ids=frozenset())
