"""Kill points KP1 to KP6 around ``compensation run`` (P5-39) and the proxy interplay (P5-30, P5-60, P5-61).

Every kill is a self-inflicted SIGKILL from the H1 launcher, so no cleanup handler runs. The fake upstream's
receipt log shows what reached it; it never shows more than one ``tools/call`` per compensation.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from tests.support import comp_calls as h12
from tests.support import comp_cli as cc
from tests.support import comp_contracts as h13
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.crash import (
    Receipts,
    killed,
    mark_state_fault,
    pid_alive,
    restart,
    start_faulted_proxy,
    wait_for,
)
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault
from tests.support.proc import handshake, start_proxy

from rewind.journal.store import Journal

STORE = "rewind.journal.store:Journal."
INTENT, FORWARDED = "COMPENSATION_INTENT_RECORDED", "COMPENSATION_FORWARDED"
PLANNED_EVENT, OUTCOME = "COMPENSATION_PLANNED", "COMPENSATION_RESPONSE_OBSERVED"
RESTART = "COMPENSATION_RESTART_IN_DOUBT"

# point -> (fault, events right after the kill, state right after, tools/call receipts allowed)
POINTS: dict[str, tuple[Fault, list[str], str, int, tuple[int, ...]]] = {
    "KP1": (
        Fault("sqlite3:connect", "kill_sql", "after", params={"contains": "SET dispatch_recorded = 1 WHERE"}),
        [PLANNED_EVENT], "COMPENSATION_PLANNED", 0, (0,),
    ),
    "KP2": (
        Fault(f"{STORE}record_compensation_intent", "kill", "after"),
        [PLANNED_EVENT, INTENT], "COMPENSATION_PLANNED", 1, (0,),
    ),
    "KP3": (
        Fault(f"{STORE}record_compensation_forwarded", "kill", "after"),
        [PLANNED_EVENT, INTENT, FORWARDED], "COMPENSATION_PLANNED", 1, (0,),
    ),
    "KP4": (
        Fault("rewind.compensation.runner:await_response", "kill", "before"),
        [PLANNED_EVENT, INTENT, FORWARDED], "COMPENSATION_PLANNED", 1, (0, 1),
    ),
    "KP5": (
        Fault("sqlite3:connect", "kill_sql", "after", params={"contains": "resolution_recorded = 1"}),
        [PLANNED_EVENT, INTENT, FORWARDED], "COMPENSATION_PLANNED", 1, (1,),
    ),
}  # fmt: skip


def _second_call(env: cc.CompEnv) -> cc.CompEnv:
    """A second eligible call (c-2) with its own source file, added after the crash through the Journal API."""

    with Journal.open(env.db) as journal:
        fixture = h12.make_call(journal, "c-2", "observed")
    path = env.tmp / "source-2.json"
    path.write_text(json.dumps(fixture.source))
    return dataclasses.replace(env, call_id="c-2", source=path)


def _wait_for_upstream_exit(receipts: Receipts) -> None:
    for pid in receipts.started_pids():
        wait_for(lambda pid=pid: not pid_alive(pid))  # type: ignore[misc]


@pytest.mark.parametrize("via", ["run", "proxy"])
@pytest.mark.parametrize("point", sorted(POINTS))
def test_p5_39_kill_points_and_restart_classification(tmp_path: Path, point: str, via: str) -> None:
    fault, events, state, dispatched, allowed = POINTS[point]
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)

    crashed = cc.run_faulted(env, comp_id, [fault], "reply")

    assert crashed.returncode == -9, (crashed.returncode, crashed.stderr)
    _wait_for_upstream_exit(env.log)
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["dispatch_recorded"]) == (state, dispatched), point
    assert cc.event_types(env.db, comp_id) == events, point
    assert len(env.log.tool_calls()) in allowed, point
    assert_valid(env.db)  # H3 strict, straight after the kill

    receipts_before = len(env.log.tool_calls())
    if via == "run":
        other = _second_call(env)
        other_id = cc.plan_id(other)
        completed = cc.run(other, other_id, "reply")
        assert completed.returncode == 0, completed.stderr
        classified = "restart classification: 1 compensation(s)" in completed.stderr
        assert len(env.log.tool_calls()) == receipts_before + 1, "only the other plan's own call was sent"
    else:
        second = tmp_path / "receipts-restart"
        result = restart(env.db, second)
        classified = "1 compensation(s) set to COMPENSATION_IN_DOUBT" in result.stderr
        assert Receipts(second).tool_calls() == [], "a restarted proxy sends no compensating call"

    row = cc.comp_row(env.db, comp_id)
    if dispatched:
        assert classified, point
        assert (row["state"], row["resolved_at"], row["terminal_evidence"]) == ("COMPENSATION_IN_DOUBT", None, None)
        assert cc.event_types(env.db, comp_id) == [*events, RESTART]
    else:
        assert not classified  # an undispatched PLANNED row is left alone (P5-R12)
        assert (row["state"], row["dispatch_recorded"]) == ("COMPENSATION_PLANNED", 0)
        assert cc.event_types(env.db, comp_id) == events
    if via == "proxy":
        assert len(env.log.tool_calls()) == receipts_before, "restart classification sent nothing"
    assert_valid(env.db)


def test_p5_39_kp6_the_outcome_is_durable_when_the_process_dies_before_printing(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    fault = Fault(f"{STORE}record_compensation_outcome", "kill", "after")
    crashed = cc.run_faulted(env, comp_id, [fault], "reply")
    assert crashed.returncode == -9
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["terminal_evidence"]) == ("COMPENSATION_COMPLETE", "RESPONSE_CONFIRMED")
    assert cc.event_types(env.db, comp_id)[-1] == OUTCOME
    assert crashed.stdout == ""  # nothing was printed
    assert len(env.log.tool_calls()) == 1
    assert_valid(env.db)
    again = cc.run(env, comp_id, "reply")  # a finished compensation is not run again
    assert_one_line_error(again)
    assert len(env.log.tool_calls()) == 1


def test_p5_39_a_failed_forwarded_write_is_in_doubt_and_nothing_is_sent(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    fault = Fault(
        f"{STORE}record_compensation_forwarded", "raise", "before",
        params={"class": "sqlite3.OperationalError", "message": "disk I/O error", "sqlite_errorcode": 10},
    )  # fmt: skip
    completed = cc.run_faulted(env, comp_id, [fault], "reply")
    assert completed.returncode == 1, completed.stderr
    assert env.log.tool_calls() == []
    assert cc.comp_row(env.db, comp_id)["state"] == "COMPENSATION_IN_DOUBT"
    assert cc.event_types(env.db, comp_id) == [PLANNED_EVENT, INTENT, "COMPENSATION_TRANSPORT_LOST"]
    assert_valid(env.db)


def test_p5_39_a_failed_outcome_write_is_not_retried_and_leaves_the_row_in_doubt(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    fault = Fault(
        f"{STORE}record_compensation_outcome", "raise", "before",
        params={"class": "sqlite3.OperationalError", "message": "disk I/O error", "sqlite_errorcode": 10},
    )  # fmt: skip
    completed = cc.run_faulted(env, comp_id, [fault], "reply")
    assert completed.returncode == 1, completed.stderr
    assert len(env.log.tool_calls()) == 1
    assert cc.comp_row(env.db, comp_id)["state"] == "COMPENSATION_IN_DOUBT"
    assert OUTCOME not in cc.event_types(env.db, comp_id)
    assert_valid(env.db)


# --- P5-60 and P5-61 ----------------------------------------------------------------------------------------


def test_p5_60_a_superseded_call_resolution_ends_eligibility_but_not_the_plan(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, kind="applied")
    refused = cc.plan(env)  # an IN_DOUBT call whose result is supplied needs --attest-output
    assert_one_line_error(refused)
    comp_id = cc.plan(env, "--attest-output").stdout.split("compensation_id=")[1].split()[0]
    with Journal.open(env.db) as journal:
        journal.resolve_in_doubt(
            call_id=env.call_id, tx_id=env.tx_id, decision="CONFIRMED_NOT_APPLIED",
            evidence="EXTERNALLY_RECONCILED", note="later evidence", supersede=True,
        )  # fmt: skip
    before = cc.counts(env.db)
    assert_one_line_error(cc.run(env, comp_id, "reply", "--attest-output"))
    assert cc.counts(env.db) == before and not env.log.tool_calls()
    assert cc.comp_row(env.db, comp_id)["state"] == "COMPENSATION_PLANNED"  # the plan stays as history
    assert_valid(env.db)  # I17 judges eligibility at plan time only


def test_p5_61_a_proxy_start_reports_in_doubt_compensations_and_sends_nothing(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    with Journal.open(env.db) as journal:
        request = cc.rows(env.db, "SELECT payload_sha256 FROM compensation_events WHERE compensation_id = ?", comp_id)[
            0
        ][0]
        journal.record_compensation_intent(comp_id, request)  # dispatched, left by a dead run
        h12.make_call(journal, "c-fwd", "forwarded")  # a call to be classified as before
    result = restart(env.db, tmp_path / "receipts-proxy")
    lines = [x for x in result.stderr.splitlines() if "restart classification" in x]
    assert "rewind: restart classification: 1 row(s) set to IN_DOUBT" in lines
    assert "rewind: restart classification: 1 compensation(s) set to COMPENSATION_IN_DOUBT" in lines
    assert Receipts(tmp_path / "receipts-proxy").tool_calls() == []
    assert cc.comp_row(env.db, comp_id)["state"] == "COMPENSATION_IN_DOUBT"
    assert cc.event_types(env.db, comp_id)[-1] == RESTART
    assert_valid(env.db)


# --- P5-30: REWIND never compensates on its own -------------------------------------------------------------

AUTO_BLOCK: dict[str, Any] = {
    "tool": "cancel_order",
    "arguments": {"order_id": {"path": "$.input.sku"}, "reason": {"const": "operator compensation"}},
    "success_rule": {"==": [{"var": "output.isError"}, False]},
}


def _frame(request_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }


def test_p5_30_proxy_sessions_never_send_or_create_a_compensation(tmp_path: Path) -> None:
    db, contract, receipts = tmp_path / "journal.sqlite", tmp_path / "contract.yaml", tmp_path / "receipts"
    contract.write_text(h13.contract_text(AUTO_BLOCK))
    tools = {"REWIND_FAKE_EXTRA_TOOLS": "create_order,cancel_order"}
    sent = 0

    def forwarded() -> list[dict[str, Any]]:
        return Receipts(receipts).tool_calls()

    # Session 1: calls that succeed, and one the proxy rejects before the upstream (an invalid argument).
    proc = start_proxy(db, contract=contract, env_extra={"REWIND_FAKE_RECEIPTS": str(receipts), **tools})
    try:
        handshake(proc)
        for request_id in (11, 12):
            proc.send_json(_frame(request_id, "create_order", {"sku": "widget", "amount_minor": request_id}))
            assert "result" in proc.read_json(timeout=10)
            sent += 1
        proc.send_json(_frame(13, "create_order", {"sku": 1}))  # fails the contract's input schema
        assert "error" in proc.read_json(timeout=10)
        proc.close_stdin()
        assert proc.wait(timeout=10) == 0
    finally:
        proc.stop()
    # Session 2: killed right after FORWARDED is recorded, so the call ends IN_DOUBT after a restart.
    faulted = start_faulted_proxy(
        db, [mark_state_fault("FORWARDED")], receipts=receipts, contract=contract, extra_env=tools
    )
    try:
        handshake(faulted)
        faulted.send_json(_frame(21, "create_order", {"sku": "gadget", "amount_minor": 21}))
        sent += 1
        killed(faulted)
    finally:
        faulted.stop()
    restarted = restart(db, tmp_path / "receipts-restart")
    assert restarted.classified == 1
    # Session 3: the restart above is a proxy session too. No compensation row exists yet, nothing was compensated.
    assert cc.rows(db, "SELECT COUNT(*) FROM compensation_calls") == [(0,)]
    assert all(x["tool"] == "create_order" for x in forwarded()), "no compensating call was ever sent"
    assert len(forwarded()) <= sent
    assert Receipts(tmp_path / "receipts-restart").tool_calls() == []

    call_id, tx_id = cc.rows(
        db, "SELECT call_id, tx_id FROM tool_calls WHERE jsonrpc_id = ? AND state = 'RESPONSE_OBSERVED'", "11"
    )[0]
    source = tmp_path / "source.json"
    source.write_text(
        json.dumps(
            {
                "input": {"sku": "widget", "amount_minor": 11},
                "result": {"content": [{"type": "text", "text": "ok"}], "isError": False},
            }
        )
    )
    receipts_before = len(Receipts(receipts).lines())
    planned = run_cli(
        "compensation", "plan", call_id, "--db", db, "--tx", tx_id, "--contract", contract, "--source", source
    )
    assert planned.returncode == 0, planned.stderr
    comp_id = planned.stdout.split("compensation_id=")[1].split()[0]
    run_cli("compensation", "list", "--db", db)
    run_cli("report", "compensation", "--db", db)
    assert_one_line_error(
        run_cli("compensation", "resolve", comp_id, "--db", db, "--decision", "COMP_ACCEPTED_UNKNOWN", "--note", "n")
    )  # nothing is in doubt
    assert_one_line_error(
        run_cli("compensation", "supplement", comp_id, "--db", db, "--amount-minor", "1",
                "--evidence", "EXTERNALLY_RECONCILED", "--note", "n")
    )  # fmt: skip
    assert cc.rows(db, "SELECT COUNT(*) FROM compensation_calls") == [(1,)], "only the plan created a row"
    assert len(Receipts(receipts).lines()) == receipts_before, "none of these commands contacted the upstream"
    assert all(x["tool"] == "create_order" for x in forwarded())
    assert_valid(db)
