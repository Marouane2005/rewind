"""P4-30 to P4-35 and P4-06: the benchmark's detectors can fail, and its digests ignore only volatile fields.

In-process, on hand-built evidence (H13). A detector that was never shown to report a violation is not evidence (C15).
"""

from __future__ import annotations

import copy
import inspect
from pathlib import Path

import pytest
from benchmarks.chaos import metrics

from tests.benchmarks import evidence as ev
from tests.support.cli import run_cli


@pytest.fixture
def clean(tmp_path: Path) -> Path:
    db = tmp_path / "j.sqlite"
    ev.build_journal(db, [(7, "a", "RESPONSE_OBSERVED"), (8, "b", "RESPONSE_OBSERVED")])
    return db


CLEAN_RECEIPTS = [ev.call_receipt(7, "a"), ev.responded(7), ev.call_receipt(8, "b"), ev.responded(8)]
CLEAN_FRAMES = [ev.result_frame(7), ev.result_frame(8)]


def test_p4_30_false_certainty_is_zero_on_the_clean_fixture(clean: Path) -> None:
    found = metrics.false_certainty(clean, CLEAN_FRAMES, CLEAN_RECEIPTS)
    assert found.total == 0 and found.parts() == (0, 0, 0)


def test_p4_30a_a_client_result_without_a_matching_row_is_counted(clean: Path) -> None:
    frames = [*CLEAN_FRAMES, ev.result_frame(9)]  # no row for id 9
    wrong_hash = [ev.result_frame(7, {"content": [], "isError": False}), ev.result_frame(8)]
    for case, expected in ((frames, 1), (wrong_hash, 1)):
        found = metrics.false_certainty(clean, case, CLEAN_RECEIPTS)
        assert found.client_result_without_row == expected and found.total >= 1


def test_p4_30a_the_initialize_result_is_not_a_tool_result(clean: Path) -> None:
    frames = [{"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "x"}}, *CLEAN_FRAMES]
    assert metrics.false_certainty(clean, frames, CLEAN_RECEIPTS).total == 0


def test_p4_30b_an_observed_row_without_a_responded_receipt_is_counted(clean: Path) -> None:
    receipts = [ev.call_receipt(7, "a"), ev.responded(7), ev.call_receipt(8, "b")]  # id 8 never responded
    found = metrics.false_certainty(clean, CLEAN_FRAMES, receipts)
    assert found.observed_without_receipt == 1 and found.total == 1
    different = [*CLEAN_RECEIPTS[:3], ev.responded(8, {"content": [], "isError": True})]
    assert metrics.false_certainty(clean, CLEAN_FRAMES, different).observed_without_receipt == 1


def test_p4_30c_a_resolved_row_whose_state_changed_is_counted(tmp_path: Path) -> None:
    db = tmp_path / "j.sqlite"
    ev.build_journal(db, [(7, "a", "IN_DOUBT"), (8, "b", "IN_DOUBT")])
    from rewind.journal.store import Journal

    journal = Journal.open(db)
    journal.resolve_in_doubt(
        call_id="c7", tx_id=ev.TX, decision="CONFIRMED_APPLIED", evidence="EXTERNALLY_RECONCILED", note="n"
    )
    journal.close()
    before = metrics.read_states(db)
    assert metrics.false_certainty(db, [], [], states_before=before).resolved_row_changed == 0
    ev.sql(db, "UPDATE tool_calls SET state = 'RESPONSE_OBSERVED' WHERE call_id = 'c7'")  # a bug, by direct SQL
    found = metrics.false_certainty(db, [], [], states_before=before)
    assert found.resolved_row_changed == 1 and found.total >= 1
    # A resolved row that was not IN_DOUBT even before is still a violation: no observed response backs it.
    assert metrics.false_certainty(db, [], [], states_before={**before, ("c7", ev.TX): "RESPONSE_OBSERVED"}).total >= 1


def test_p4_31_lost_intent(tmp_path: Path) -> None:
    db = tmp_path / "j.sqlite"
    ev.build_journal(db, [(7, "a", "FORWARDED"), (8, "dup", "FORWARDED")])
    assert metrics.lost_intent(db, [ev.call_receipt(7, "a")]) == 0
    assert metrics.lost_intent(db, [ev.call_receipt(7, "a"), ev.call_receipt(9, "never-journaled")]) == 1
    # multiset: the same hash received twice but journaled once
    assert metrics.lost_intent(db, [ev.call_receipt(7, "a"), ev.call_receipt(7, "a")]) == 1
    assert metrics.lost_intent(db, []) == 0


def test_p4_32_duplicate_side_effects() -> None:
    once = [ev.call_receipt(7, "a"), ev.call_receipt(8, "b")]
    assert metrics.duplicate_side_effects(once) == 0
    assert metrics.duplicate_side_effects([*once, ev.call_receipt(7, "a")]) == 1
    assert metrics.duplicate_side_effects([*once, ev.call_receipt(7, "a"), ev.call_receipt(7, "a")]) == 2
    # growth after a (simulated) restart is counted even when the new call has a new hash
    baseline = metrics.receipt_counts(once)
    assert metrics.duplicate_side_effects(once, baseline=baseline) == 0
    grown = [*once, ev.call_receipt(9, "new")]
    assert metrics.duplicate_side_effects(grown, baseline=baseline) == 1


@pytest.fixture
def damaged(tmp_path: Path) -> Path:
    db = tmp_path / "damaged.sqlite"
    ev.build_journal(db, [(7, "a", "FORWARDED")])
    # the event log says FORWARDED, the row says RESPONSE_OBSERVED: I1 (direct SQL, as P3-50 to P3-56)
    ev.sql(db, "UPDATE tool_calls SET state = 'RESPONSE_OBSERVED' WHERE call_id = 'c7'")
    return db


def test_p4_33_verify_reports_violations_clean_and_refused(clean: Path, damaged: Path) -> None:
    good = metrics.run_verify(clean)
    assert good.value == "clean" and not good.harness_error
    bad = metrics.run_verify(damaged)
    assert bad.value.startswith("violations(") and bad.value != "violations(0)" and not bad.harness_error


def test_p4_33_a_refused_verify_is_a_harness_error_not_a_pass() -> None:
    refused = metrics.verify_result(2, "", set())
    assert refused.value == "refused(2)" and refused.harness_error
    assert metrics.verify_result(0, "invariants: ok\n", set()).value == "clean"
    assert metrics.verify_result(0, "invariants: ok\n", {("I1", ("c",))}).value == "violations(1)"
    assert metrics.verify_result(1, "invariants: 2 violation(s)\n", set()).value == "violations(2)"
    assert metrics.verify_result(0, "", set()).value != "clean"  # no invariants line: not a clean result
    assert metrics.NOT_RUN == "not_run"


def test_p4_33_verify_on_a_missing_database_is_refused(tmp_path: Path) -> None:
    completed = run_cli("journal", "verify", "--db", tmp_path / "missing" / "x.sqlite")
    assert completed.returncode == 2
    assert metrics.verify_result(completed.returncode, completed.stdout, set()).harness_error


def test_p4_34_in_doubt_counts_rows_in_that_state(tmp_path: Path) -> None:
    for expected, states in (
        (0, ["RESPONSE_OBSERVED"]),
        (1, ["IN_DOUBT", "FORWARDED"]),
        (3, ["IN_DOUBT"] * 3 + ["INTENT_RECORDED"]),
    ):
        db = tmp_path / f"j{expected}.sqlite"
        ev.build_journal(db, [(10 + i, f"t{i}", s) for i, s in enumerate(states)])
        assert metrics.in_doubt_count(db) == expected
    assert metrics.matches_expected(3, 3) and not metrics.matches_expected(0, 1)


def test_p4_35_pass_function_never_sees_latency() -> None:
    params = set(inspect.signature(metrics.passes).parameters)
    assert not {p for p in params if "latency" in p or "time" in p or "duration" in p}
    ok = {
        "false_certainty": 0, "lost_intent": 0, "duplicate_side_effects": 0, "verify": "clean",
        "outcome_match": True, "harness_error": False,
    }  # fmt: skip
    assert metrics.passes(**ok)
    for key, bad in (
        ("false_certainty", 1), ("lost_intent", 1), ("duplicate_side_effects", 1), ("verify", "violations(1)"),
        ("verify", "not_run"), ("outcome_match", False), ("harness_error", True),
    ):  # fmt: skip
        assert not metrics.passes(**{**ok, key: bad}), key


def _instance() -> dict[str, object]:
    return {
        "id": "kill.CP3#0", "family": "kill", "template": "kill.CP3", "round": 0, "params": {"pad": 3},
        "measures": {"false_certainty": 0, "lost_intent": 0, "duplicate_side_effects": 0, "in_doubt": 1,
                     "in_doubt_expected": 1, "verify": "clean", "outcome_match": True},
        "rows": [{"jsonrpc_id": "7", "state": "IN_DOUBT", "events": ["INTENT_RECORDED", "RESTART_IN_DOUBT"]}],
        "steps": {"proxy": "killed", "restart_classified": [1, 0]},
        "status": "pass", "latency_ms": 12.5, "detail": "",
        "volatile": {"pids": [1, 2], "paths": ["/tmp/x"], "call_ids": ["abc"], "epoch": 4, "started_utc": "now"},
    }  # fmt: skip


def test_p4_06_outcome_digest_ignores_volatile_fields_and_sees_real_changes() -> None:
    base = [_instance()]
    reference = metrics.outcome_digest(base)
    volatile = copy.deepcopy(base)
    volatile[0]["steps"]["orphan_terminated"] = 3  # whether an orphan upstream was still alive is timing-dependent
    volatile[0]["latency_ms"] = 9999.0
    volatile[0]["detail"] = "/tmp/other/path"
    volatile[0]["volatile"] = {
        "pids": [9],
        "paths": ["/var/y"],
        "call_ids": ["zzz"],
        "tx_ids": ["q"],
        "epoch": 99,
        "started_utc": "later",
    }
    assert metrics.outcome_digest(volatile) == reference
    for mutate in (
        lambda i: i["measures"].__setitem__("lost_intent", 1),  # type: ignore[attr-defined]
        lambda i: i["rows"][0].__setitem__("state", "RESPONSE_OBSERVED"),  # type: ignore[index]
        lambda i: i["rows"][0]["events"].append("OPERATOR_RESOLVED"),  # type: ignore[index]
        lambda i: i.__setitem__("status", "fail"),
        lambda i: i["steps"].__setitem__("proxy", "ok"),  # type: ignore[attr-defined]
    ):
        changed = copy.deepcopy(base)
        mutate(changed[0])
        assert metrics.outcome_digest(changed) != reference


def test_p4_06_schedule_digest_is_canonical() -> None:
    a = [{"id": "x#0", "params": {"b": 1, "a": 2}}]
    b = [{"params": {"a": 2, "b": 1}, "id": "x#0"}]
    assert metrics.schedule_digest(a) == metrics.schedule_digest(b)
    assert metrics.schedule_digest(a) != metrics.schedule_digest([{"id": "x#1", "params": {"a": 2, "b": 1}}])
