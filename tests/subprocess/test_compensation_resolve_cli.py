"""``compensation resolve`` and ``compensation supplement`` as real subprocesses (P5-40 to P5-43)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from tests.support import comp_cli as cc
from tests.support import comp_contracts as h13
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched

NOTE = "checked the ledger with the supplier"


def _resolve(
    env: cc.CompEnv, comp_id: str, decision: str, *extra: str, evidence: str | None = "EXTERNALLY_RECONCILED"
) -> subprocess.CompletedProcess[str]:
    args = ["compensation", "resolve", comp_id, "--db", env.db, "--decision", decision, "--note", NOTE]
    if evidence is not None:
        args += ["--evidence", evidence]
    return run_cli(*args, *extra)


@pytest.mark.parametrize("evidence", ["EXTERNALLY_RECONCILED", "RESPONSE_CONFIRMED"])
@pytest.mark.parametrize(
    ("decision", "state"),
    [("COMP_CONFIRMED_COMPLETE", "COMPENSATION_COMPLETE"), ("COMP_CONFIRMED_FAILED", "COMPENSATION_FAILED")],
)
def test_p5_40_resolve_confirmed_decisions(tmp_path: Path, decision: str, state: str, evidence: str) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.make_in_doubt(env)
    before = snapshots.lease_row(env.db)["epoch"]
    completed = _resolve(env, comp_id, decision, evidence=evidence)
    assert completed.returncode == 0, completed.stderr
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["terminal_evidence"], row["resolution_recorded"]) == (state, evidence, 1)
    assert row["resolved_at"] is not None
    resolutions = cc.rows(
        env.db, "SELECT decision, evidence FROM operator_resolutions WHERE compensation_id = ?", comp_id
    )
    assert resolutions == [(decision, evidence)]
    events = cc.rows(
        env.db,
        "SELECT event_type, evidence_kind FROM compensation_events WHERE compensation_id = ? ORDER BY seq DESC LIMIT 1",
        comp_id,
    )
    assert events == [("COMPENSATION_RESOLVED", evidence)]
    assert snapshots.lease_row(env.db)["epoch"] == before + 1
    assert_valid(env.db)


def test_p5_40_resolve_partial_monetary_and_accepted_unknown(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    comp_id = cc.make_in_doubt(env)
    completed = _resolve(env, comp_id, "COMP_CONFIRMED_PARTIAL", "--reversed-minor", "300")
    assert completed.returncode == 0, completed.stderr
    row = cc.comp_row(env.db, comp_id)
    assert row["state"] == "COMPENSATION_PARTIAL"
    assert (row["target_amount_minor"], row["reversed_amount_minor"], row["remaining_amount_minor"]) == (1000, 300, 700)
    assert (row["currency_code"], row["minor_unit_exponent"]) == ("EUR", 2)
    assert_valid(env.db)

    other = tmp_path / "unknown"
    other.mkdir()
    env2 = cc.make_env(other)
    comp2 = cc.make_in_doubt(env2)
    completed = _resolve(env2, comp2, "COMP_ACCEPTED_UNKNOWN", evidence=None)
    assert completed.returncode == 0, completed.stderr
    assert "remains COMPENSATION_IN_DOUBT" in completed.stdout
    row = cc.comp_row(env2.db, comp2)
    assert (row["state"], row["terminal_evidence"], row["resolved_at"]) == ("COMPENSATION_IN_DOUBT", None, None)
    assert cc.rows(env2.db, "SELECT evidence FROM operator_resolutions WHERE compensation_id = ?", comp2) == [(None,)]
    assert_valid(env2.db)


def test_p5_41_resolve_refusals_are_one_line_and_write_nothing(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    planned = cc.plan_id(env)  # PLANNED, not in doubt
    doubtful = cc.make_in_doubt(env)  # a second compensation of the same call: only one may be live, see below
    refusals: list[tuple[str, list[str]]] = [
        (planned, ["--decision", "COMP_CONFIRMED_COMPLETE", "--evidence", "EXTERNALLY_RECONCILED"]),
        (doubtful, ["--decision", "COMP_CONFIRMED_COMPLETE"]),  # evidence missing
        (doubtful, ["--decision", "COMP_ACCEPTED_UNKNOWN", "--evidence", "EXTERNALLY_RECONCILED"]),  # against the rule
        (doubtful, ["--decision", "COMP_CONFIRMED_PARTIAL", "--evidence", "EXTERNALLY_RECONCILED"]),  # no amount
        *(
            (
                doubtful,
                ["--decision", "COMP_CONFIRMED_PARTIAL", "--evidence", "EXTERNALLY_RECONCILED", "--reversed-minor", n],
            )
            for n in ("0", "1000", "1001", "abc", "1.5", "-3")
        ),
        (
            doubtful,
            ["--decision", "COMP_CONFIRMED_COMPLETE", "--evidence", "EXTERNALLY_RECONCILED", "--reversed-minor", "5"],
        ),
        ("no-such-compensation", ["--decision", "COMP_CONFIRMED_FAILED", "--evidence", "EXTERNALLY_RECONCILED"]),
    ]
    for comp_id, args in refusals:
        before = cc.counts(env.db)
        completed = run_cli("compensation", "resolve", comp_id, "--db", env.db, "--note", NOTE, *args)
        assert_one_line_error(completed)
        assert cc.counts(env.db) == before, args
    for note in ("", "   ", "bad\x07note", "x" * 2001):
        before = cc.counts(env.db)
        completed = run_cli(
            "compensation", "resolve", doubtful, "--db", env.db, "--decision", "COMP_CONFIRMED_COMPLETE",
            "--evidence", "EXTERNALLY_RECONCILED", "--note", note,
        )  # fmt: skip
        assert_one_line_error(completed)
        assert cc.counts(env.db) == before
    assert_valid(env.db)


def test_p5_41_a_terminal_row_is_never_edited(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.make_in_doubt(env)
    assert _resolve(env, comp_id, "COMP_CONFIRMED_COMPLETE").returncode == 0
    before, row = cc.counts(env.db), cc.comp_row(env.db, comp_id)
    again = _resolve(env, comp_id, "COMP_CONFIRMED_FAILED", "--supersede")
    assert_one_line_error(again)
    assert cc.counts(env.db) == before and cc.comp_row(env.db, comp_id) == row


def test_p5_41_partial_non_monetary_needs_the_contracts_partial_rule(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.PARTIAL_BLOCK)
    comp_id = cc.make_in_doubt(env)
    args = ("COMP_CONFIRMED_PARTIAL",)
    assert_one_line_error(_resolve(env, comp_id, *args))  # no --contract: not declared
    assert_one_line_error(_resolve(env, comp_id, *args, "--reversed-minor", "5", "--contract", env.contract))
    done = _resolve(env, comp_id, *args, "--contract", env.contract)
    assert done.returncode == 0, done.stderr
    row = cc.comp_row(env.db, comp_id)
    assert (row["state"], row["terminal_evidence"]) == ("COMPENSATION_FAILED", "EXTERNALLY_RECONCILED")
    outcomes = cc.rows(
        env.db, "SELECT outcome FROM compensation_events WHERE compensation_id = ? ORDER BY seq DESC LIMIT 1", comp_id
    )
    assert outcomes == [("PARTIAL_NON_MONETARY",)]
    report = json.loads(run_cli("report", "compensation", "--db", env.db, "--format", "json").stdout)
    assert [c["effective_status"] for c in report["compensations"]] == ["PARTIAL_NON_MONETARY"]
    assert_valid(env.db)


def test_p5_41_partial_rule_comes_only_from_the_block_recorded_at_plan_time(tmp_path: Path) -> None:
    """Review fix: an edited contract that adds partial_rule after the plan cannot unlock a partial decision."""

    env = cc.make_env(tmp_path)  # planned with the non-monetary block, which declares no partial_rule
    comp_id = cc.make_in_doubt(env)
    edited = tmp_path / "edited.yaml"
    edited.write_text(h13.contract_text(h13.PARTIAL_BLOCK))
    before, row = cc.counts(env.db), cc.comp_row(env.db, comp_id)
    refused = _resolve(env, comp_id, "COMP_CONFIRMED_PARTIAL", "--contract", edited)
    assert_one_line_error(refused)
    assert "changed since the plan" in refused.stderr
    assert cc.counts(env.db) == before and cc.comp_row(env.db, comp_id) == row
    assert _resolve(env, comp_id, "COMP_CONFIRMED_FAILED", "--contract", env.contract).returncode == 0
    assert_valid(env.db)


def test_p5_42_supplement_to_a_complete_total(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    comp_id = cc.make_outcome(env, 400, "COMPENSATION_PARTIAL")  # target 1000, reversed 400
    snapshot_before = cc.comp_row(env.db, comp_id)
    cumulative = 400
    for step, amount in enumerate((200, 300, 100), start=1):
        completed = run_cli(
            "compensation", "supplement", comp_id, "--db", env.db, "--amount-minor", str(amount),
            "--evidence", "EXTERNALLY_RECONCILED", "--note", NOTE,
        )  # fmt: skip
        assert completed.returncode == 0, completed.stderr
        cumulative += amount
        adjustments = cc.rows(
            env.db,
            "SELECT adjustment_amount_minor, cumulative_reversed_minor, remaining_after_minor "
            "FROM compensation_adjustments WHERE compensation_id = ? ORDER BY adjustment_id",
            comp_id,
        )
        assert len(adjustments) == step and adjustments[-1] == (amount, cumulative, 1000 - cumulative)
        assert cc.event_types(env.db, comp_id).count("COMPENSATION_ADJUSTED") == step
        assert cc.comp_row(env.db, comp_id) == snapshot_before  # parent row and snapshot never rewritten
    report = json.loads(run_cli("compensation", "list", "--db", env.db, "--format", "json").stdout)
    entry = report["compensations"][0]
    assert (entry["effective_status"], entry["stored_state"]) == ("EFFECTIVELY_COMPLETE", "COMPENSATION_PARTIAL")
    assert (entry["reversed_minor"], entry["remaining_minor"], entry["adjustments"]) == (1000, 0, 3)
    assert_valid(env.db)


def test_p5_43_supplement_refusals(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    partial = cc.make_outcome(env, 400, "COMPENSATION_PARTIAL")
    sub = tmp_path / "plain"
    sub.mkdir()
    env2 = cc.make_env(sub)
    non_monetary = cc.make_in_doubt(env2)
    base = ["--evidence", "EXTERNALLY_RECONCILED", "--note", NOTE]
    cases: list[tuple[cc.CompEnv, str, list[str]]] = [
        (env2, non_monetary, ["--amount-minor", "10", *base]),  # not PARTIAL, non-monetary
        *((env, partial, ["--amount-minor", a, *base]) for a in ("0", "-5", "1.5", "abc", "601")),
        (env, partial, ["--amount-minor", "10", "--evidence", "EXTERNALLY_RECONCILED", "--note", ""]),
        (env, "missing", ["--amount-minor", "10", *base]),
    ]
    for target_env, comp_id, args in cases:
        before = cc.counts(target_env.db)
        assert_one_line_error(run_cli("compensation", "supplement", comp_id, "--db", target_env.db, *args))
        assert cc.counts(target_env.db) == before, args
    wrong = run_cli("compensation", "supplement", partial, "--db", env.db, "--amount-minor", "10",
                    "--evidence", "TRANSPORT_LOST", "--note", NOTE)  # fmt: skip
    assert wrong.returncode == 2  # evidence outside the operator vocabulary: a usage error
    assert_valid(env.db)
    assert_valid(env2.db)


@pytest.mark.parametrize("how", ["kill", "raise"])
@pytest.mark.parametrize("command", ["resolve", "supplement"])
def test_p5_43_kp7_a_fault_inside_the_transaction_changes_nothing(tmp_path: Path, command: str, how: str) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    if command == "resolve":
        comp_id = cc.make_in_doubt(env)
        args = ["compensation", "resolve", comp_id, "--db", env.db, "--decision", "COMP_CONFIRMED_COMPLETE",
                "--evidence", "EXTERNALLY_RECONCILED", "--note", NOTE]  # fmt: skip
        statement = "INSERT INTO operator_resolutions"
    else:
        comp_id = cc.make_outcome(env, 400, "COMPENSATION_PARTIAL")
        args = ["compensation", "supplement", comp_id, "--db", env.db, "--amount-minor", "100",
                "--evidence", "EXTERNALLY_RECONCILED", "--note", NOTE]  # fmt: skip
        statement = "INSERT INTO compensation_adjustments"
    before_counts, before_row = cc.counts(env.db), cc.comp_row(env.db, comp_id)
    if how == "kill":
        faults = [Fault("sqlite3:connect", "kill_sql", "after", params={"contains": statement})]
    else:
        faults = [
            Fault(
                "rewind.journal.compensations:append_event", "raise", "before",
                params={"class": "sqlite3.OperationalError", "message": "disk I/O error", "sqlite_errorcode": 10},
            )
        ]  # fmt: skip
    completed = run_launched(args, faults)
    assert completed.returncode == (-9 if how == "kill" else 2), (completed.returncode, completed.stderr)
    assert cc.counts(env.db) == before_counts and cc.comp_row(env.db, comp_id) == before_row
    assert_valid(env.db)
    retried = run_cli(*args)  # the journal is still usable and the operation still possible
    assert retried.returncode == 0, retried.stderr
