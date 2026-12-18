"""Compensation invariants I17 to I24 (Phase 5 spec P5-R20), read-only and report-only.

Mirrors the test-side checker. Findings carry the compensation id, except I24, which is about a call.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

Finding = tuple[str, str, str, str]  # (invariant id, call_id, tx_id, compensation_id or "")
Add = Callable[[str], None]
Event = dict[str, Any]

_TERMINAL = ("COMPENSATION_COMPLETE", "COMPENSATION_PARTIAL", "COMPENSATION_FAILED")
_OUTCOME_EVENTS = (
    "COMPENSATION_RESPONSE_OBSERVED",
    "COMPENSATION_TRANSPORT_LOST",
    "COMPENSATION_RESTART_IN_DOUBT",
)
_DECISIONS = ("COMP_CONFIRMED_COMPLETE", "COMP_CONFIRMED_PARTIAL", "COMP_CONFIRMED_FAILED", "COMP_ACCEPTED_UNKNOWN")
_EVIDENCE = ("EXTERNALLY_RECONCILED", "RESPONSE_CONFIRMED")
_SNAPSHOT = (
    "target_amount_minor",
    "reversed_amount_minor",
    "remaining_amount_minor",
    "currency_code",
    "minor_unit_exponent",
)
_EVENT_COLUMNS = ("seq", "event_type", "evidence_kind", "outcome", "amount_minor", "currency_code")


def compensation_violations(conn: sqlite3.Connection) -> set[Finding]:
    found: set[Finding] = set()
    cursor = conn.execute("SELECT * FROM compensation_calls ORDER BY rowid")
    names = [c[0] for c in cursor.description]
    rows = [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]
    live_per_call: dict[tuple[str, str], int] = {}
    for row in rows:
        compensation_id = str(row["compensation_id"])
        events: list[Event] = [
            dict(zip(_EVENT_COLUMNS, e, strict=True))
            for e in conn.execute(
                f"SELECT {', '.join(_EVENT_COLUMNS)} FROM compensation_events WHERE compensation_id = ? ORDER BY seq",
                (compensation_id,),
            )
        ]
        add = _adder(found, row)
        _i17(conn, add, row, events)
        _i18(add, events)
        _i19(add, row, events)
        _i20(add, row, events)
        _i21(add, row, events)
        _i22(conn, add, row, events)
        _i23(conn, add, row, events)
        if row["dispatch_recorded"] == 1 and row["state"] != "COMPENSATION_FAILED":
            call = (str(row["call_id"]), str(row["tx_id"]))
            live_per_call[call] = live_per_call.get(call, 0) + 1
    for (call_id, tx_id), count in live_per_call.items():
        if count > 1:
            found.add(("I24", call_id, tx_id, ""))
    return found


def _adder(found: set[Finding], row: Event) -> Add:
    def add(invariant: str) -> None:
        found.add((invariant, str(row["call_id"]), str(row["tx_id"]), str(row["compensation_id"])))

    return add


def _i17(conn: sqlite3.Connection, add: Add, row: Event, events: list[Event]) -> None:
    if not events or events[0]["seq"] != 1 or events[0]["event_type"] != "COMPENSATION_PLANNED":
        add("I17")
    call = conn.execute(
        "SELECT state FROM tool_calls WHERE call_id = ? AND tx_id = ?", (row["call_id"], row["tx_id"])
    ).fetchone()
    if call is None:
        add("I17")
        return
    if call[0] == "RESPONSE_OBSERVED":
        return
    applied = conn.execute(
        "SELECT 1 FROM operator_resolutions WHERE call_id = ? AND tx_id = ? AND compensation_id IS NULL "
        "AND decision = 'CONFIRMED_APPLIED'",
        (row["call_id"], row["tx_id"]),
    ).fetchone()
    if call[0] != "IN_DOUBT" or applied is None:
        add("I17")


def _i18(add: Add, events: list[Event]) -> None:
    if [e["seq"] for e in events] != list(range(1, len(events) + 1)):
        add("I18")
        return
    phase = "start"
    for event in events:
        kind, outcome = event["event_type"], event["outcome"]
        if phase == "start" and kind == "COMPENSATION_PLANNED":
            phase = "planned"
        elif phase == "planned" and kind == "COMPENSATION_INTENT_RECORDED":
            phase = "intent"
        elif phase == "intent" and kind == "COMPENSATION_FORWARDED":
            phase = "forwarded"
        elif _decides(phase, kind):
            phase = _after(kind, outcome)
        elif phase == "partial" and kind == "COMPENSATION_ADJUSTED":
            phase = "partial"
        else:
            add("I18")
            return


def _decides(phase: str, kind: str) -> bool:
    """An outcome event after the intent, or an operator resolution of an in-doubt compensation."""

    return (phase in ("intent", "forwarded") and kind in _OUTCOME_EVENTS) or (
        phase == "in_doubt" and kind == "COMPENSATION_RESOLVED"
    )


def _after(kind: str, outcome: str | None) -> str:
    if kind in ("COMPENSATION_TRANSPORT_LOST", "COMPENSATION_RESTART_IN_DOUBT") or outcome == "COMPENSATION_IN_DOUBT":
        return "in_doubt"
    return "partial" if outcome == "COMPENSATION_PARTIAL" else "terminal"


def _i19(add: Add, row: Event, events: list[Event]) -> None:
    intents = [e for e in events if e["event_type"] == "COMPENSATION_INTENT_RECORDED"]
    if len(intents) > 1 or (row["dispatch_recorded"] == 1) != (len(intents) == 1):
        add("I19")


def _i20(add: Add, row: Event, events: list[Event]) -> None:
    if row["state"] in _TERMINAL:
        evidence = row["terminal_evidence"]
        deciding = [e for e in events if e["event_type"] in ("COMPENSATION_RESPONSE_OBSERVED", "COMPENSATION_RESOLVED")]
        ok = (
            evidence in _EVIDENCE
            and row["resolved_at"] is not None
            and row["resolution_recorded"] == 1
            and any(e["evidence_kind"] == evidence for e in deciding)
        )
        if not ok:
            add("I20")
    elif row["resolved_at"] is not None:
        add("I20")


def _i21(add: Add, row: Event, events: list[Event]) -> None:
    plan = events[0] if events and events[0]["event_type"] == "COMPENSATION_PLANNED" else None
    values = [row[c] for c in _SNAPSHOT]
    if all(v is None for v in values):
        if row["state"] in _TERMINAL and plan is not None and plan["amount_minor"] is not None:
            add("I21")  # a monetary outcome without its snapshot
        return
    if any(v is None for v in values) or plan is None:
        add("I21")
        return
    if (
        row["reversed_amount_minor"] + row["remaining_amount_minor"] != row["target_amount_minor"]
        or row["target_amount_minor"] != plan["amount_minor"]
        or row["currency_code"] != plan["currency_code"]
    ):
        add("I21")


def _i22(conn: sqlite3.Connection, add: Add, row: Event, events: list[Event]) -> None:
    adjustments = conn.execute(
        "SELECT adjustment_amount_minor, cumulative_reversed_minor FROM compensation_adjustments "
        "WHERE compensation_id = ? ORDER BY adjustment_id",
        (row["compensation_id"],),
    ).fetchall()
    adjusted = [e for e in events if e["event_type"] == "COMPENSATION_ADJUSTED"]
    if [a[0] for a in adjustments] != [e["amount_minor"] for e in adjusted]:
        add("I22")
    # Adjustment rows have no evidence column, so the evidence lives on the paired event and must be valid.
    if any(e["evidence_kind"] not in _EVIDENCE for e in adjusted):
        add("I22")
    if adjustments and row["state"] != "COMPENSATION_PARTIAL":
        add("I22")
    if adjustments and (row["target_amount_minor"] is None or adjustments[-1][1] > row["target_amount_minor"]):
        add("I22")


def _i23(conn: sqlite3.Connection, add: Add, row: Event, events: list[Event]) -> None:
    resolutions = conn.execute(
        "SELECT decision, evidence FROM operator_resolutions WHERE compensation_id = ? ORDER BY resolution_id",
        (row["compensation_id"],),
    ).fetchall()
    resolved = [e for e in events if e["event_type"] == "COMPENSATION_RESOLVED"]
    for index, event in enumerate(events):
        # A resolution belongs to a compensation that was in doubt at that point (P5-R20): the event before it
        # left the row COMPENSATION_IN_DOUBT (a lost or restarted dispatch, an unclassified reply, ACCEPTED_UNKNOWN).
        if event["event_type"] == "COMPENSATION_RESOLVED":
            before = events[index - 1] if index > 0 else None
            if before is None or (
                before["event_type"] not in ("COMPENSATION_TRANSPORT_LOST", "COMPENSATION_RESTART_IN_DOUBT")
                and before["outcome"] != "COMPENSATION_IN_DOUBT"
            ):
                add("I23")
    if len(resolutions) != len(resolved):
        add("I23")
        return
    for (decision, evidence), event in zip(resolutions, resolved, strict=True):
        unknown_without_evidence = (decision == "COMP_ACCEPTED_UNKNOWN") == (evidence is None)
        bad_evidence = evidence is not None and evidence not in _EVIDENCE
        if decision not in _DECISIONS or not unknown_without_evidence or bad_evidence:
            add("I23")
        if event["evidence_kind"] != evidence:
            add("I23")
