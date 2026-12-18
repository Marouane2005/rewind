"""Read-only data for ``rewind compensation list`` and ``rewind report compensation`` (Phase 5 spec P5-R16).

Statuses derived here are never stored (spec section 4). No payload, argument, response or source is read:
only hashes and operator text that the journal holds.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from rewind.journal.compensations import effective_compensation

# Listed first: work that is not finished or whose outcome is not established.
_FIRST = ("PLANNED", "DISPATCHED_UNOBSERVED", "IN_DOUBT")
STATUSES = (
    "PLANNED",
    "DISPATCHED_UNOBSERVED",
    "IN_DOUBT",
    "COMPLETE",
    "EFFECTIVELY_COMPLETE",
    "PARTIAL",
    "PARTIAL_NON_MONETARY",
    "FAILED",
)


def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]


def effective_status(row: dict[str, Any], events: list[dict[str, Any]], effective_reversed: int | None) -> str:
    state = row["state"]
    if state == "COMPENSATION_PLANNED":
        return "DISPATCHED_UNOBSERVED" if row["dispatch_recorded"] == 1 else "PLANNED"
    if state == "COMPENSATION_IN_DOUBT":
        return "IN_DOUBT"
    if state == "COMPENSATION_COMPLETE":
        return "COMPLETE"
    if state == "COMPENSATION_PARTIAL":
        done = effective_reversed is not None and effective_reversed == row["target_amount_minor"]
        return "EFFECTIVELY_COMPLETE" if done else "PARTIAL"
    if any(e["outcome"] == "PARTIAL_NON_MONETARY" for e in events):
        return "PARTIAL_NON_MONETARY"
    return "FAILED"


def build_compensation_report(
    conn: sqlite3.Connection, *, call_id: str | None = None, tx_id: str | None = None
) -> dict[str, Any]:
    where, params = ("", ()) if call_id is None else (" WHERE call_id = ? AND tx_id = ?", (call_id, tx_id))
    rows = _rows(conn, f"SELECT * FROM compensation_calls{where} ORDER BY rowid", params)
    entries = [_entry(conn, row) for row in rows]
    entries.sort(key=lambda e: 0 if e["effective_status"] in _FIRST else 1)  # stable: rowid order inside a group
    by_status = {name: sum(1 for e in entries if e["effective_status"] == name) for name in STATUSES}
    totals: dict[str, dict[str, int]] = {}
    for entry in entries:
        if entry["target_amount_minor"] is None:
            continue  # non-monetary
        bucket = totals.setdefault(
            entry["currency_code"],
            {
                "target_minor": 0,
                "reversed_minor": 0,
                "remaining_minor": 0,
                "compensations": 0,
                "unresolved_compensations": 0,
                "unresolved_target_minor": 0,
            },
        )
        if entry["reversed_minor"] is None:
            # No established amount yet (planned, dispatched or in doubt): its target is money at stake, shown
            # apart so that the reversed and remaining totals never pretend to cover it.
            bucket["unresolved_compensations"] += 1
            bucket["unresolved_target_minor"] += entry["target_amount_minor"]
            continue
        bucket["target_minor"] += entry["target_amount_minor"]
        bucket["reversed_minor"] += entry["reversed_minor"]
        bucket["remaining_minor"] += entry["remaining_minor"]
        bucket["compensations"] += 1
    return {
        "compensations": entries,
        "total": len(entries),
        "by_status": by_status,
        "monetary_totals": dict(sorted(totals.items())),
    }


def _entry(conn: sqlite3.Connection, row: dict[str, Any]) -> dict[str, Any]:
    compensation_id = row["compensation_id"]
    events = _rows(
        conn,
        "SELECT seq, event_type, evidence_kind, outcome, payload_sha256, amount_minor, currency_code, created_at "
        "FROM compensation_events WHERE compensation_id = ? ORDER BY seq",
        (compensation_id,),
    )
    plan = _rows(
        conn,
        "SELECT amount_minor, currency_code, detail FROM compensation_events "
        "WHERE compensation_id = ? AND seq = 1 AND event_type = 'COMPENSATION_PLANNED'",
        (compensation_id,),
    )
    detail = json.loads(plan[0]["detail"]) if plan and plan[0]["detail"] else {}
    effective_reversed, effective_remaining = effective_compensation(conn, compensation_id)
    resolutions = _rows(
        conn,
        "SELECT resolution_id, decision, evidence, note, created_at FROM operator_resolutions "
        "WHERE compensation_id = ? ORDER BY resolution_id",
        (compensation_id,),
    )
    adjustments = conn.execute(
        "SELECT COUNT(*) FROM compensation_adjustments WHERE compensation_id = ?", (compensation_id,)
    ).fetchone()[0]
    monetary_target = plan[0]["amount_minor"] if plan else None
    return {
        "compensation_id": compensation_id,
        "call_id": row["call_id"],
        "tx_id": row["tx_id"],
        "tool": detail.get("tool"),
        "effective_status": effective_status(row, events, effective_reversed),
        "stored_state": row["state"],
        "dispatch_recorded": row["dispatch_recorded"],
        "terminal_evidence": row["terminal_evidence"],
        "target_amount_minor": monetary_target,
        "currency_code": plan[0]["currency_code"] if plan else None,
        "minor_unit_exponent": detail.get("minor_unit_exponent"),
        "reversed_minor": effective_reversed,
        "remaining_minor": effective_remaining,
        "adjustments": int(adjustments),
        "output_attested": bool(detail.get("output_attested")),
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
        "events": events,
        "resolutions": resolutions,
    }
