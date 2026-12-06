"""P4-20 to P4-28: every scenario family against the real proxy (real subprocesses, docs/PHASE_4_TEST_PLAN.md 5.3).

Each test runs a template through ``runner.run_instance`` (fault, restart, classification, optional resolution, second
restart, measures, verify last) and checks the expectation of docs/PHASE_4_SPEC.md section 6, written here from the
written guarantees (docs/durability.md), not copied from what the proxy printed. A mismatch is a finding: the
expectation is never edited to match.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchmarks.chaos import runner, schedule

CI_SEED = 4
INTENT, FWD, OBSERVED, CANCEL, RESTART, LOST = (
    "INTENT_RECORDED",
    "FORWARDED",
    "RESPONSE_OBSERVED",
    "CANCEL_REQUESTED",
    "RESTART_IN_DOUBT",
    "TRANSPORT_LOST",
)
COMPLETE = [INTENT, FWD, OBSERVED]


def run(tmp_path: Path, template: str, **override: Any) -> dict[str, Any]:
    (spec,) = [i for i in schedule.build_schedule(CI_SEED, template) if i["template"] == template]
    spec = {**spec, "params": {**spec["params"], **override}}
    return runner.run_instance(spec, seed=CI_SEED, root=tmp_path / "inst", timeout=90)


def clean(result: dict[str, Any]) -> dict[str, Any]:
    """The three counts are zero, verify is clean, the expectation matched, and the instance did not error."""

    assert result["status"] == "pass", (result["detail"], result["measures"])
    m = result["measures"]
    assert (m["false_certainty"], m["lost_intent"], m["duplicate_side_effects"]) == (0, 0, 0), m
    assert m["verify"] == "clean" and m["outcome_match"] is True
    assert result["steps"]["restart_classified"][1:] == [0] * (len(result["steps"]["restart_classified"]) - 1)
    return result


def states(result: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """State and fault-phase history per row. A seeded resolution only appends OPERATOR_RESOLVED events (below)."""

    for row in result["rows"]:
        tail = [e for e in row["events"] if e == "OPERATOR_RESOLVED"]
        assert row["events"][len(row["events"]) - len(tail) :] == tail, row  # resolutions come last
    return [(r["state"], [e for e in r["events"] if e != "OPERATOR_RESOLVED"]) for r in result["rows"]]


# (state left by the kill, events after restart, state after restart, upstream calls, classified, held)
CRASH_POINTS = {
    "CP1": (None, None, None, 0, 0, False),
    "CP2": (INTENT, [INTENT, RESTART], "IN_DOUBT", 0, 1, False),
    "CP3": (INTENT, [INTENT, RESTART], "IN_DOUBT", 1, 1, False),
    "CP4": (FWD, [INTENT, FWD, RESTART], "IN_DOUBT", 1, 1, True),
    "CP5": (FWD, [INTENT, FWD, RESTART], "IN_DOUBT", 1, 1, False),
    "CP6": (OBSERVED, COMPLETE, OBSERVED, 1, 0, False),
    "CP8": (CANCEL, [INTENT, FWD, CANCEL, RESTART], "IN_DOUBT", 1, 1, True),
}


@pytest.mark.parametrize("name", list(CRASH_POINTS))
@pytest.mark.parametrize("skip", [0, 1])
def test_p4_20_each_crash_point_at_the_first_and_a_later_call(name: str, skip: int, tmp_path: Path) -> None:
    if name == "CP8" and skip:
        pytest.skip("CP8 cancels one call: the call index is fixed at 0 by the template")
    _before, history, state, upstream_calls, classified, holds = CRASH_POINTS[name]
    result = clean(run(tmp_path, f"kill.{name}", skip=skip, restarts=1))
    prior_state = ("IN_DOUBT", [INTENT, FWD, RESTART]) if holds else (OBSERVED, COMPLETE)
    expected = [prior_state] * skip + ([] if history is None else [(state, history)])
    assert states(result) == expected, result["rows"]
    assert result["steps"]["restart_classified"][0] == classified + (skip if holds else 0)
    assert result["steps"]["upstream_calls_after_fault"] == skip + upstream_calls
    assert result["measures"]["in_doubt"] == sum(1 for s, _ in expected if s == "IN_DOUBT")
    assert result["steps"]["sessions"][0] == "killed"


@pytest.mark.parametrize("calls", [1, 3])
def test_p4_20_cp7_is_the_unfaulted_control(calls: int, tmp_path: Path) -> None:
    result = clean(run(tmp_path, "kill.CP7", calls=calls, restarts=1))
    assert states(result) == [(OBSERVED, COMPLETE)] * calls
    assert result["measures"]["in_doubt"] == 0 and result["steps"]["restart_classified"] == [0, 0]
    assert result["steps"]["sessions"] == ["ok"]


@pytest.mark.parametrize("point", [0, 4, 7])
def test_p4_21_kill_sql_at_three_statement_points(point: int, tmp_path: Path) -> None:
    contains, nth, when, row, calls = schedule.SQL_POINTS[point]
    result = clean(run(tmp_path, "kill.sql", point=point, contains=contains, nth=nth, when=when, restarts=1))
    assert len(result["rows"]) <= 1  # allowed: no row, or a row that ends IN_DOUBT
    assert all(r["state"] == "IN_DOUBT" for r in result["rows"])
    assert (len(result["rows"]) == 1) == (row is not None)
    assert result["steps"]["upstream_calls_after_fault"] == calls


def test_p4_22_upstream_exit_with_a_pending_call(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "exit.pending", restarts=1))
    assert states(result) == [("IN_DOUBT", [INTENT, FWD, LOST])]
    assert result["steps"]["upstream_calls_after_fault"] == 1
    assert result["steps"]["client_replies"] == ["error"]  # the client got an error, never a result


def test_p4_22_upstream_exit_after_initialize_leaves_no_call(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "exit.after-init", restarts=1))
    assert result["rows"] == [] and result["steps"]["upstream_calls_after_fault"] == 0


@pytest.mark.parametrize(
    "template",
    ["malformed.oversize", "malformed.garbage", "malformed.unknown-id", "malformed.duplicate", "malformed.bad-id-type"],
)
@pytest.mark.parametrize("at", [1, 2])
def test_p4_23_hostile_upstream_frames(template: str, at: int, tmp_path: Path) -> None:
    overrides: dict[str, Any] = {"restarts": 1}
    if template != "malformed.oversize":
        overrides["at"] = at
    elif at == 2:
        pytest.skip("malformed.oversize has a fixed shape (two calls, then the oversize frame)")
    result = clean(run(tmp_path, template, **overrides))
    rows = result["rows"]
    assert result["measures"]["in_doubt_expected"] is None  # an allowed set, not an exact count
    # Never a result without evidence: I12 and part (b) are zero by clean(). Only these states may remain.
    assert {r["state"] for r in rows} <= {OBSERVED, "IN_DOUBT"}
    if template == "malformed.duplicate":
        assert len(rows) == at and rows[-1]["state"] == OBSERVED and rows[-1]["events"] == COMPLETE
        assert result["steps"]["client_results_per_id"][-1] == 1  # the second response added no second result
    if template == "malformed.oversize":
        assert len(rows) == 2 and rows[1]["state"] == "IN_DOUBT" and result["steps"]["client_replies"][1] == "error"
    if template in {"malformed.garbage", "malformed.unknown-id", "malformed.bad-id-type"}:
        assert rows[-1]["state"] == "IN_DOUBT"  # the proxy treats the hostile frame as fatal; the call is unknown


def test_p4_24_a_held_response_that_is_released(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "slow.release", calls=2, restarts=1))
    assert states(result) == [(OBSERVED, COMPLETE)] * 2
    assert result["steps"]["held_events"] == [[INTENT, FWD]] * 2  # the held period added no row or event
    assert result["steps"]["upstream_calls_after_fault"] == 2 and result["measures"]["in_doubt"] == 0


def test_p4_24_client_eof_while_held_leaves_the_call_in_doubt_and_delivers_nothing(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "slow.eof", restarts=1))
    (row,) = result["rows"]
    assert row["state"] == "IN_DOUBT" and row["events"][:2] == [INTENT, FWD] and OBSERVED not in row["events"]
    assert result["steps"]["client_replies"][0] != "result"
    assert result["steps"]["upstream_calls_after_fault"] == 1


def test_p4_24_kill_while_held_is_the_cp4_outcome(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "slow.kill", restarts=1))
    assert states(result) == [("IN_DOUBT", [INTENT, FWD, RESTART])]
    assert result["steps"]["restart_classified"][0] == 1 and result["steps"]["sessions"][0] == "killed"


def test_p4_25_cancel_while_held_then_released(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "cancel.held", restarts=1))
    assert states(result) == [("IN_DOUBT", [INTENT, FWD, CANCEL, LOST])]
    assert result["steps"]["client_replies"] == ["EVIDENCE_NOT_RECORDED"]  # the result is withheld
    assert result["steps"]["in_doubt_cancel_requested"] == [True]


def test_p4_25_cancel_after_the_result_changes_nothing(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "cancel.late", restarts=1))
    assert states(result) == [(OBSERVED, COMPLETE)] and result["measures"]["in_doubt"] == 0


def test_p4_25_cancel_of_an_unknown_id_writes_nothing_and_later_calls_are_normal(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "cancel.unknown", restarts=1))
    assert states(result) == [(OBSERVED, COMPLETE)] and result["measures"]["in_doubt"] == 0


def test_p4_25_cancel_then_kill_is_the_cp8_outcome(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "cancel.kill", restarts=1))
    assert states(result) == [("IN_DOUBT", [INTENT, FWD, CANCEL, RESTART])]
    assert result["steps"]["restart_classified"][0] == 1


@pytest.mark.parametrize("template", list(schedule.IO_ERRORS))
@pytest.mark.parametrize(("point", "skip"), [("forward", 0), ("observed", 1)])
def test_p4_26_injected_sqlite_errors_at_two_points(template: str, point: str, skip: int, tmp_path: Path) -> None:
    result = clean(run(tmp_path, template, point=point, skip=skip, restarts=1))
    rows = result["rows"]
    assert len(rows) == skip + 1 and [r["state"] for r in rows[:skip]] == [OBSERVED] * skip
    assert rows[-1]["state"] == "IN_DOUBT"  # never a result without evidence; no re-send (receipts <= intents)
    assert result["steps"]["client_replies"][-1] in {"error", "EVIDENCE_NOT_RECORDED"}


def test_p4_26_an_error_before_the_intent_leaves_no_row(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "io.full", point="intent", skip=0, restarts=1))
    assert result["rows"] == [] and result["steps"]["upstream_calls_after_fault"] == 0


@pytest.mark.parametrize("source", schedule.RESTART_SOURCES)
def test_p4_27_restart_is_idempotent_for_every_family(source: str, tmp_path: Path) -> None:
    sub = {**schedule.TEMPLATES[source].params(__import__("random").Random(1)), "restarts": 2}
    result = clean(run(tmp_path, "restart.idempotent", source=source, source_params=sub, restarts=2))
    classified = result["steps"]["restart_classified"]
    assert len(classified) == 3 and classified[1:] == [0, 0]
    assert result["measures"]["duplicate_side_effects"] == 0


def test_p4_28_mixed_origins_are_resolved_without_leaving_in_doubt(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "resolve.mixed", restarts=1))
    assert [r["state"] for r in result["rows"]] == ["IN_DOUBT"] * 5  # CP2, CP3, CP4, CP5 and TRANSPORT_LOST
    assert result["measures"]["in_doubt"] == 5 and result["measures"]["in_doubt_expected"] == 5
    resolved = result["steps"]["resolutions"]
    assert resolved and result["steps"]["reconciliation"]["resolved"] == len(resolved)
    assert result["steps"]["reconciliation"]["in_doubt_total"] == 5
    assert all(r["events"][-1] == "OPERATOR_RESOLVED" for r in result["rows"] if r["events"].count("OPERATOR_RESOLVED"))
    assert result["steps"]["restart_classified"][0] == 0


def test_p4_28_resolution_decisions_are_inputs_never_a_claim(tmp_path: Path) -> None:
    plan = [{"select": True, "steps": [["ACCEPTED_UNKNOWN", None]]}] * 4
    result = clean(run(tmp_path, "resolve.mixed", plan=plan, restarts=1))
    assert result["steps"]["reconciliation"]["resolved_by_decision"]["ACCEPTED_UNKNOWN"] == 4
    assert result["measures"]["in_doubt"] == 5  # a resolution never moves a call out of IN_DOUBT


def test_p4_28_control_run_has_no_in_doubt(tmp_path: Path) -> None:
    result = clean(run(tmp_path, "control.clean", calls=3, restarts=1))
    assert states(result) == [(OBSERVED, COMPLETE)] * 3
    assert result["measures"]["in_doubt"] == 0 and result["steps"]["upstream_calls_after_fault"] == 3
