"""P5-24 (eligibility), P5-25 (source checks), P5-26 (plan), P5-28 (intent and outcome), P5-29 (restart),
plus the resolve and supplement write paths (P5-R14, P5-R15), all as library calls on a v4 journal."""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.support import comp_calls as h12
from tests.support import comp_contracts as h13
from tests.support.invariants import assert_valid

from rewind.compensation.classify import COMPLETE, FAILED, IN_DOUBT, PARTIAL, Classification
from rewind.compensation.hashing import canonical_sha256
from rewind.compensation.source import SOURCE_MAX_BYTES, parse_source
from rewind.contracts.models import Contract
from rewind.errors import CompensationDerivationError, CompensationRefusedError, ResolutionRefusedError
from rewind.journal.store import Journal

COUNT_TABLES = ("compensation_calls", "compensation_events", "compensation_adjustments", "operator_resolutions")


def counts(journal: Journal) -> dict[str, int]:
    conn = journal.connection
    return {t: int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in COUNT_TABLES}


def digests(journal: Journal) -> tuple[str, str]:
    conn = journal.connection
    out = []
    for table in ("tool_calls", "journal_events"):
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
        out.append(canonical_sha256([list(r) for r in rows]))
    return out[0], out[1]


def assert_nothing_written(journal: Journal, before: dict[str, int], before_digests: tuple[str, str]) -> None:
    assert counts(journal) == before
    assert digests(journal) == before_digests


@pytest.fixture
def contract() -> Contract:
    return h13.load(h13.NON_MONETARY_BLOCK)


@pytest.fixture
def money() -> Contract:
    return h13.load(h13.MONETARY_BLOCK)


@pytest.fixture
def jr(tmp_path: Path) -> Journal:
    journal = Journal.open(tmp_path / "journal.sqlite")
    h12.open_session(journal)
    try:
        yield journal
    finally:
        journal.close()


def _events(journal: Journal, comp: str) -> list[dict[str, Any]]:
    cur = journal.connection.execute(
        "SELECT * FROM compensation_events WHERE compensation_id = ? ORDER BY seq", (comp,)
    )
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r, strict=True)) for r in cur.fetchall()]


def _row(journal: Journal, comp: str) -> dict[str, Any]:
    cur = journal.connection.execute("SELECT * FROM compensation_calls WHERE compensation_id = ?", (comp,))
    names = [c[0] for c in cur.description]
    return dict(zip(names, cur.fetchone(), strict=True))


def _plan(journal: Journal, contract: Contract, fixture: h12.CallFixture, **kw: Any) -> Any:
    return journal.plan_compensation(
        contract, call_id=fixture.call_id, tx_id=fixture.tx_id, source=fixture.source, **kw
    )


# --- P5-24 -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["observed", "applied"])
def test_p5_24_eligible_calls(jr: Journal, contract: Contract, kind: str) -> None:
    fixture = h12.make_call(jr, "c-" + kind, kind)
    planned = _plan(jr, contract, fixture, attest_output=(kind == "applied"))
    assert planned.tool == "cancel_order"
    assert_valid(jr.db_path)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kind", ["observed-error", "intent", "forwarded", "cancel", "in-doubt", "not-applied", "unknown"]
)
def test_p5_24_every_other_call_is_refused_and_nothing_is_written(jr: Journal, contract: Contract, kind: str) -> None:
    fixture = h12.make_call(jr, "c-" + kind, kind)
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError):
        _plan(jr, contract, fixture, attest_output=True)
    assert_nothing_written(jr, before, dig)


def test_p5_24_a_superseding_resolution_changes_eligibility_at_once(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-sup", "applied")
    jr.resolve_in_doubt(
        call_id="c-sup", tx_id=fixture.tx_id, decision="CONFIRMED_NOT_APPLIED", evidence="EXTERNALLY_RECONCILED",
        note="later evidence", supersede=True,
    )  # fmt: skip
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError, match="CONFIRMED_NOT_APPLIED"):
        _plan(jr, contract, fixture, attest_output=True)
    assert_nothing_written(jr, before, dig)
    sup = h12.make_call(jr, "c-sup2", "superseded")
    with pytest.raises(CompensationRefusedError, match="CONFIRMED_NOT_APPLIED"):
        _plan(jr, contract, sup, attest_output=True)


def test_p5_24_read_tool_and_tool_without_a_block_are_refused(jr: Journal, contract: Contract) -> None:
    peek = h12.make_call(jr, "c-peek", "observed", tool="peek", input_value={})
    plain = h12.make_call(jr, "c-cancel", "observed", tool="cancel_order", input_value={"order_id": "x", "reason": "r"})
    for fixture in (peek, plain):
        before, dig = counts(jr), digests(jr)
        with pytest.raises(CompensationRefusedError):
            _plan(jr, contract, fixture)
        assert_nothing_written(jr, before, dig)


def test_p5_24_missing_call_and_undeclared_tool(jr: Journal, contract: Contract) -> None:
    with pytest.raises(CompensationRefusedError, match="does not exist"):
        jr.plan_compensation(contract, call_id="nope", tx_id=h12.TX, source={"input": {}}, attest_output=False)
    other = h12.make_call(jr, "c-ghost", "observed", tool="ghost_tool")
    with pytest.raises(CompensationRefusedError, match="not declared"):
        _plan(jr, contract, other)


# --- P5-25 -------------------------------------------------------------------------------------------


def _refused(
    jr: Journal, contract: Contract, fixture: h12.CallFixture, source: dict[str, Any], match: str, **kw: Any
) -> None:
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError, match=match) as caught:
        jr.plan_compensation(contract, call_id=fixture.call_id, tx_id=fixture.tx_id, source=source, **kw)
    assert "o-1" not in str(caught.value) and "widget" not in str(caught.value)  # never echoes content
    assert_nothing_written(jr, before, dig)


def test_p5_25_hash_mismatches_and_source_shapes(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-obs", "observed")
    bad_input = {**fixture.source, "input": {"sku": "widget", "amount_minor": 1001}}
    _refused(jr, contract, fixture, bad_input, "input does not match")
    bad_result = copy.deepcopy(fixture.source)
    bad_result["result"]["structuredContent"]["status"] = "other"
    _refused(jr, contract, fixture, bad_result, "result does not match")
    _refused(jr, contract, fixture, {"input": fixture.source["input"]}, "needs the observed result")
    _refused(jr, contract, fixture, {"input": fixture.source["input"], "error": h12.ERROR}, "error response")
    doubt = h12.make_call(jr, "c-app", "applied")
    _refused(jr, contract, doubt, doubt.source, "attest-output")


def test_p5_25_in_doubt_with_attestation_records_it(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-app", "applied")
    planned = _plan(jr, contract, fixture, attest_output=True)
    assert planned.output_attested is True
    detail = json.loads(_events(jr, planned.compensation_id)[0]["detail"])
    assert detail["output_attested"] is True


def test_p5_25_in_doubt_without_output_fails_when_the_mapping_reads_output(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-app", "applied")
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationDerivationError, match="output"):
        jr.plan_compensation(
            contract, call_id="c-app", tx_id=fixture.tx_id, source={"input": h12.INPUT}, attest_output=True
        )
    assert_nothing_written(jr, before, dig)


def test_p5_25_in_doubt_without_output_works_when_the_mapping_does_not_read_it(jr: Journal) -> None:
    block = copy.deepcopy(h13.NON_MONETARY_BLOCK)
    block["arguments"]["order_id"] = {"const": "fixed"}
    block["success_rule"] = {"==": [1, 1]}
    contract = h13.load(block)
    fixture = h12.make_call(jr, "c-app", "applied")
    planned = jr.plan_compensation(
        contract, call_id="c-app", tx_id=fixture.tx_id, source={"input": h12.INPUT}, attest_output=False
    )
    assert planned.output_attested is False


def test_p5_25_parse_source_bounds() -> None:
    ok = json.dumps({"input": {"a": 1}, "result": {"b": 2}}).encode()
    assert parse_source(ok)["input"] == {"a": 1}
    cases: dict[str, bytes] = {
        "larger than": b'{"input": {}, "result": "' + b"x" * SOURCE_MAX_BYTES + b'"}',
        "not UTF-8": b'{"input": {}, "result": "\xff"}',
        "not valid JSON": b"{nope",
        "JSON object": b"[1]",
        "duplicate": b'{"input": {}, "input": {}}',
        "NaN": b'{"input": NaN}',
        "deeper": b'{"input":' + b"[" * 30 + b"]" * 30 + b"}",
        "only input, result and error": b'{"input": {}, "extra": 1}',
        "no input": b'{"result": {}}',
        "both result and error": b'{"input": {}, "result": {}, "error": {}}',
    }
    for match, raw in cases.items():
        with pytest.raises(CompensationRefusedError, match=match):
            parse_source(raw)


def test_p5_25_an_error_relabelled_as_a_result_is_refused(jr: Journal, contract: Contract) -> None:
    """The journal hashes a result and an error the same way, so the hash alone cannot tell them apart (review fix)."""

    failed = h12.make_call(jr, "c-err", "observed-error")
    relabelled = {"input": failed.source["input"], "result": h12.ERROR}
    _refused(jr, contract, failed, relabelled, "shape of a JSON-RPC error")
    flagged = h12.make_call(jr, "c-flag", "observed", result={"content": [], "isError": True})
    _refused(jr, contract, flagged, flagged.source, "isError")
    attested = h12.make_call(jr, "c-att", "applied", result={"content": [], "isError": True})
    with pytest.raises(CompensationRefusedError, match="isError"):
        _plan(jr, contract, attested, attest_output=True)


def test_p5_25_a_deeply_nested_source_is_refused_not_crashed() -> None:
    for depth in (500, 20000):
        raw = b'{"input":' + b"[" * depth + b"]" * depth + b"}"
        with pytest.raises(CompensationRefusedError, match=r"deeper|not valid JSON"):
            parse_source(raw)


def test_p5_29_compensation_resolutions_do_not_count_as_call_resolutions(jr: Journal, contract: Contract) -> None:
    """Review fix: `journal resolve` counts only the call's own resolutions (compensation_id IS NULL)."""

    fixture = h12.make_call(jr, "c-app", "applied")  # one call resolution
    comp_id = _plan(jr, contract, fixture, attest_output=True).compensation_id
    request = jr.connection.execute(
        "SELECT payload_sha256 FROM compensation_events WHERE compensation_id = ? AND seq = 1", (comp_id,)
    ).fetchone()[0]
    jr.record_compensation_intent(comp_id, request)
    jr.record_compensation_forwarded(comp_id)
    jr.record_compensation_transport_lost(comp_id)
    jr.resolve_compensation(comp_id, decision="COMP_ACCEPTED_UNKNOWN", evidence=None, note="looked, unknown")
    jr.resolve_compensation(
        comp_id, decision="COMP_ACCEPTED_UNKNOWN", evidence=None, note="looked again", supersede=True
    )
    with pytest.raises(ResolutionRefusedError, match=r"already has 1 resolution\(s\)"):
        jr.resolve_in_doubt(
            call_id="c-app", tx_id=fixture.tx_id, decision="CONFIRMED_APPLIED", evidence="RESPONSE_CONFIRMED", note="n"
        )


# --- P5-26 -------------------------------------------------------------------------------------------


def test_p5_26_plan_writes_one_row_and_one_event(jr: Journal, contract: Contract, money: Contract) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    before = counts(jr)
    planned = _plan(jr, contract, fixture)
    assert counts(jr) == {**before, "compensation_calls": 1, "compensation_events": 1}
    row = _row(jr, planned.compensation_id)
    assert (row["state"], row["dispatch_recorded"], row["resolution_recorded"]) == ("COMPENSATION_PLANNED", 0, 0)
    assert all(row[c] is None for c in ("target_amount_minor", "reversed_amount_minor", "remaining_amount_minor"))
    (event,) = _events(jr, planned.compensation_id)
    assert (event["seq"], event["event_type"], event["payload_sha256"]) == (
        1,
        "COMPENSATION_PLANNED",
        planned.request_sha256,
    )
    assert event["amount_minor"] is None and event["currency_code"] is None
    assert json.loads(event["detail"])["output_attested"] is False
    assert planned.request_sha256 == canonical_sha256(
        {
            "name": "cancel_order",
            "arguments": {"order_id": "o-1", "reason": "operator compensation", "tag": "widget-undo"},
        }
    )

    second = h12.make_call(jr, "c-2", "observed")
    planned_money = _plan(jr, money, second)
    (event,) = _events(jr, planned_money.compensation_id)
    assert (event["amount_minor"], event["currency_code"]) == (1000, "EUR")
    assert json.loads(event["detail"])["minor_unit_exponent"] == 2
    assert _row(jr, planned_money.compensation_id)["target_amount_minor"] is None
    assert_valid(jr.db_path)  # type: ignore[arg-type]


@pytest.mark.parametrize("blocking", ["dispatched", "in-doubt", "complete"])
def test_p5_26_a_live_compensation_blocks_a_new_plan(jr: Journal, contract: Contract, blocking: str) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    first = _plan(jr, contract, fixture)
    jr.record_compensation_intent(first.compensation_id, first.request_sha256)
    if blocking == "in-doubt":
        jr.record_compensation_transport_lost(first.compensation_id)
    elif blocking == "complete":
        jr.record_compensation_outcome(first.compensation_id, Classification(COMPLETE), "a" * 64)
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError, match="another compensation"):
        _plan(jr, contract, fixture)
    assert_nothing_written(jr, before, dig)


def test_p5_26_monetary_partial_blocks_and_failed_or_undispatched_do_not(jr: Journal, money: Contract) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    first = _plan(jr, money, fixture)
    second = _plan(jr, money, fixture)  # an undispatched PLANNED row does not block
    assert second.compensation_id != first.compensation_id
    jr.record_compensation_intent(first.compensation_id, first.request_sha256)
    jr.record_compensation_outcome(
        first.compensation_id, Classification(PARTIAL, reversed_minor=400, remaining_minor=600), "b" * 64
    )
    with pytest.raises(CompensationRefusedError, match="COMPENSATION_PARTIAL"):
        _plan(jr, money, fixture)
    third = h12.make_call(jr, "c-3", "observed")
    t = _plan(jr, money, third)
    jr.record_compensation_intent(t.compensation_id, t.request_sha256)
    jr.record_compensation_outcome(
        t.compensation_id, Classification(FAILED, reversed_minor=0, remaining_minor=1000), "c" * 64
    )
    again = _plan(jr, money, third)  # an earlier FAILED does not block
    assert again.compensation_id != t.compensation_id


@pytest.mark.parametrize("bad", [1.5, "1000", True, -1])
def test_p5_26_bad_target_amount_writes_nothing(jr: Journal, money: Contract, bad: object) -> None:
    fixture = h12.make_call(jr, "c-1", "observed", input_value={"sku": "w", "amount_minor": bad})
    before, dig = counts(jr), digests(jr)
    with pytest.raises((CompensationDerivationError, CompensationRefusedError)):
        _plan(jr, money, fixture)
    assert_nothing_written(jr, before, dig)


def test_p5_26_a_failed_derivation_writes_nothing(jr: Journal) -> None:
    block = copy.deepcopy(h13.NON_MONETARY_BLOCK)
    block["arguments"]["order_id"] = {"const": 17}
    contract = h13.load(block)
    fixture = h12.make_call(jr, "c-1", "observed")
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationDerivationError):
        _plan(jr, contract, fixture)
    assert_nothing_written(jr, before, dig)


# --- P5-28 -------------------------------------------------------------------------------------------


def _dispatched(jr: Journal, contract: Contract, call: str) -> Any:
    fixture = h12.make_call(jr, call, "observed")
    planned = _plan(jr, contract, fixture)
    jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    return planned


def test_p5_28_intent_is_conditional_and_one_transaction(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    planned = _plan(jr, contract, fixture)
    with pytest.raises(CompensationRefusedError, match="request hash"):
        jr.record_compensation_intent(planned.compensation_id, "f" * 64)
    jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    row = _row(jr, planned.compensation_id)
    assert (row["state"], row["dispatch_recorded"]) == ("COMPENSATION_PLANNED", 1)
    types = [e["event_type"] for e in _events(jr, planned.compensation_id)]
    assert types == ["COMPENSATION_PLANNED", "COMPENSATION_INTENT_RECORDED"]
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError):  # a second call
        jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    assert_nothing_written(jr, before, dig)
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_28_intent_refused_when_another_compensation_of_the_call_is_live(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    first = _plan(jr, contract, fixture)
    second = _plan(jr, contract, fixture)
    jr.record_compensation_intent(first.compensation_id, first.request_sha256)
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError, match="another compensation"):
        jr.record_compensation_intent(second.compensation_id, second.request_sha256)
    assert_nothing_written(jr, before, dig)
    assert _row(jr, second.compensation_id)["dispatch_recorded"] == 0


def test_p5_28_intent_refused_on_a_terminal_row(jr: Journal, contract: Contract) -> None:
    planned = _dispatched(jr, contract, "c-1")
    jr.record_compensation_outcome(planned.compensation_id, Classification(COMPLETE), "a" * 64)
    with pytest.raises(CompensationRefusedError):
        jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)


def test_p5_28_non_monetary_outcomes(jr: Journal, contract: Contract) -> None:
    for call, classification, state, outcome in (
        ("c-a", Classification(COMPLETE), "COMPENSATION_COMPLETE", "COMPENSATION_COMPLETE"),
        ("c-b", Classification(FAILED), "COMPENSATION_FAILED", "COMPENSATION_FAILED"),
        ("c-c", Classification(FAILED, partial_non_monetary=True), "COMPENSATION_FAILED", "PARTIAL_NON_MONETARY"),
    ):
        planned = _dispatched(jr, contract, call)
        jr.record_compensation_outcome(planned.compensation_id, classification, "d" * 64)
        row = _row(jr, planned.compensation_id)
        assert (row["state"], row["terminal_evidence"], row["resolution_recorded"]) == (state, "RESPONSE_CONFIRMED", 1)
        assert row["resolved_at"] is not None and row["target_amount_minor"] is None
        last = _events(jr, planned.compensation_id)[-1]
        assert (last["event_type"], last["evidence_kind"], last["outcome"], last["payload_sha256"]) == (
            "COMPENSATION_RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", outcome, "d" * 64,
        )  # fmt: skip
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_28_monetary_outcomes_set_the_snapshot_once(jr: Journal, money: Contract) -> None:
    for call, reported, state in (
        ("c-a", 1000, "COMPENSATION_COMPLETE"),
        ("c-b", 400, "COMPENSATION_PARTIAL"),
        ("c-c", 0, "COMPENSATION_FAILED"),
    ):
        fixture = h12.make_call(jr, call, "observed")
        planned = _plan(jr, money, fixture)
        jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
        classification = Classification(state, reported, 1000 - reported)
        jr.record_compensation_outcome(planned.compensation_id, classification, "e" * 64)
        row = _row(jr, planned.compensation_id)
        assert (row["target_amount_minor"], row["reversed_amount_minor"], row["remaining_amount_minor"]) == (
            1000,
            reported,
            1000 - reported,
        )
        assert (row["currency_code"], row["minor_unit_exponent"], row["state"]) == ("EUR", 2, state)
        last = _events(jr, planned.compensation_id)[-1]
        assert (last["amount_minor"], last["currency_code"]) == (reported, "EUR")
        with pytest.raises(CompensationRefusedError):  # the outcome is written once
            jr.record_compensation_outcome(planned.compensation_id, classification, "e" * 64)
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_28_unclassifiable_response_leaves_the_row_in_doubt(jr: Journal, money: Contract) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    planned = _plan(jr, money, fixture)
    jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    jr.record_compensation_outcome(planned.compensation_id, Classification(IN_DOUBT, reason="odd"), "9" * 64)
    row = _row(jr, planned.compensation_id)
    assert row["state"] == "COMPENSATION_IN_DOUBT" and row["resolved_at"] is None
    assert row["resolution_recorded"] == 0 and row["target_amount_minor"] is None
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_28_forwarded_and_transport_lost(jr: Journal, contract: Contract) -> None:
    planned = _dispatched(jr, contract, "c-1")
    jr.record_compensation_forwarded(planned.compensation_id)
    jr.record_compensation_transport_lost(planned.compensation_id)
    row = _row(jr, planned.compensation_id)
    assert row["state"] == "COMPENSATION_IN_DOUBT" and row["resolved_at"] is None and row["terminal_evidence"] is None
    events = _events(jr, planned.compensation_id)
    assert [e["event_type"] for e in events] == [
        "COMPENSATION_PLANNED", "COMPENSATION_INTENT_RECORDED", "COMPENSATION_FORWARDED", "COMPENSATION_TRANSPORT_LOST",
    ]  # fmt: skip
    assert events[-1]["evidence_kind"] == "TRANSPORT_LOST"
    with pytest.raises(CompensationRefusedError):  # a late response after the transport was marked lost
        jr.record_compensation_outcome(planned.compensation_id, Classification(COMPLETE), "a" * 64)
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_28_failed_write_rolls_back_row_and_event_together(jr: Journal, contract: Contract) -> None:
    fixture = h12.make_call(jr, "c-1", "observed")
    planned = _plan(jr, contract, fixture)
    before = counts(jr)
    jr.fail_next_mutation(sqlite3.OperationalError("disk I/O error"))
    with pytest.raises(sqlite3.OperationalError):
        jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    assert counts(jr) == before
    assert _row(jr, planned.compensation_id)["dispatch_recorded"] == 0


# --- P5-29 -------------------------------------------------------------------------------------------


def test_p5_29_restart_classification(tmp_path: Path, contract: Contract) -> None:
    db = tmp_path / "journal.sqlite"
    first = Journal.open(db)
    h12.open_session(first)
    dispatched = _dispatched(first, contract, "c-d")
    idle = _plan(first, contract, h12.make_call(first, "c-i", "observed"))
    done = _dispatched(first, contract, "c-done")
    first.record_compensation_outcome(done.compensation_id, Classification(COMPLETE), "a" * 64)
    first.close()
    second = Journal.open(db)
    try:
        assert second.classify_compensation_orphans() == 1
        row = _row(second, dispatched.compensation_id)
        assert row["state"] == "COMPENSATION_IN_DOUBT" and row["resolved_at"] is None
        assert [e["event_type"] for e in _events(second, dispatched.compensation_id)][
            -1
        ] == "COMPENSATION_RESTART_IN_DOUBT"
        assert _row(second, idle.compensation_id)["state"] == "COMPENSATION_PLANNED"
        assert len(_events(second, idle.compensation_id)) == 1
        assert _row(second, done.compensation_id)["state"] == "COMPENSATION_COMPLETE"
        before = counts(second)
        assert second.classify_compensation_orphans() == 0
        assert counts(second) == before
    finally:
        second.close()
    assert_valid(db)


def test_p5_29_call_classification_also_classifies_compensations_in_one_transaction(
    tmp_path: Path, contract: Contract
) -> None:
    db = tmp_path / "journal.sqlite"
    first = Journal.open(db)
    h12.open_session(first)
    dispatched = _dispatched(first, contract, "c-d")
    h12.make_call(first, "c-pending", "forwarded")
    first.close()
    second = Journal.open(db)
    try:
        assert second.classify_orphans() == 1  # the return value still counts calls only
        assert _row(second, dispatched.compensation_id)["state"] == "COMPENSATION_IN_DOUBT"
    finally:
        second.close()
    assert_valid(db)


# --- resolve and supplement --------------------------------------------------------------------------


def _in_doubt(jr: Journal, contract: Contract, call: str) -> Any:
    planned = _dispatched(jr, contract, call)
    jr.record_compensation_transport_lost(planned.compensation_id)
    return planned


def test_p5_r14_resolve_non_monetary(jr: Journal, contract: Contract) -> None:
    for call, decision, state in (
        ("c-a", "COMP_CONFIRMED_COMPLETE", "COMPENSATION_COMPLETE"),
        ("c-b", "COMP_CONFIRMED_FAILED", "COMPENSATION_FAILED"),
    ):
        planned = _in_doubt(jr, contract, call)
        rid = jr.resolve_compensation(
            planned.compensation_id, decision=decision, evidence="EXTERNALLY_RECONCILED", note="checked the system"
        )
        row = _row(jr, planned.compensation_id)
        assert (row["state"], row["terminal_evidence"], row["resolution_recorded"], row["dispatch_recorded"]) == (
            state,
            "EXTERNALLY_RECONCILED",
            1,
            1,
        )
        res = jr.connection.execute(
            "SELECT compensation_id, call_id, decision FROM operator_resolutions WHERE resolution_id = ?", (rid,)
        ).fetchone()
        assert tuple(res) == (planned.compensation_id, call, decision)
        assert _events(jr, planned.compensation_id)[-1]["event_type"] == "COMPENSATION_RESOLVED"
        with pytest.raises(CompensationRefusedError, match="not COMPENSATION_IN_DOUBT"):
            jr.resolve_compensation(
                planned.compensation_id, decision=decision, evidence="EXTERNALLY_RECONCILED", note="again"
            )
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_r14_resolve_accepted_unknown_stays_in_doubt_and_needs_supersede(jr: Journal, contract: Contract) -> None:
    planned = _in_doubt(jr, contract, "c-a")
    jr.resolve_compensation(
        planned.compensation_id, decision="COMP_ACCEPTED_UNKNOWN", evidence=None, note="cannot tell"
    )
    assert _row(jr, planned.compensation_id)["state"] == "COMPENSATION_IN_DOUBT"
    with pytest.raises(CompensationRefusedError, match="supersede"):
        jr.resolve_compensation(
            planned.compensation_id,
            decision="COMP_CONFIRMED_COMPLETE",
            evidence="EXTERNALLY_RECONCILED",
            note="found it",
        )
    jr.resolve_compensation(
        planned.compensation_id,
        decision="COMP_CONFIRMED_COMPLETE",
        evidence="EXTERNALLY_RECONCILED",
        note="found it",
        supersede=True,
    )
    assert _row(jr, planned.compensation_id)["state"] == "COMPENSATION_COMPLETE"
    assert (
        jr.connection.execute(
            "SELECT COUNT(*) FROM operator_resolutions WHERE compensation_id = ?", (planned.compensation_id,)
        ).fetchone()[0]
        == 2
    )
    assert_valid(jr.db_path)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"decision": "COMP_NOPE", "evidence": "EXTERNALLY_RECONCILED"}, "unknown decision"),
        ({"decision": "COMP_CONFIRMED_COMPLETE", "evidence": None}, "requires evidence"),
        ({"decision": "COMP_CONFIRMED_COMPLETE", "evidence": "GUESS"}, "unknown evidence"),
        ({"decision": "COMP_ACCEPTED_UNKNOWN", "evidence": "EXTERNALLY_RECONCILED"}, "takes no evidence"),
        (
            {"decision": "COMP_CONFIRMED_COMPLETE", "evidence": "EXTERNALLY_RECONCILED", "note": "  "},
            "note is required",
        ),
        (
            {"decision": "COMP_CONFIRMED_COMPLETE", "evidence": "EXTERNALLY_RECONCILED", "note": "a\x1bb"},
            "control character",
        ),
        (
            {"decision": "COMP_CONFIRMED_COMPLETE", "evidence": "EXTERNALLY_RECONCILED", "reversed_minor": 5},
            "takes no amount",
        ),
        ({"decision": "COMP_CONFIRMED_PARTIAL", "evidence": "EXTERNALLY_RECONCILED"}, "partial_rule"),
    ],
)
def test_p5_r14_bad_resolutions_write_nothing(
    jr: Journal, contract: Contract, kwargs: dict[str, Any], match: str
) -> None:
    planned = _in_doubt(jr, contract, "c-a")
    before, dig = counts(jr), digests(jr)
    args = {"note": "n", **kwargs}
    with pytest.raises(CompensationRefusedError, match=match):
        jr.resolve_compensation(planned.compensation_id, **args)
    assert_nothing_written(jr, before, dig)


def test_p5_r14_resolution_is_refused_for_a_non_in_doubt_row(jr: Journal, contract: Contract) -> None:
    planned = _dispatched(jr, contract, "c-a")  # dispatched, not yet classified
    with pytest.raises(CompensationRefusedError, match="COMPENSATION_PLANNED"):
        jr.resolve_compensation(
            planned.compensation_id, decision="COMP_CONFIRMED_COMPLETE", evidence="EXTERNALLY_RECONCILED", note="n"
        )
    with pytest.raises(CompensationRefusedError, match="does not exist"):
        jr.resolve_compensation("nope", decision="COMP_CONFIRMED_COMPLETE", evidence="EXTERNALLY_RECONCILED", note="n")


def test_p5_r14_partial_non_monetary_only_with_a_declared_partial_rule(jr: Journal, contract: Contract) -> None:
    planned = _in_doubt(jr, contract, "c-a")
    jr.resolve_compensation(
        planned.compensation_id, decision="COMP_CONFIRMED_PARTIAL", evidence="EXTERNALLY_RECONCILED", note="half",
        partial_rule_declared=True,
    )  # fmt: skip
    row = _row(jr, planned.compensation_id)
    assert row["state"] == "COMPENSATION_FAILED"
    assert _events(jr, planned.compensation_id)[-1]["outcome"] == "PARTIAL_NON_MONETARY"
    assert_valid(jr.db_path)  # type: ignore[arg-type]


def test_p5_r14_resolve_monetary_sets_the_snapshot_from_the_plan(jr: Journal, money: Contract) -> None:
    results = {}
    for call, decision, extra in (
        ("c-a", "COMP_CONFIRMED_COMPLETE", {}),
        ("c-b", "COMP_CONFIRMED_FAILED", {}),
        ("c-c", "COMP_CONFIRMED_PARTIAL", {"reversed_minor": 300}),
    ):
        fixture = h12.make_call(jr, call, "observed")
        planned = _plan(jr, money, fixture)
        jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
        jr.record_compensation_transport_lost(planned.compensation_id)
        jr.resolve_compensation(
            planned.compensation_id, decision=decision, evidence="RESPONSE_CONFIRMED", note="seen", **extra
        )
        row = _row(jr, planned.compensation_id)
        results[call] = (
            row["state"],
            row["reversed_amount_minor"],
            row["remaining_amount_minor"],
            row["currency_code"],
            row["minor_unit_exponent"],
        )
    assert results == {
        "c-a": ("COMPENSATION_COMPLETE", 1000, 0, "EUR", 2),
        "c-b": ("COMPENSATION_FAILED", 0, 1000, "EUR", 2),
        "c-c": ("COMPENSATION_PARTIAL", 300, 700, "EUR", 2),
    }
    assert_valid(jr.db_path)  # type: ignore[arg-type]


@pytest.mark.parametrize("amount", [0, 1000, 1001, -3, 2000])
def test_p5_r14_monetary_partial_amount_bounds(jr: Journal, money: Contract, amount: int) -> None:
    fixture = h12.make_call(jr, "c-a", "observed")
    planned = _plan(jr, money, fixture)
    jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    jr.record_compensation_transport_lost(planned.compensation_id)
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError, match="0 < N < target"):
        jr.resolve_compensation(
            planned.compensation_id, decision="COMP_CONFIRMED_PARTIAL", evidence="EXTERNALLY_RECONCILED", note="n",
            reversed_minor=amount,
        )  # fmt: skip
    assert_nothing_written(jr, before, dig)


def _partial(jr: Journal, money: Contract, call: str = "c-a") -> Any:
    fixture = h12.make_call(jr, call, "observed")
    planned = _plan(jr, money, fixture)
    jr.record_compensation_intent(planned.compensation_id, planned.request_sha256)
    jr.record_compensation_outcome(
        planned.compensation_id, Classification(PARTIAL, reversed_minor=400, remaining_minor=600), "b" * 64
    )
    return planned


def test_p5_r15_supplement_appends_an_adjustment_and_an_event(jr: Journal, money: Contract) -> None:
    planned = _partial(jr, money)
    before = _row(jr, planned.compensation_id)
    jr.supplement_compensation(
        planned.compensation_id, amount_minor=250, evidence="EXTERNALLY_RECONCILED", note="refund seen"
    )
    jr.supplement_compensation(
        planned.compensation_id, amount_minor=350, evidence="EXTERNALLY_RECONCILED", note="rest seen"
    )
    assert _row(jr, planned.compensation_id) == before  # the parent and its snapshot are never rewritten
    rows = jr.connection.execute(
        "SELECT adjustment_amount_minor, cumulative_reversed_minor, remaining_after_minor, currency_code "
        "FROM compensation_adjustments WHERE compensation_id = ? ORDER BY adjustment_id",
        (planned.compensation_id,),
    ).fetchall()
    assert [tuple(r) for r in rows] == [(250, 650, 350, "EUR"), (350, 1000, 0, "EUR")]
    last = _events(jr, planned.compensation_id)[-1]
    assert (last["event_type"], last["amount_minor"], last["evidence_kind"]) == (
        "COMPENSATION_ADJUSTED",
        350,
        "EXTERNALLY_RECONCILED",
    )
    from rewind.journal.store import effective_compensation

    assert effective_compensation(jr.connection, planned.compensation_id) == (1000, 0)
    assert_valid(jr.db_path)  # type: ignore[arg-type]


@pytest.mark.parametrize("amount", [0, -5, 601, 1.5, True, "5"])
def test_p5_r15_bad_supplements_write_nothing(jr: Journal, money: Contract, amount: Any) -> None:
    planned = _partial(jr, money)
    before, dig = counts(jr), digests(jr)
    with pytest.raises(CompensationRefusedError):
        jr.supplement_compensation(
            planned.compensation_id, amount_minor=amount, evidence="EXTERNALLY_RECONCILED", note="n"
        )
    assert_nothing_written(jr, before, dig)


def test_p5_r15_supplement_needs_a_monetary_partial_row(jr: Journal, contract: Contract, money: Contract) -> None:
    non_monetary = _dispatched(jr, contract, "c-a")
    jr.record_compensation_outcome(non_monetary.compensation_id, Classification(COMPLETE), "a" * 64)
    in_doubt = _in_doubt(jr, contract, "c-b")
    for comp in (non_monetary.compensation_id, in_doubt.compensation_id):
        with pytest.raises(CompensationRefusedError, match="COMPENSATION_PARTIAL"):
            jr.supplement_compensation(comp, amount_minor=1, evidence="EXTERNALLY_RECONCILED", note="n")
    with pytest.raises(CompensationRefusedError):
        jr.supplement_compensation("nope", amount_minor=1, evidence="EXTERNALLY_RECONCILED", note="n")


def test_p5_kp7_a_failed_resolve_or_supplement_writes_nothing(jr: Journal, contract: Contract, money: Contract) -> None:
    planned = _in_doubt(jr, contract, "c-a")
    before, dig = counts(jr), digests(jr)
    jr.fail_next_mutation(sqlite3.OperationalError("disk I/O error"))
    with pytest.raises(sqlite3.OperationalError):
        jr.resolve_compensation(
            planned.compensation_id, decision="COMP_CONFIRMED_COMPLETE", evidence="EXTERNALLY_RECONCILED", note="n"
        )
    assert_nothing_written(jr, before, dig)
    partial = _partial(jr, money, "c-b")
    before, dig = counts(jr), digests(jr)
    jr.fail_next_mutation(sqlite3.OperationalError("disk I/O error"))
    with pytest.raises(sqlite3.OperationalError):
        jr.supplement_compensation(partial.compensation_id, amount_minor=1, evidence="EXTERNALLY_RECONCILED", note="n")
    assert_nothing_written(jr, before, dig)
