"""Data invariants a single journal can show on its own (spec 6.1, UD-12: report only).

Covered: I1 (events 1..n, no gap), I2 (seq 1 is INTENT_RECORDED), I3 (state matches the last event),
I4 (events form a path in the state machine), I5 (evidence fields), I8 (at most one RESTART_IN_DOUBT).
Not covered here: I6 and I9 need an earlier observation, I7 holds only after a classification, and I10
is the structural verification that already refuses the open.

The check only reads. It never changes a row and its findings never change an exit code.
"""

from __future__ import annotations

import itertools
import sqlite3
from typing import Any

EVENT_STATE = {
    "INTENT_RECORDED": "INTENT_RECORDED",
    "FORWARDED": "FORWARDED",
    "RESPONSE_OBSERVED": "RESPONSE_OBSERVED",
    "CANCEL_REQUESTED": "CANCEL_REQUESTED",
    "TRANSPORT_LOST": "IN_DOUBT",
    "RESTART_IN_DOUBT": "IN_DOUBT",
}
_PENDING = ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")
_EDGES = {
    ("INTENT_RECORDED", "FORWARDED"),
    ("INTENT_RECORDED", "CANCEL_REQUESTED"),
    ("FORWARDED", "RESPONSE_OBSERVED"),
    ("FORWARDED", "CANCEL_REQUESTED"),
    *((state, "IN_DOUBT") for state in _PENDING),
}
CHECKED = ("I1", "I2", "I3", "I4", "I5", "I8")

Violation = tuple[str, str, str]  # (invariant id, call_id, tx_id)


def data_violations(conn: sqlite3.Connection) -> list[Violation]:
    found: set[Violation] = set()
    rows = conn.execute("SELECT call_id, tx_id, state FROM tool_calls ORDER BY rowid").fetchall()
    for call_id, tx_id, state in rows:
        events = conn.execute(
            "SELECT seq, event_type, evidence_kind, payload_sha256 FROM journal_events "
            "WHERE call_id = ? AND tx_id = ? ORDER BY seq",
            (call_id, tx_id),
        ).fetchall()
        _check_row(found, str(call_id), str(tx_id), str(state), events)
    return sorted(found)


def _check_row(found: set[Violation], call_id: str, tx_id: str, state: str, events: list[Any]) -> None:
    def add(invariant: str) -> None:
        found.add((invariant, call_id, tx_id))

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
    if any(s is None for s in implied) or any((a, b) not in _EDGES for a, b in itertools.pairwise(implied)):
        add("I4")
    for _seq, event_type, evidence, digest in events:
        if event_type == "RESPONSE_OBSERVED" and (
            evidence != "RESPONSE_CONFIRMED" or digest is None or len(str(digest)) != 64
        ):
            add("I5")
        if event_type == "RESTART_IN_DOUBT" and (evidence is not None or digest is not None):
            add("I5")
    if types.count("RESTART_IN_DOUBT") > 1:
        add("I8")
