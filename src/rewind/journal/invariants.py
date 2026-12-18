"""Data invariants a single journal can show on its own (spec 6.1, UD-12: report only).

Covered: I1 (events 1..n, no gap), I2 (seq 1 is INTENT_RECORDED), I3 (state matches the last event),
I4 (events form a path in the state machine), I5 (evidence fields), I8 (at most one RESTART_IN_DOUBT),
since schema version 3, I13 to I16 (operator resolutions, Phase 3 spec section 7) and, since schema
version 4, I17 to I24 (compensations, Phase 5 spec P5-R20, in ``comp_invariants.py``).
Not covered here: I6 and I9 need an earlier observation, I7 holds only after a classification, and I10
is the structural verification that already refuses the open.

The check only reads. It never changes a row and its findings never change an exit code.
"""

from __future__ import annotations

import itertools
import sqlite3
from typing import Any

from rewind.journal.comp_invariants import compensation_violations

EVENT_STATE = {
    "INTENT_RECORDED": "INTENT_RECORDED",
    "FORWARDED": "FORWARDED",
    "RESPONSE_OBSERVED": "RESPONSE_OBSERVED",
    "CANCEL_REQUESTED": "CANCEL_REQUESTED",
    "TRANSPORT_LOST": "IN_DOUBT",
    "RESTART_IN_DOUBT": "IN_DOUBT",
    "OPERATOR_RESOLVED": "IN_DOUBT",
}
_PENDING = ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")
_EDGES = {
    ("INTENT_RECORDED", "FORWARDED"),
    ("INTENT_RECORDED", "CANCEL_REQUESTED"),
    ("FORWARDED", "RESPONSE_OBSERVED"),
    ("FORWARDED", "CANCEL_REQUESTED"),
    *((state, "IN_DOUBT") for state in _PENDING),
}
CHECKED = (
    "I1", "I2", "I3", "I4", "I5", "I8", "I13", "I14", "I15", "I16",
    "I17", "I18", "I19", "I20", "I21", "I22", "I23", "I24",
)  # fmt: skip


def checked_for(schema_version: int | None) -> tuple[str, ...]:
    """The invariants ``data_violations`` actually runs for a journal of this version (I17 to I24 from v4)."""

    if schema_version is not None and schema_version >= 4:
        return CHECKED
    return CHECKED[: CHECKED.index("I17")]


_DECISIONS = ("CONFIRMED_APPLIED", "CONFIRMED_NOT_APPLIED", "ACCEPTED_UNKNOWN")
_EVIDENCE = ("EXTERNALLY_RECONCILED", "RESPONSE_CONFIRMED")

Violation = tuple[str, str, str, str]  # (invariant id, call_id, tx_id, compensation_id or "")


def data_violations(conn: sqlite3.Connection, *, schema_version: int | None = None) -> list[Violation]:
    found: set[Violation] = set()
    rows = conn.execute("SELECT call_id, tx_id, state FROM tool_calls ORDER BY rowid").fetchall()
    for call_id, tx_id, state in rows:
        events = conn.execute(
            "SELECT seq, event_type, evidence_kind, payload_sha256 FROM journal_events "
            "WHERE call_id = ? AND tx_id = ? ORDER BY seq",
            (call_id, tx_id),
        ).fetchall()
        _check_row(found, str(call_id), str(tx_id), str(state), events)
        resolutions = conn.execute(
            "SELECT decision, evidence FROM operator_resolutions "
            "WHERE call_id = ? AND tx_id = ? AND compensation_id IS NULL ORDER BY resolution_id",
            (call_id, tx_id),
        ).fetchall()
        _check_resolutions(found, str(call_id), str(tx_id), str(state), events, resolutions)
    if schema_version is not None and schema_version >= 4:
        found |= compensation_violations(conn)
    return sorted(found)


def _check_row(found: set[Violation], call_id: str, tx_id: str, state: str, events: list[Any]) -> None:
    def add(invariant: str) -> None:
        found.add((invariant, call_id, tx_id, ""))

    if not events:
        add("I1")
        return
    if [int(e[0]) for e in events] != list(range(1, len(events) + 1)):
        add("I1")
    types = [str(e[1]) for e in events]
    if types[0] != "INTENT_RECORDED":
        add("I2")
    if EVENT_STATE.get(types[-1]) != state:
        add("I3")
    implied = [EVENT_STATE.get(t) for t in types]
    if (
        any(s is None for s in implied)
        or any(_bad_step(a, b, kind) for (a, b), kind in zip(itertools.pairwise(implied), types[1:], strict=True))
        or types[0] == "OPERATOR_RESOLVED"
    ):
        add("I4")
    for _seq, event_type, evidence, digest in events:
        if event_type == "RESPONSE_OBSERVED" and (
            evidence != "RESPONSE_CONFIRMED" or digest is None or len(str(digest)) != 64
        ):
            add("I5")
        if event_type == "RESTART_IN_DOUBT" and (evidence is not None or digest is not None):
            add("I5")
        if event_type == "OPERATOR_RESOLVED" and digest is not None:
            add("I5")
    if types.count("RESTART_IN_DOUBT") > 1:
        add("I8")


def _bad_step(before: str | None, after: str | None, kind: str) -> bool:
    """I4 (amended): ``OPERATOR_RESOLVED`` needs ``IN_DOUBT`` before it and is the only event that repeats a state."""

    if kind == "OPERATOR_RESOLVED":
        return before != "IN_DOUBT"
    return (before, after) not in _EDGES


def _check_resolutions(
    found: set[Violation], call_id: str, tx_id: str, state: str, events: list[Any], resolutions: list[Any]
) -> None:
    """I13 to I16. Rows that carry a ``compensation_id`` belong to Phase 5 and are not judged."""

    def add(invariant: str) -> None:
        found.add((invariant, call_id, tx_id, ""))

    resolved_events = [e for e in events if str(e[1]) == "OPERATOR_RESOLVED"]
    if resolutions and state != "IN_DOUBT":
        add("I13")
    for decision, evidence in resolutions:
        if decision not in _DECISIONS:
            add("I14")
        elif decision == "ACCEPTED_UNKNOWN":
            if evidence is not None:
                add("I15")
        elif evidence not in _EVIDENCE:
            add("I15")
    paired = len(resolutions) == len(resolved_events) and all(
        r[1] == e[2] for r, e in zip(resolutions, resolved_events, strict=True)
    )
    if not paired or any(e[3] is not None for e in resolved_events):
        add("I16")
