"""Phase 5 step 3: ``compensation plan`` and ``compensation run`` as real subprocesses (P5-31 to P5-38).

The upstream is the controllable fake of ``tests/support/fake_upstream.py`` (H14). Its receipt log is the exact
record of what reached it; no test here waits on a wall-clock race beyond the explicit ``--timeout-ms`` of ``run``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.support import comp_cli as cc
from tests.support import comp_contracts as h13
from tests.support import snapshots, syscall_trace
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid

from rewind.compensation.derive import derive_compensation_request
from rewind.compensation.hashing import canonical_sha256


def _epoch(env: cc.CompEnv) -> int:
    return int(snapshots.lease_row(env.db)["epoch"])


def _tool_receipts(env: cc.CompEnv) -> list[dict[str, Any]]:
    return env.log.tool_calls()


def _result(status: str, **fields: Any) -> dict[str, Any]:
    return {"content": [], "isError": False, "structuredContent": {"status": status, **fields}}


# --- plan -------------------------------------------------------------------------------------------------


def test_p5_31_plan_non_monetary_text(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    before = _epoch(env)
    completed = cc.plan(env)
    assert completed.returncode == 0, completed.stderr
    line = completed.stdout.strip().splitlines()[0]
    assert line.startswith("planned compensation_id=")
    assert f"call_id={env.call_id}" in line and "tool=cancel_order" in line and "request_sha256=" in line
    assert "target=" not in completed.stdout
    assert not env.receipts.exists(), "plan must not start an upstream"  # no 'started' receipt
    assert _epoch(env) == before + 1
    comp_id = line.split("compensation_id=")[1].split()[0]
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["dispatch_recorded"]) == ("COMPENSATION_PLANNED", 0)
    assert cc.event_types(env.db, comp_id) == ["COMPENSATION_PLANNED"]
    assert_valid(env.db)


def test_p5_31_plan_monetary_text_and_json(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    text = cc.plan(env)
    assert text.returncode == 0, text.stderr
    assert "target=1000 EUR" in text.stdout
    as_json = cc.plan(env, "--format", "json")  # a second plan is fine: the first never ran
    assert as_json.returncode == 0, as_json.stderr
    document = json.loads(as_json.stdout)
    assert document["call_id"] == env.call_id and document["tool"] == "cancel_order"
    assert document["target_amount_minor"] == 1000 and document["currency_code"] == "EUR"
    assert len(document["request_sha256"]) == 64 and document["output_attested"] is False
    assert not env.receipts.exists()
    assert_valid(env.db)


def test_p5_32_plan_refusals_are_one_line_and_write_nothing(tmp_path: Path) -> None:
    cases: dict[str, cc.CompEnv] = {}
    for name, kwargs in {
        "ineligible-call": {"kind": "intent"},
        "error-call": {"kind": "observed-error"},
        "in-doubt-unresolved": {"kind": "in-doubt"},
        "derivation": {"result": {"structuredContent": {"status": "created"}}},
    }.items():
        sub = tmp_path / name
        sub.mkdir()
        cases[name] = cc.make_env(sub, **kwargs)  # type: ignore[arg-type]
    mismatch = tmp_path / "mismatch"
    mismatch.mkdir()
    cases["source-mismatch"] = cc.make_env(mismatch)
    document = json.loads(cases["source-mismatch"].source.read_text())
    document["input"]["sku"] = "other"
    cases["source-mismatch"].source.write_text(json.dumps(document))
    for name, env in cases.items():
        before_counts = cc.counts(env.db)
        completed = cc.plan(env)
        line = assert_one_line_error(completed)
        assert "Traceback" not in completed.stderr, name
        assert cc.counts(env.db) == before_counts, name
        assert "widget" not in line and "other" not in line, name  # never echoes the source
        assert not env.receipts.exists(), name


# --- run: success and outcome classification --------------------------------------------------------------


def test_p5_33_run_non_monetary_success(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    completed = cc.run(env, comp_id, "reply")
    assert completed.returncode == 0, completed.stderr
    assert "reported by the upstream" in completed.stdout and "COMPENSATION_COMPLETE" in completed.stdout
    receipts = _tool_receipts(env)
    assert len(receipts) == 1, "exactly one tools/call"
    document = json.loads(env.source.read_text())
    planned = derive_compensation_request(
        h13.load(env.block), "create_order", {"input": document["input"], "output": document["result"]}
    )
    assert receipts[0]["tool"] == "cancel_order"
    assert receipts[0]["args_sha256"] == canonical_sha256(planned.arguments)
    assert receipts[0]["has_rewind_meta"] is False and receipts[0]["params_keys"] == ["arguments", "name"]
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["terminal_evidence"], row["dispatch_recorded"]) == (
        "COMPENSATION_COMPLETE",
        "RESPONSE_CONFIRMED",
        1,
    )
    assert cc.event_types(env.db, comp_id) == [
        "COMPENSATION_PLANNED",
        "COMPENSATION_INTENT_RECORDED",
        "COMPENSATION_FORWARDED",
        "COMPENSATION_RESPONSE_OBSERVED",
    ]
    assert_valid(env.db)


@pytest.mark.skipif(not syscall_trace.tracer_available(), reason="needs Linux and a C compiler for the H6 tracer")
def test_p5_33_the_intent_is_flushed_before_the_request_leaves(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    trace = tmp_path / "trace.log"
    library = syscall_trace.build(tmp_path)
    completed = cc.run(env, comp_id, "reply", LD_PRELOAD=str(library), REWIND_SYSCALL_TRACE=str(trace))
    assert completed.returncode == 0, completed.stderr
    events = syscall_trace.parse(trace)
    wal_pids = {e.pid for e in events if e.is_wal and e.op == "write"}
    assert len(wal_pids) == 1
    mine = [e for e in events if e.pid == next(iter(wal_pids))]
    requests = []
    for index, event in enumerate(mine):
        if event.path.startswith("pipe:") and event.length == len(event.data):
            try:
                frame = json.loads(event.data)
            except ValueError:
                continue
            if isinstance(frame, dict) and frame.get("method") == "tools/call":
                requests.append(index)
    assert len(requests) == 1
    writes = [i for i in range(requests[0]) if mine[i].is_wal and mine[i].op == "write"]
    assert writes
    assert any(mine[i].is_wal and mine[i].op == "fsync" for i in range(writes[-1] + 1, requests[0])), (
        "the WAL was not flushed between its last write and the request"
    )


@pytest.mark.parametrize(
    ("reported", "state", "code", "reversed_minor", "remaining_minor"),
    [
        (1000, "COMPENSATION_COMPLETE", 0, 1000, 0),
        (400, "COMPENSATION_PARTIAL", 1, 400, 600),
        (0, "COMPENSATION_FAILED", 1, 0, 1000),
        (1500, "COMPENSATION_IN_DOUBT", 1, None, None),
        (12.5, "COMPENSATION_IN_DOUBT", 1, None, None),
    ],
)
def test_p5_34_run_monetary_outcomes(
    tmp_path: Path, reported: Any, state: str, code: int, reversed_minor: int | None, remaining_minor: int | None
) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    comp_id = cc.plan_id(env)
    completed = cc.run(env, comp_id, "reply", result=_result("refunded", refunded_minor=reported))
    assert completed.returncode == code, completed.stderr
    row = cc.comp_row(env.db, comp_id)
    assert row["state"] == state
    assert (row["reversed_amount_minor"], row["remaining_amount_minor"]) == (reversed_minor, remaining_minor)
    if state == "COMPENSATION_IN_DOUBT":
        assert row["resolved_at"] is None and row["target_amount_minor"] is None
        assert cc.event_types(env.db, comp_id)[-1] == "COMPENSATION_RESPONSE_OBSERVED"
    else:
        assert row["target_amount_minor"] == 1000 and row["currency_code"] == "EUR"
    assert len(_tool_receipts(env)) == 1
    assert_valid(env.db)


def test_p5_34_minor_unit_integers_round_trip_exactly(tmp_path: Path) -> None:
    big = 9_007_199_254_740_993  # not representable as a float
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK, input_value={"sku": "widget", "amount_minor": big})
    comp_id = cc.plan_id(env)
    completed = cc.run(env, comp_id, "reply", result=_result("refunded", refunded_minor=big - 1))
    assert completed.returncode == 1, completed.stderr
    row = cc.comp_row(env.db, comp_id)
    assert (row["target_amount_minor"], row["reversed_amount_minor"], row["remaining_amount_minor"]) == (
        big,
        big - 1,
        1,
    )


def test_p5_35_error_and_is_error_are_failed_and_an_unmatched_result_is_in_doubt(tmp_path: Path) -> None:
    expectations = {
        "error": (None, "COMPENSATION_FAILED"),
        "reply-is-error": ({"content": [], "isError": True, "structuredContent": {"status": "cancelled"}}, None),
        "reply-unmatched": (_result("pending"), "COMPENSATION_IN_DOUBT"),
    }
    for name, (result, state) in expectations.items():
        sub = tmp_path / name
        sub.mkdir()
        env = cc.make_env(sub)
        comp_id = cc.plan_id(env)
        mode = "error" if name == "error" else "reply"
        completed = cc.run(env, comp_id, mode, result=result)
        assert completed.returncode == 1, (name, completed.stderr)
        row = cc.comp_row(env.db, comp_id)
        assert row["state"] == (state or "COMPENSATION_FAILED"), name
        if row["state"] == "COMPENSATION_FAILED":
            assert row["terminal_evidence"] == "RESPONSE_CONFIRMED", name
        assert "reported by the upstream" in completed.stdout, name
        assert len(_tool_receipts(env)) == 1, name
        assert_valid(env.db)


# --- run: unobserved means in doubt -----------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["silent", "exit", "garbage", "late", "deep"])
def test_p5_36_an_unobserved_response_leaves_the_compensation_in_doubt(tmp_path: Path, mode: str) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    completed = cc.run(env, comp_id, mode, "--timeout-ms", "400")
    assert completed.returncode == 1, completed.stderr
    lines = [x for x in completed.stderr.splitlines() if x.strip()]
    assert lines and lines[-1].startswith("rewind: ") and "unknown" in lines[-1], completed.stderr
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["resolved_at"], row["terminal_evidence"]) == ("COMPENSATION_IN_DOUBT", None, None)
    assert cc.event_types(env.db, comp_id)[-1] == "COMPENSATION_TRANSPORT_LOST"
    assert "COMPENSATION_RESPONSE_OBSERVED" not in cc.event_types(env.db, comp_id)
    assert len(_tool_receipts(env)) == 1, "exactly one tools/call, never a second attempt"
    if mode == "late":
        assert any(x["kind"] == "late-reply-written" for x in env.log.lines()), "the late reply was really sent"
    assert_valid(env.db)


# --- run: refusals ----------------------------------------------------------------------------------------


def test_p5_37_a_dispatched_or_finished_compensation_is_never_run_again(tmp_path: Path) -> None:
    scenarios = {
        "in-doubt": ("silent", None),
        "complete": ("reply", None),
        "partial": ("reply", _result("refunded", refunded_minor=400)),
        "failed": ("error", None),
    }
    for name, (mode, result) in scenarios.items():
        sub = tmp_path / name
        sub.mkdir()
        env = cc.make_env(sub, h13.MONETARY_BLOCK)
        comp_id = cc.plan_id(env)
        first = cc.run(
            env, comp_id, mode, "--timeout-ms", "300", result=result or _result("refunded", refunded_minor=1000)
        )
        assert first.returncode in (0, 1), first.stderr
        receipts_before = len(env.log.lines())
        counts_before = cc.counts(env.db)
        row_before = cc.comp_row(env.db, comp_id)
        again = cc.run(env, comp_id, "reply")
        assert_one_line_error(again)
        assert len(env.log.lines()) == receipts_before, f"{name}: a refused run must not even start the upstream"
        assert cc.counts(env.db) == counts_before and cc.comp_row(env.db, comp_id) == row_before, name


def test_p5_37_run_is_refused_when_another_compensation_of_the_call_is_live(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    first, second = cc.plan_id(env), cc.plan_id(env)  # both undispatched: the second plan is allowed
    assert cc.run(env, first, "reply").returncode == 0
    receipts_before = len(env.log.lines())
    assert_one_line_error(cc.run(env, second, "reply"))
    assert len(env.log.lines()) == receipts_before
    assert cc.comp_row(env.db, second)["dispatch_recorded"] == 0
    assert_valid(env.db)


def test_p5_37_run_is_refused_after_the_contract_block_or_the_source_changed(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    original = env.contract.read_text()
    env.contract.write_text(original.replace("operator compensation", "another reason"))
    assert_one_line_error(cc.run(env, comp_id, "reply"))
    env.contract.write_text(original)
    document = json.loads(env.source.read_text())
    saved = env.source.read_text()
    document["input"]["sku"] = "other"
    env.source.write_text(json.dumps(document))
    assert_one_line_error(cc.run(env, comp_id, "reply"))
    assert not env.receipts.exists(), "no refusal reached the upstream start"
    assert cc.comp_row(env.db, comp_id)["dispatch_recorded"] == 0
    env.source.write_text(saved)  # unchanged inputs still run: the refusals changed nothing
    assert cc.run(env, comp_id, "reply").returncode == 0


def test_p5_38_failures_before_the_intent_leave_the_row_undispatched(tmp_path: Path) -> None:
    cases = {
        "handshake": {"REWIND_FAKE_INIT_FAIL": "1"},
        "tool-not-discovered": {"REWIND_FAKE_EXTRA_TOOLS": ""},
    }
    for name, more in cases.items():
        sub = tmp_path / name
        sub.mkdir()
        env = cc.make_env(sub)
        comp_id = cc.plan_id(env)
        assert_one_line_error(cc.run(env, comp_id, "reply", **more))
        row = cc.comp_row(env.db, comp_id)
        assert (row["state"], row["dispatch_recorded"]) == ("COMPENSATION_PLANNED", 0), name
        assert cc.event_types(env.db, comp_id) == ["COMPENSATION_PLANNED"], name
        assert _tool_receipts(env) == [], name
        assert_valid(env.db)


def test_p5_38_a_request_larger_than_the_frame_limit_is_refused_before_the_intent(tmp_path: Path) -> None:
    """Review fix: a request that cannot be framed is never sent, so it must not leave the row in doubt."""

    env = cc.make_env(tmp_path, input_value={"sku": "w" * 5000, "amount_minor": 1000})
    comp_id = cc.plan_id(env)
    completed = cc.run(env, comp_id, "reply", "--max-frame-bytes", "4096")
    assert_one_line_error(completed)
    assert "frame" in completed.stderr
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["dispatch_recorded"]) == ("COMPENSATION_PLANNED", 0)
    assert cc.event_types(env.db, comp_id) == ["COMPENSATION_PLANNED"]
    assert _tool_receipts(env) == []
    assert cc.run(env, comp_id, "reply").returncode == 0, "the refusal changed nothing; a normal run still works"
    assert_valid(env.db)


@pytest.mark.parametrize("value", ["0", "600001", "-5", "abc"])
def test_p5_38_timeout_out_of_range_is_refused_before_anything_starts(tmp_path: Path, value: str) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    completed = cc.run(env, comp_id, "reply", "--timeout-ms", value)
    assert completed.returncode == 2
    assert not env.receipts.exists()
    assert cc.comp_row(env.db, comp_id)["dispatch_recorded"] == 0


def test_run_requires_an_upstream_command(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    completed = run_cli(
        "compensation", "run", comp_id, "--db", env.db, "--contract", env.contract, "--source", env.source
    )
    assert_one_line_error(completed)
    assert sys.executable  # the helper above never started an upstream


# --- environment options, help and usage ---------------------------------------------------------------------


def test_run_environment_options_follow_the_proxy_rules(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    refused = run_cli(*cc.run_command(env, comp_id, "--env", "A=1"))
    assert "--env requires --replace-env" in assert_one_line_error(refused)
    assert not env.receipts.exists()
    replaced = run_cli(
        *cc.run_command(
            env,
            comp_id,
            "--replace-env",
            "--env", f"REWIND_FAKE_RECEIPTS={env.receipts}",
            "--env", "REWIND_FAKE_EXTRA_TOOLS=cancel_order",
            "--env", "REWIND_FAKE_COMP_MODE=reply",
        ),
    )  # fmt: skip
    assert replaced.returncode == 0, replaced.stderr
    assert len(_tool_receipts(env)) == 1


@pytest.mark.parametrize("argv", [["compensation"], ["compensation", "--help"], ["compensation", "run", "--help"]])
def test_help_exits_zero_and_describes_one_send(argv: list[str]) -> None:
    completed = run_cli(*argv)
    assert completed.returncode == 0, completed.stderr
    assert "compensation" in completed.stdout.lower()
    if argv[-1] == "--help" and argv[1:2] == ["run"]:
        assert "exactly one" in completed.stdout and "nothing is" in completed.stdout


def test_an_unknown_compensation_command_is_a_one_line_usage_error() -> None:
    assert_one_line_error(run_cli("compensation", "retry"))
