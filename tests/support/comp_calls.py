"""H12: calls in every eligibility class, built through the ``Journal`` API with matching source files."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rewind.compensation.hashing import canonical_sha256
from rewind.journal.store import Journal

TX = "t-comp"
INPUT: dict[str, Any] = {"sku": "widget", "amount_minor": 1000}
RESULT: dict[str, Any] = {"structuredContent": {"order_id": "o-1", "status": "created", "refunded_minor": 0}}
ERROR: dict[str, Any] = {"code": -32000, "message": "boom"}

KINDS = (
    "observed",
    "observed-error",
    "intent",
    "forwarded",
    "cancel",
    "in-doubt",
    "applied",
    "not-applied",
    "unknown",
    "superseded",
)


@dataclass(frozen=True)
class CallFixture:
    call_id: str
    tx_id: str
    source: dict[str, Any] = field(default_factory=dict)


def _mark(
    journal: Journal, call_id: str, state: str, event: str, evidence: str | None, sha: str | None, only: Any
) -> None:
    journal.mark_tool_state(
        call_id=call_id,
        tx_id=TX,
        state=state,
        event_type=event,
        evidence_kind=evidence,
        payload_sha256=sha,
        only_from=only,
    )


def open_session(journal: Journal) -> None:
    journal.record_proxy_session(session_id="s-comp", tx_id=TX)


def make_call(
    journal: Journal,
    call_id: str,
    kind: str,
    *,
    tool: str = "create_order",
    input_value: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
) -> CallFixture:
    """Record one call of ``kind`` (a member of ``KINDS``). The session must be open."""

    arguments = INPUT if input_value is None else input_value
    output = RESULT if result is None else result
    journal.record_tool_intent(
        call_id=call_id,
        tx_id=TX,
        jsonrpc_id=call_id,
        tool_name=tool,
        business_key="k-" + call_id,
        business_key_trust="CALL_ID_FALLBACK",
        arguments_sha256=canonical_sha256(arguments),
    )
    source: dict[str, Any] = {"input": arguments, "result": output}
    if kind == "cancel":
        _mark(journal, call_id, "CANCEL_REQUESTED", "CANCEL_REQUESTED", None, None, "INTENT_RECORDED")
        return CallFixture(call_id, TX, source)
    if kind == "intent":
        return CallFixture(call_id, TX, source)
    _mark(journal, call_id, "FORWARDED", "FORWARDED", None, None, "INTENT_RECORDED")
    if kind == "forwarded":
        return CallFixture(call_id, TX, source)
    if kind in ("observed", "observed-error"):
        observed: dict[str, Any] = ERROR if kind == "observed-error" else output
        _mark(
            journal, call_id, "RESPONSE_OBSERVED", "RESPONSE_OBSERVED", "RESPONSE_CONFIRMED",
            canonical_sha256(observed), "FORWARDED",
        )  # fmt: skip
        if kind == "observed-error":
            return CallFixture(call_id, TX, {"input": arguments, "error": ERROR})
        return CallFixture(call_id, TX, source)
    _mark(journal, call_id, "IN_DOUBT", "TRANSPORT_LOST", "TRANSPORT_LOST", None, ("FORWARDED",))
    if kind == "in-doubt":
        return CallFixture(call_id, TX, source)
    note = "operator established this"
    if kind == "applied":
        journal.resolve_in_doubt(
            call_id=call_id, tx_id=TX, decision="CONFIRMED_APPLIED", evidence="EXTERNALLY_RECONCILED", note=note
        )
    elif kind == "not-applied":
        journal.resolve_in_doubt(
            call_id=call_id, tx_id=TX, decision="CONFIRMED_NOT_APPLIED", evidence="EXTERNALLY_RECONCILED", note=note
        )
    elif kind == "unknown":
        journal.resolve_in_doubt(call_id=call_id, tx_id=TX, decision="ACCEPTED_UNKNOWN", evidence=None, note=note)
    elif kind == "superseded":
        journal.resolve_in_doubt(
            call_id=call_id, tx_id=TX, decision="CONFIRMED_APPLIED", evidence="EXTERNALLY_RECONCILED", note=note
        )
        journal.resolve_in_doubt(
            call_id=call_id,
            tx_id=TX,
            decision="CONFIRMED_NOT_APPLIED",
            evidence="EXTERNALLY_RECONCILED",
            note="later evidence",
            supersede=True,
        )
    else:
        raise ValueError(kind)
    return CallFixture(call_id, TX, source)
