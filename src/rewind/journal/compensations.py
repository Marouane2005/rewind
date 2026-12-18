"""Compensation storage and state machine (Phase 5 spec P5-R7 to P5-R15, section 4 and section 8).

Every function here that writes takes an open fenced transaction (``Journal.write()``) and appends to
``compensation_events`` in the same transaction as the row change, so a row never changes without its event.
Nothing here contacts an upstream, retries or re-sends. Eligibility and the hash checks are re-read inside
the transaction, so a state change between a check and the write cannot slip through.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any

from rewind.compensation.classify import COMPLETE, FAILED, IN_DOUBT, PARTIAL, Classification
from rewind.compensation.derive import DerivedRequest, derive_compensation_request, is_amount
from rewind.compensation.hashing import block_sha256
from rewind.compensation.source import check_against_journal
from rewind.contracts.models import CompensationModel, Contract
from rewind.errors import CompensationRefusedError, JournalError
from rewind.journal.resolutions import EVIDENCE_VALUES, NOTE_MAX_LENGTH, require_text
from rewind.journal.timeutil import utc_now

PLANNED = "COMPENSATION_PLANNED"
CONFIRMED_COMPLETE = "COMP_CONFIRMED_COMPLETE"
CONFIRMED_PARTIAL = "COMP_CONFIRMED_PARTIAL"
CONFIRMED_FAILED = "COMP_CONFIRMED_FAILED"
ACCEPTED_UNKNOWN = "COMP_ACCEPTED_UNKNOWN"
COMP_DECISIONS = (CONFIRMED_COMPLETE, CONFIRMED_PARTIAL, CONFIRMED_FAILED, ACCEPTED_UNKNOWN)
PARTIAL_NON_MONETARY = "PARTIAL_NON_MONETARY"

# States that stop a second compensation of the same call (P5-R9). An undispatched PLANNED row does not.
_BLOCKING = (
    "(state IN ('COMPENSATION_PARTIAL', 'COMPENSATION_COMPLETE', 'COMPENSATION_IN_DOUBT') "
    "OR (state = 'COMPENSATION_PLANNED' AND dispatch_recorded = 1))"
)


@dataclass(frozen=True)
class PlannedCompensation:
    compensation_id: str
    call_id: str
    tx_id: str
    tool: str
    request_sha256: str
    target_amount_minor: int | None
    currency_code: str | None
    minor_unit_exponent: int | None
    output_attested: bool


def effective_compensation(conn: sqlite3.Connection, compensation_id: str) -> tuple[int | None, int | None]:
    """Return ``(effective_reversed, effective_remaining)``.

    The latest cumulative adjustment wins. Otherwise the original snapshot is used. ``effective_remaining``
    is target minus effective reversed. Both are ``None`` for a row without a monetary snapshot.
    """

    row = conn.execute(
        """
        SELECT
            target_amount_minor,
            COALESCE(
                (SELECT MAX(cumulative_reversed_minor)
                   FROM compensation_adjustments
                  WHERE compensation_id = compensation_calls.compensation_id),
                reversed_amount_minor
            ) AS effective_reversed
          FROM compensation_calls
         WHERE compensation_id = ?
        """,
        (compensation_id,),
    ).fetchone()
    if row is None:
        raise JournalError(f"compensation {compensation_id} does not exist")
    target = row[0]
    reversed_amount = row[1]
    if target is None or reversed_amount is None:
        return None, None
    return int(reversed_amount), int(target) - int(reversed_amount)


def append_event(
    conn: sqlite3.Connection,
    compensation_id: str,
    event_type: str,
    *,
    evidence_kind: str | None = None,
    outcome: str | None = None,
    payload_sha256: str | None = None,
    amount_minor: int | None = None,
    currency_code: str | None = None,
    detail: dict[str, Any] | None = None,
    created_at: str | None = None,
) -> int:
    """Append one ``compensation_events`` row with the next ``seq``. ``detail`` is JSON text with sorted keys."""

    seq = int(
        conn.execute(
            "SELECT COALESCE(MAX(seq), 0) + 1 FROM compensation_events WHERE compensation_id = ?",
            (compensation_id,),
        ).fetchone()[0]
    )
    text = None if detail is None else json.dumps(detail, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    conn.execute(
        """
        INSERT INTO compensation_events (
            compensation_id, seq, event_type, evidence_kind, outcome, payload_sha256,
            amount_minor, currency_code, detail, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            compensation_id,
            seq,
            event_type,
            evidence_kind,
            outcome,
            payload_sha256,
            amount_minor,
            currency_code,
            text,
            created_at or utc_now(),
        ),
    )
    return seq


def _row(conn: sqlite3.Connection, compensation_id: str) -> dict[str, Any]:
    cursor = conn.execute("SELECT * FROM compensation_calls WHERE compensation_id = ?", (compensation_id,))
    found = cursor.fetchone()
    if found is None:
        raise CompensationRefusedError("the compensation does not exist")
    names = [column[0] for column in cursor.description]
    return dict(zip(names, found, strict=True))


def _plan_event(conn: sqlite3.Connection, compensation_id: str) -> dict[str, Any]:
    found = conn.execute(
        """
        SELECT payload_sha256, amount_minor, currency_code, detail
          FROM compensation_events
         WHERE compensation_id = ? AND seq = 1 AND event_type = 'COMPENSATION_PLANNED'
        """,
        (compensation_id,),
    ).fetchone()
    if found is None:
        raise CompensationRefusedError("the compensation has no plan event")
    detail = json.loads(found[3]) if found[3] else {}
    return {"payload_sha256": found[0], "amount_minor": found[1], "currency_code": found[2], "detail": detail}


def state_of(conn: sqlite3.Connection, compensation_id: str) -> str:
    return str(_row(conn, compensation_id)["state"])


def partial_rule_declared(conn: sqlite3.Connection, contract: Contract, compensation_id: str) -> bool:
    row = _row(conn, compensation_id)
    found = conn.execute(
        "SELECT tool_name FROM tool_calls WHERE call_id = ? AND tx_id = ?", (row["call_id"], row["tx_id"])
    ).fetchone()
    tool = None if found is None else contract.tool(str(found[0]))
    if tool is None or tool.compensation is None:
        return False
    # Only the block the plan was made with may declare partial_rule (UD-48): an edited contract cannot add it.
    if block_sha256(tool.compensation) != _plan_event(conn, compensation_id)["detail"].get("block_sha256"):
        raise CompensationRefusedError("the contract's compensation block changed since the plan")
    return tool.compensation.partial_rule is not None


# --- eligibility and plan ---------------------------------------------------------------------------


def _eligible_call(conn: sqlite3.Connection, call_id: str, tx_id: str) -> tuple[str, str | None, str | None, bool]:
    """Return ``(tool_name, arguments_sha256, observed_payload_sha256, in_doubt)`` or refuse (P5-R7)."""

    row = conn.execute(
        "SELECT state, tool_name, arguments_sha256 FROM tool_calls WHERE call_id = ? AND tx_id = ?",
        (call_id, tx_id),
    ).fetchone()
    if row is None:
        raise CompensationRefusedError("the call does not exist in this transaction")
    state, tool_name, arguments_sha256 = row
    if state == "RESPONSE_OBSERVED":
        event = conn.execute(
            "SELECT evidence_kind, payload_sha256 FROM journal_events "
            "WHERE call_id = ? AND tx_id = ? AND event_type = 'RESPONSE_OBSERVED' ORDER BY seq DESC LIMIT 1",
            (call_id, tx_id),
        ).fetchone()
        if event is None or event[0] != "RESPONSE_CONFIRMED":
            raise CompensationRefusedError("the call's response was not confirmed by the journal")
        return str(tool_name), arguments_sha256, event[1], False
    if state == "IN_DOUBT":
        current = conn.execute(
            "SELECT decision FROM operator_resolutions WHERE call_id = ? AND tx_id = ? "
            "AND compensation_id IS NULL ORDER BY resolution_id DESC LIMIT 1",
            (call_id, tx_id),
        ).fetchone()
        if current is None:
            raise CompensationRefusedError("the call is IN_DOUBT with no resolution: its outcome is not established")
        if current[0] != "CONFIRMED_APPLIED":
            raise CompensationRefusedError(
                f"the call is IN_DOUBT and its current resolution is {current[0]}, not CONFIRMED_APPLIED"
            )
        return str(tool_name), arguments_sha256, None, True
    raise CompensationRefusedError(f"the call is {state}: only an observed or confirmed-applied call is eligible")


def plan(
    conn: sqlite3.Connection,
    contract: Contract,
    *,
    call_id: str,
    tx_id: str,
    source: dict[str, Any],
    attest_output: bool,
) -> PlannedCompensation:
    """The body of the ``plan`` transaction (P5-R9). ``conn`` is inside ``Journal.write()``."""

    tool_name, arguments_sha256, observed_sha256, in_doubt = _eligible_call(conn, call_id, tx_id)
    tool = contract.tool(tool_name)
    if tool is None:
        raise CompensationRefusedError("the call's tool is not declared in the contract")
    if tool.effect == "read":
        raise CompensationRefusedError("the call's tool is a read tool and has nothing to compensate")
    if tool.compensation is None:
        raise CompensationRefusedError("the call's tool declares no compensation")
    attested = check_against_journal(
        source,
        arguments_sha256=arguments_sha256,
        observed_sha256=observed_sha256,
        in_doubt=in_doubt,
        attest_output=attest_output,
    )
    derived = derive_compensation_request(
        contract, tool_name, {"input": source["input"], "output": source.get("result")}
    )
    blocking = conn.execute(
        f"SELECT compensation_id, state FROM compensation_calls WHERE call_id = ? AND tx_id = ? AND {_BLOCKING}",
        (call_id, tx_id),
    ).fetchone()
    if blocking is not None:
        raise CompensationRefusedError(
            f"another compensation of this call is {blocking[1]}; only FAILED ones allow a new plan"
        )
    return _insert_plan(conn, call_id, tx_id, derived, tool.compensation, attested)


def _insert_plan(
    conn: sqlite3.Connection, call_id: str, tx_id: str, derived: DerivedRequest, block: Any, attested: bool
) -> PlannedCompensation:
    compensation_id = str(uuid.uuid4())
    now = utc_now()
    conn.execute(
        """
        INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, dispatch_recorded,
                                        resolution_recorded, created_at)
        VALUES (?, ?, ?, 'COMPENSATION_PLANNED', 0, 0, ?)
        """,
        (compensation_id, call_id, tx_id, now),
    )
    append_event(
        conn,
        compensation_id,
        "COMPENSATION_PLANNED",
        payload_sha256=derived.request_sha256,
        amount_minor=derived.target_amount_minor,
        currency_code=derived.currency_code,
        detail={
            "block_sha256": block_sha256(block),
            "minor_unit_exponent": derived.minor_unit_exponent,
            "output_attested": attested,
            "tool": derived.name,
        },
        created_at=now,
    )
    return PlannedCompensation(
        compensation_id=compensation_id,
        call_id=call_id,
        tx_id=tx_id,
        tool=derived.name,
        request_sha256=derived.request_sha256,
        target_amount_minor=derived.target_amount_minor,
        currency_code=derived.currency_code,
        minor_unit_exponent=derived.minor_unit_exponent,
        output_attested=attested,
    )


# --- run path ---------------------------------------------------------------------------------------


def record_intent(conn: sqlite3.Connection, compensation_id: str, request_sha256: str) -> None:
    """Intent before forward (P5-R10 step 4): conditional update plus ``INTENT_RECORDED`` in one transaction."""

    row = _row(conn, compensation_id)
    if _plan_event(conn, compensation_id)["payload_sha256"] != request_sha256:
        raise CompensationRefusedError("the request hash differs from the planned request")
    if row["state"] != PLANNED or row["dispatch_recorded"] != 0:
        raise CompensationRefusedError(
            f"the compensation is {row['state']} (dispatch recorded: {row['dispatch_recorded']}) and cannot be run"
        )
    blocking = conn.execute(
        "SELECT state FROM compensation_calls "
        f"WHERE call_id = ? AND tx_id = ? AND compensation_id <> ? AND {_BLOCKING}",
        (row["call_id"], row["tx_id"], compensation_id),
    ).fetchone()
    if blocking is not None:
        raise CompensationRefusedError(f"another compensation of this call is {blocking[0]}")
    changed = conn.execute(
        "UPDATE compensation_calls SET dispatch_recorded = 1 "
        "WHERE compensation_id = ? AND state = 'COMPENSATION_PLANNED' AND dispatch_recorded = 0",
        (compensation_id,),
    )
    if changed.rowcount != 1:
        raise CompensationRefusedError("the compensation changed while it was being recorded")
    append_event(conn, compensation_id, "COMPENSATION_INTENT_RECORDED", payload_sha256=request_sha256)


@dataclass(frozen=True)
class PreparedRun:
    """Everything ``run`` needs, derived and checked read-only before the upstream starts (P5-R10 steps 1 and 2)."""

    compensation_id: str
    call_id: str
    tx_id: str
    original_tool: str
    request: DerivedRequest
    block: CompensationModel
    input_value: Any


def prepare_run(
    conn: sqlite3.Connection,
    contract: Contract,
    compensation_id: str,
    source: dict[str, Any],
    *,
    attest_output: bool,
) -> PreparedRun:
    """Re-derive and re-check a planned compensation. Reads only; a refusal sends and writes nothing."""

    row = _row(conn, compensation_id)
    if row["state"] != PLANNED or row["dispatch_recorded"] != 0:
        raise CompensationRefusedError(
            f"the compensation is {row['state']} (dispatch recorded: {row['dispatch_recorded']}) and cannot be run"
        )
    call_id, tx_id = str(row["call_id"]), str(row["tx_id"])
    tool_name, arguments_sha256, observed_sha256, in_doubt = _eligible_call(conn, call_id, tx_id)
    tool = contract.tool(tool_name)
    if tool is None or tool.compensation is None or tool.effect == "read":
        raise CompensationRefusedError("the contract no longer declares a compensation for the call's tool")
    plan_event = _plan_event(conn, compensation_id)
    attested = check_against_journal(
        source,
        arguments_sha256=arguments_sha256,
        observed_sha256=observed_sha256,
        in_doubt=in_doubt,
        attest_output=attest_output,
    )
    derived = derive_compensation_request(
        contract, tool_name, {"input": source["input"], "output": source.get("result")}
    )
    detail = plan_event["detail"]
    if derived.request_sha256 != plan_event["payload_sha256"]:
        raise CompensationRefusedError("the contract or the source changed since the plan: the request hash differs")
    if block_sha256(tool.compensation) != detail.get("block_sha256"):
        raise CompensationRefusedError("the contract's compensation block changed since the plan")
    if (
        derived.target_amount_minor != plan_event["amount_minor"]
        or derived.currency_code != plan_event["currency_code"]
    ):
        raise CompensationRefusedError("the monetary target changed since the plan")
    if attested != bool(detail.get("output_attested")):
        raise CompensationRefusedError("the source no longer matches the plan's attestation of the output")
    blocking = conn.execute(
        "SELECT state FROM compensation_calls "
        f"WHERE call_id = ? AND tx_id = ? AND compensation_id <> ? AND {_BLOCKING}",
        (call_id, tx_id, compensation_id),
    ).fetchone()
    if blocking is not None:
        raise CompensationRefusedError(f"another compensation of this call is {blocking[0]}")
    return PreparedRun(compensation_id, call_id, tx_id, tool_name, derived, tool.compensation, source["input"])


def _require_dispatched(conn: sqlite3.Connection, compensation_id: str) -> dict[str, Any]:
    row = _row(conn, compensation_id)
    if row["state"] != PLANNED or row["dispatch_recorded"] != 1:
        raise CompensationRefusedError(f"the compensation is {row['state']} and has no dispatch awaiting an outcome")
    return row


def record_forwarded(conn: sqlite3.Connection, compensation_id: str) -> None:
    _require_dispatched(conn, compensation_id)
    append_event(conn, compensation_id, "COMPENSATION_FORWARDED")


def record_transport_lost(conn: sqlite3.Connection, compensation_id: str) -> None:
    """Unobserved means in doubt (P5-R11)."""

    _require_dispatched(conn, compensation_id)
    conn.execute(
        "UPDATE compensation_calls SET state = 'COMPENSATION_IN_DOUBT' "
        "WHERE compensation_id = ? AND state = 'COMPENSATION_PLANNED' AND dispatch_recorded = 1",
        (compensation_id,),
    )
    append_event(conn, compensation_id, "COMPENSATION_TRANSPORT_LOST", evidence_kind="TRANSPORT_LOST", outcome=IN_DOUBT)


def classify_orphans(conn: sqlite3.Connection) -> int:
    """Dispatched ``PLANNED`` rows left by a previous lease holder become ``IN_DOUBT`` (P5-R12)."""

    pending = conn.execute(
        "SELECT compensation_id FROM compensation_calls "
        "WHERE state = 'COMPENSATION_PLANNED' AND dispatch_recorded = 1 ORDER BY rowid"
    ).fetchall()
    for (compensation_id,) in pending:
        moved = conn.execute(
            "UPDATE compensation_calls SET state = 'COMPENSATION_IN_DOUBT' "
            "WHERE compensation_id = ? AND state = 'COMPENSATION_PLANNED' AND dispatch_recorded = 1",
            (compensation_id,),
        )
        if moved.rowcount != 1:
            raise CompensationRefusedError("a dispatched compensation changed state during classification")
        append_event(conn, compensation_id, "COMPENSATION_RESTART_IN_DOUBT", outcome=IN_DOUBT)
    return len(pending)


def record_outcome(
    conn: sqlite3.Connection, compensation_id: str, classification: Classification, response_sha256: str
) -> None:
    """The outcome write (P5-R13): row and ``RESPONSE_OBSERVED`` event together."""

    _require_dispatched(conn, compensation_id)
    plan_event = _plan_event(conn, compensation_id)
    now = utc_now()
    state = classification.state
    outcome = PARTIAL_NON_MONETARY if classification.partial_non_monetary else state
    target = plan_event["amount_minor"]
    reported = classification.reversed_minor
    if state == IN_DOUBT:
        conn.execute(
            "UPDATE compensation_calls SET state = 'COMPENSATION_IN_DOUBT' WHERE compensation_id = ?",
            (compensation_id,),
        )
    elif target is None:
        _finish(conn, compensation_id, state, "RESPONSE_CONFIRMED", now)
    else:
        if reported is None or classification.remaining_minor is None:
            raise CompensationRefusedError("a monetary outcome needs the reported reversed amount")
        _finish(
            conn,
            compensation_id,
            state,
            "RESPONSE_CONFIRMED",
            now,
            snapshot=(
                int(target),
                reported,
                classification.remaining_minor,
                plan_event["currency_code"],
                plan_event["detail"].get("minor_unit_exponent"),
            ),
        )
    append_event(
        conn,
        compensation_id,
        "COMPENSATION_RESPONSE_OBSERVED",
        evidence_kind="RESPONSE_CONFIRMED",
        outcome=outcome,
        payload_sha256=response_sha256,
        amount_minor=reported,
        currency_code=plan_event["currency_code"] if reported is not None else None,
        detail=None if not classification.reason else {"reason": classification.reason},
        created_at=now,
    )


def _finish(
    conn: sqlite3.Connection,
    compensation_id: str,
    state: str,
    evidence: str,
    now: str,
    *,
    snapshot: tuple[int, int, int, str, int] | None = None,
) -> None:
    """Move a row to a terminal state; the snapshot columns are set here, once, for a monetary row."""

    sql = (
        "UPDATE compensation_calls SET state = ?, dispatch_recorded = 1, resolution_recorded = 1, "
        "terminal_evidence = ?, resolved_at = ?"
    )
    params: list[Any] = [state, evidence, now]
    if snapshot is not None:
        sql += (
            ", target_amount_minor = ?, reversed_amount_minor = ?, remaining_amount_minor = ?, "
            "currency_code = ?, minor_unit_exponent = ?"
        )
        params.extend(snapshot)
    sql += " WHERE compensation_id = ? AND state IN ('COMPENSATION_PLANNED', 'COMPENSATION_IN_DOUBT')"
    params.append(compensation_id)
    if conn.execute(sql, params).rowcount != 1:
        raise CompensationRefusedError("the compensation changed state while its outcome was being recorded")


# --- operator evidence ------------------------------------------------------------------------------


def _check_note_and_evidence(evidence: str | None, note: str) -> None:
    require_text("the note", note)
    if not note.strip():
        raise CompensationRefusedError("a note is required and must not be empty")
    if len(note) > NOTE_MAX_LENGTH:
        raise CompensationRefusedError(f"the note is longer than {NOTE_MAX_LENGTH} characters")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in note):
        raise CompensationRefusedError("the note contains a control character (U+0000 to U+001F or U+007F)")
    if evidence is not None and evidence not in EVIDENCE_VALUES:
        raise CompensationRefusedError(f"unknown evidence (expected one of {', '.join(EVIDENCE_VALUES)})")


def resolve(
    conn: sqlite3.Connection,
    compensation_id: str,
    *,
    decision: str,
    evidence: str | None,
    note: str,
    reversed_minor: int | None,
    partial_rule_declared: bool,
    supersede: bool,
) -> int:
    """Record an operator's evidence for a ``COMPENSATION_IN_DOUBT`` row (P5-R14). Returns ``resolution_id``."""

    if decision not in COMP_DECISIONS:
        raise CompensationRefusedError(f"unknown decision (expected one of {', '.join(COMP_DECISIONS)})")
    if decision == ACCEPTED_UNKNOWN:
        if evidence is not None:
            raise CompensationRefusedError("COMP_ACCEPTED_UNKNOWN records no established outcome and takes no evidence")
    elif evidence is None:
        raise CompensationRefusedError(f"{decision} requires evidence, one of {', '.join(EVIDENCE_VALUES)}")
    _check_note_and_evidence(evidence, note)
    row = _row(conn, compensation_id)
    if row["state"] != "COMPENSATION_IN_DOUBT":
        raise CompensationRefusedError(
            f"the compensation is {row['state']}, not COMPENSATION_IN_DOUBT; "
            "only an in-doubt compensation can be resolved"
        )
    existing = int(
        conn.execute(
            "SELECT COUNT(*) FROM operator_resolutions WHERE compensation_id = ?", (compensation_id,)
        ).fetchone()[0]
    )
    if existing and not supersede:
        raise CompensationRefusedError(f"the compensation already has {existing} resolution(s); pass --supersede")
    plan_event = _plan_event(conn, compensation_id)
    target = plan_event["amount_minor"]
    state, snapshot, amount, outcome = _resolution_effect(
        decision, reversed_minor, target, plan_event, partial_rule_declared
    )
    now = utc_now()
    resolution_id = conn.execute(
        """
        INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (row["call_id"], row["tx_id"], compensation_id, decision, evidence, note, now),
    ).lastrowid
    assert resolution_id is not None
    if state is not None:
        assert evidence is not None
        _finish(conn, compensation_id, state, evidence, now, snapshot=snapshot)
    append_event(
        conn,
        compensation_id,
        "COMPENSATION_RESOLVED",
        evidence_kind=evidence,
        outcome=outcome,
        amount_minor=amount,
        currency_code=plan_event["currency_code"] if amount is not None else None,
        detail={"decision": decision, "resolution_id": int(resolution_id)},
        created_at=now,
    )
    return int(resolution_id)


def _resolution_effect(
    decision: str,
    reversed_minor: int | None,
    target: int | None,
    plan_event: dict[str, Any],
    partial_rule_declared: bool,
) -> tuple[str | None, tuple[int, int, int, str, int] | None, int | None, str]:
    """Return ``(new state or None, snapshot or None, reported amount, event outcome)`` or refuse."""

    if decision == ACCEPTED_UNKNOWN:
        if reversed_minor is not None:
            raise CompensationRefusedError("COMP_ACCEPTED_UNKNOWN takes no amount")
        return None, None, None, IN_DOUBT
    exponent = plan_event["detail"].get("minor_unit_exponent")
    currency = plan_event["currency_code"]

    def snap(reversed_amount: int) -> tuple[int, int, int, str, int] | None:
        if target is None:
            return None
        return int(target), reversed_amount, int(target) - reversed_amount, str(currency), int(exponent)

    if decision == CONFIRMED_PARTIAL:
        if target is None:
            if not partial_rule_declared:
                raise CompensationRefusedError(
                    "a non-monetary compensation can be partial only when the contract declares partial_rule"
                )
            if reversed_minor is not None:
                raise CompensationRefusedError("a non-monetary compensation takes no amount")
            return FAILED, None, None, PARTIAL_NON_MONETARY
        if reversed_minor is None or not is_amount(reversed_minor) or not 0 < reversed_minor < target:
            raise CompensationRefusedError("COMP_CONFIRMED_PARTIAL needs --reversed-minor with 0 < N < target")
        return PARTIAL, snap(reversed_minor), reversed_minor, PARTIAL
    if reversed_minor is not None:
        raise CompensationRefusedError(f"{decision} takes no amount")
    if decision == CONFIRMED_COMPLETE:
        return COMPLETE, snap(target) if target is not None else None, target, COMPLETE
    return FAILED, snap(0), 0 if target is not None else None, FAILED


def supplement(conn: sqlite3.Connection, compensation_id: str, *, amount_minor: int, evidence: str, note: str) -> int:
    """Record money the operator established was reversed after a partial outcome (P5-R15)."""

    _check_note_and_evidence(evidence, note)
    if not is_amount(amount_minor) or amount_minor == 0:
        raise CompensationRefusedError("the supplemental amount must be a positive integer in minor units")
    row = _row(conn, compensation_id)
    if row["state"] != "COMPENSATION_PARTIAL" or row["target_amount_minor"] is None:
        raise CompensationRefusedError(
            f"the compensation is {row['state']}; a supplement needs a monetary COMPENSATION_PARTIAL row"
        )
    effective, _remaining = effective_compensation(conn, compensation_id)
    assert effective is not None
    cumulative = effective + amount_minor
    target = int(row["target_amount_minor"])
    if cumulative > target:
        raise CompensationRefusedError("the supplemental amount would exceed the target")
    now = utc_now()
    adjustment_id = conn.execute(
        """
        INSERT INTO compensation_adjustments (compensation_id, currency_code, adjustment_amount_minor,
                                              cumulative_reversed_minor, remaining_after_minor, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (compensation_id, row["currency_code"], amount_minor, cumulative, target - cumulative, now),
    ).lastrowid
    assert adjustment_id is not None
    append_event(
        conn,
        compensation_id,
        "COMPENSATION_ADJUSTED",
        evidence_kind=evidence,
        outcome=PARTIAL,
        amount_minor=amount_minor,
        currency_code=row["currency_code"],
        detail={"adjustment_id": int(adjustment_id), "cumulative_reversed_minor": cumulative, "note": note},
        created_at=now,
    )
    return int(adjustment_id)
