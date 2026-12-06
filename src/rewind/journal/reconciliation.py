"""Read queries behind ``rewind journal in-doubt`` and ``rewind report reconciliation`` (Phase 3 spec P3-R9, P3-R11).

Everything here only reads. The current resolution of a call is the one with the highest ``resolution_id``;
``created_at`` is never used for ordering because the clock is the host's. Resolution rows that name a
compensation belong to Phase 5 and are not part of these views. Only hashes are stored, so no argument value,
response payload or fence token can appear in a result.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from rewind.journal.resolutions import DECISIONS

UNRESOLVED = "UNRESOLVED"


def _resolution(row: Any) -> dict[str, Any]:
    resolution_id, decision, evidence, note, created_at = row
    return {
        "resolution_id": int(resolution_id),
        "decision": str(decision),
        "evidence": None if evidence is None else str(evidence),
        "note": None if note is None else str(note),
        "created_at": str(created_at),
    }


def in_doubt_calls(conn: sqlite3.Connection, *, include_resolved: bool) -> list[dict[str, Any]]:
    """Calls in state ``IN_DOUBT``, oldest first. Resolved ones only when ``include_resolved``."""

    calls: list[dict[str, Any]] = []
    rows = conn.execute(
        """
        SELECT call_id, tx_id, tool_name, jsonrpc_id, business_key, business_key_trust, arguments_sha256, created_at
          FROM tool_calls WHERE state = 'IN_DOUBT' ORDER BY created_at, rowid
        """
    ).fetchall()
    for call_id, tx_id, tool_name, jsonrpc_id, key, trust, arguments_sha256, created_at in rows:
        resolutions = conn.execute(
            "SELECT resolution_id, decision, evidence, note, created_at FROM operator_resolutions "
            "WHERE call_id = ? AND tx_id = ? AND compensation_id IS NULL ORDER BY resolution_id",
            (call_id, tx_id),
        ).fetchall()
        if resolutions and not include_resolved:
            continue
        last = conn.execute(
            "SELECT seq, event_type, created_at FROM journal_events WHERE call_id = ? AND tx_id = ? "
            "ORDER BY seq DESC LIMIT 1",
            (call_id, tx_id),
        ).fetchone()
        cancelled = conn.execute(
            "SELECT 1 FROM journal_events WHERE call_id = ? AND tx_id = ? AND event_type = 'CANCEL_REQUESTED'",
            (call_id, tx_id),
        ).fetchone()
        current = _resolution(resolutions[-1]) if resolutions else None
        calls.append(
            {
                "call_id": str(call_id),
                "tx_id": str(tx_id),
                "tool_name": str(tool_name),
                "jsonrpc_id": str(jsonrpc_id),
                "business_key": None if key is None else str(key),
                "business_key_trust": None if trust is None else str(trust),
                "arguments_sha256": None if arguments_sha256 is None else str(arguments_sha256),
                "created_at": str(created_at),
                "last_event": None
                if last is None
                else {"seq": int(last[0]), "event_type": str(last[1]), "created_at": str(last[2])},
                "cancel_requested": cancelled is not None,
                "resolution_count": len(resolutions),
                "resolution_status": UNRESOLVED if current is None else current["decision"],
                "current_resolution": current,
            }
        )
    return calls


def _tally(calls: list[dict[str, Any]]) -> dict[str, Any]:
    by_decision = dict.fromkeys(DECISIONS, 0)
    for call in calls:
        if call["current_resolution"] is not None:
            decision = call["current_resolution"]["decision"]
            by_decision[decision] = by_decision.get(decision, 0) + 1
    resolved = sum(by_decision.values())
    return {
        "in_doubt_total": len(calls),
        "unresolved": len(calls) - resolved,
        "resolved": resolved,
        "resolved_by_decision": by_decision,
    }


def reconciliation_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    """Totals, per-transaction totals and the full resolution history (spec P3-R11)."""

    calls = in_doubt_calls(conn, include_resolved=True)
    per_tx: dict[str, list[dict[str, Any]]] = {}
    for call in calls:
        per_tx.setdefault(call["tx_id"], []).append(call)
    history: list[dict[str, Any]] = []
    latest: dict[tuple[str, str], int] = {}
    for resolution_id, call_id, tx_id, decision, evidence, note, created_at in conn.execute(
        "SELECT resolution_id, call_id, tx_id, decision, evidence, note, created_at FROM operator_resolutions "
        "WHERE compensation_id IS NULL ORDER BY resolution_id"
    ):
        entry = _resolution((resolution_id, decision, evidence, note, created_at))
        latest[(str(call_id), str(tx_id))] = int(resolution_id)  # ascending order: the last one wins
        entry.update(
            call_id=str(call_id),
            tx_id=str(tx_id),
            outcome_established=decision in DECISIONS and decision != "ACCEPTED_UNKNOWN",
        )
        history.append(entry)
    for entry in history:
        entry["current"] = latest[(entry["call_id"], entry["tx_id"])] == entry["resolution_id"]
    return {
        **_tally(calls),
        "superseded_resolutions": sum(1 for entry in history if not entry["current"]),
        "transactions": [{"tx_id": tx_id, **_tally(items)} for tx_id, items in per_tx.items()],
        "history": history,
    }
