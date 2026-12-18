"""H3+: journal invariant checker (Phase 2 spec 6.1, I1-I10; Phase 3 spec 7, I13-I16 and the amended I3/I4;
Phase 5 spec P5-R20, I17-I24 on a version 4 journal).

Reads through a separate read-only connection, never through ``Journal``, so it
takes no lease and does not change the epoch. I11 and I12 need the receipt log
and the client transcript and are not checked here.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import sqlite3
from pathlib import Path

from tests.support.snapshots import events as read_events
from tests.support.snapshots import ro_connect, verify_version

Violation = tuple[str, tuple[str, ...]]

_EVENT_STATE = {
    "INTENT_RECORDED": "INTENT_RECORDED",
    "FORWARDED": "FORWARDED",
    "RESPONSE_OBSERVED": "RESPONSE_OBSERVED",
    "CANCEL_REQUESTED": "CANCEL_REQUESTED",
    "TRANSPORT_LOST": "IN_DOUBT",
    "RESTART_IN_DOUBT": "IN_DOUBT",
    "OPERATOR_RESOLVED": "IN_DOUBT",
}
RESOLUTION_DECISIONS = ("CONFIRMED_APPLIED", "CONFIRMED_NOT_APPLIED", "ACCEPTED_UNKNOWN")
_EVIDENCE = ("EXTERNALLY_RECONCILED", "RESPONSE_CONFIRMED")
_PENDING = ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")
_EDGES = {
    ("INTENT_RECORDED", "FORWARDED"),
    ("INTENT_RECORDED", "CANCEL_REQUESTED"),
    ("FORWARDED", "RESPONSE_OBSERVED"),
    ("FORWARDED", "CANCEL_REQUESTED"),
    *((state, "IN_DOUBT") for state in _PENDING),
}


class InvariantViolation(AssertionError):
    pass


def violations(
    db: Path,
    *,
    previous_epoch: int | None = None,
    expect_epoch: int | None = None,
    prior_events: list[dict[str, object]] | None = None,
    classified_tx_ids: frozenset[str] | None = None,
    legacy_compensation_rows: bool = False,
) -> set[Violation]:
    """Return the violated invariants as ``(id, key)`` pairs.

    ``legacy_compensation_rows`` skips I17 to I24: the migration fixtures hold ``compensation_*`` rows inserted by
    direct SQL (no build before Phase 5 wrote them), which have no events and break those invariants by design.

    ``prior_events`` (events read before the operation under test) enables I6.
    ``classified_tx_ids`` (the current session's transactions) enables I7.
    """

    found: set[Violation] = set()
    version = _declared(db)
    try:
        if version is None:
            raise ValueError("no declared version")
        verify_version(db, version)
    except Exception:
        found.add(("I10", (str(version),)))
    try:
        _check_data(db, found, previous_epoch, expect_epoch, prior_events, classified_tx_ids, legacy_compensation_rows)
    except sqlite3.Error:
        # A schema that fails I10 may be unreadable; any other unreadable journal is an error.
        if not any(item[0] == "I10" for item in found):
            raise
    return found


def _check_data(
    db: Path,
    found: set[Violation],
    previous_epoch: int | None,
    expect_epoch: int | None,
    prior_events: list[dict[str, object]] | None,
    classified_tx_ids: frozenset[str] | None,
    legacy_compensation_rows: bool,
) -> None:
    conn = ro_connect(db)
    try:
        rows = conn.execute("SELECT call_id, tx_id, state FROM tool_calls ORDER BY rowid").fetchall()
        for call_id, tx_id, state in rows:
            key = (str(call_id), str(tx_id))
            evs = conn.execute(
                "SELECT seq, event_type, evidence_kind, payload_sha256 FROM journal_events "
                "WHERE call_id = ? AND tx_id = ? ORDER BY seq",
                key,
            ).fetchall()
            _check_row(found, key, str(state), evs, classified_tx_ids)
            resolutions = conn.execute(
                "SELECT decision, evidence FROM operator_resolutions "
                "WHERE call_id = ? AND tx_id = ? AND compensation_id IS NULL ORDER BY resolution_id",
                key,
            ).fetchall()
            _check_resolutions(found, key, str(state), evs, resolutions)
        epoch = int(conn.execute("SELECT epoch FROM proxy_leases WHERE id = 1").fetchone()[0])
        version = int(conn.execute("SELECT schema_version FROM schema_meta WHERE id = 1").fetchone()[0])
        if version >= 4 and not legacy_compensation_rows:
            _check_compensations(conn, found)
    finally:
        conn.close()
    if previous_epoch is not None and epoch < previous_epoch:
        found.add(("I9", (str(epoch),)))
    if expect_epoch is not None and epoch != expect_epoch:
        found.add(("I9", (str(epoch),)))
    if prior_events is not None:
        current = {int(e["event_id"]): e for e in read_events(db)}  # type: ignore[call-overload]
        for old in prior_events:
            if current.get(int(old["event_id"])) != old:  # type: ignore[call-overload]
                found.add(("I6", (str(old["event_id"]),)))


def _declared(db: Path) -> int | None:
    conn = ro_connect(db)
    try:
        return int(conn.execute("SELECT schema_version FROM schema_meta WHERE id = 1").fetchone()[0])
    except (sqlite3.Error, TypeError, ValueError):
        return None
    finally:
        conn.close()


def _check_row(
    found: set[Violation],
    key: tuple[str, str],
    state: str,
    evs: list[sqlite3.Row],
    classified_tx_ids: frozenset[str] | None,
) -> None:
    if not evs:
        found.add(("I1", key))
        return
    seqs = [int(e[0]) for e in evs]
    if seqs != list(range(1, len(evs) + 1)):
        found.add(("I1", key))
    types = [str(e[1]) for e in evs]
    if types[0] != "INTENT_RECORDED":
        found.add(("I2", key))
    if _EVENT_STATE.get(types[-1]) != state:
        found.add(("I3", key))
    implied = [_EVENT_STATE.get(t) for t in types]
    if any(s is None for s in implied) or any(
        _bad_step(a, b, kind) for (a, b), kind in zip(itertools.pairwise(implied), types[1:], strict=True)
    ):
        found.add(("I4", key))
    if types[0] == "OPERATOR_RESOLVED":
        found.add(("I4", key))
    for _seq, event_type, evidence, sha in evs:
        if event_type == "RESPONSE_OBSERVED" and (
            evidence != "RESPONSE_CONFIRMED" or sha is None or len(str(sha)) != 64
        ):
            found.add(("I5", key))
        if event_type == "RESTART_IN_DOUBT" and (evidence is not None or sha is not None):
            found.add(("I5", key))
        if event_type == "OPERATOR_RESOLVED" and sha is not None:
            found.add(("I5", key))
    if types.count("RESTART_IN_DOUBT") > 1:
        found.add(("I8", key))
    if classified_tx_ids is not None and state in _PENDING and key[1] not in classified_tx_ids:
        found.add(("I7", key))


def _bad_step(before: str | None, after: str | None, kind: str) -> bool:
    """I4 (amended): ``OPERATOR_RESOLVED`` needs ``IN_DOUBT`` before it and is the only event that repeats a state."""

    if kind == "OPERATOR_RESOLVED":
        return before != "IN_DOUBT"
    return (before, after) not in _EDGES


def _check_resolutions(
    found: set[Violation],
    key: tuple[str, str],
    state: str,
    evs: list[sqlite3.Row],
    resolutions: list[sqlite3.Row],
) -> None:
    """I13 to I16. Rows that carry a ``compensation_id`` belong to Phase 5 and are not judged."""

    events = [e for e in evs if str(e[1]) == "OPERATOR_RESOLVED"]
    if resolutions and state != "IN_DOUBT":
        found.add(("I13", key))
    for decision, evidence in resolutions:
        if decision not in RESOLUTION_DECISIONS:
            found.add(("I14", key))
        elif decision == "ACCEPTED_UNKNOWN":
            if evidence is not None:
                found.add(("I15", key))
        elif evidence not in _EVIDENCE:
            found.add(("I15", key))
    paired = len(resolutions) == len(events) and all(r[1] == e[2] for r, e in zip(resolutions, events, strict=True))
    if not paired or any(e[3] is not None for e in events):
        found.add(("I16", key))


def assert_valid(db: Path, **kwargs: object) -> None:
    """Strict mode: fail on any violation or on any SQLite error while reading."""

    found = violations(db, **kwargs)  # type: ignore[arg-type]
    if found:
        raise InvariantViolation(f"journal invariants violated: {sorted(found)}")


def check_write_ahead_intent(db: Path, tool_call_receipts: list[dict[str, object]]) -> None:
    """I11: every ``tools/call`` the upstream received has a committed row with the same argument hash.

    Compared as multisets, so a call that reached the upstream without a row (or twice) fails.
    """

    conn = ro_connect(db)
    try:
        rows = [
            str(r[0])
            for r in conn.execute(
                "SELECT c.arguments_sha256 FROM tool_calls c JOIN journal_events e "
                "ON e.call_id = c.call_id AND e.tx_id = c.tx_id AND e.seq = 1 AND e.event_type = 'INTENT_RECORDED'"
            )
        ]
    finally:
        conn.close()
    received = sorted(str(r["args_sha256"]) for r in tool_call_receipts)
    missing = list(received)
    for digest in rows:
        if digest in missing:
            missing.remove(digest)
    if missing:
        raise InvariantViolation(f"I11: upstream received calls with no journal row: {missing}")


def check_no_false_completion(db: Path, transcript: list[dict[str, object]]) -> None:
    """I12: a result the client received has a ``RESPONSE_OBSERVED`` row with the matching hash."""

    conn = ro_connect(db)
    try:
        for frame in transcript:
            if "result" not in frame or frame.get("id") in (None, 1):
                continue
            key = json.dumps(frame["id"], ensure_ascii=False, separators=(",", ":"))
            observed = conn.execute(
                "SELECT e.payload_sha256 FROM tool_calls c JOIN journal_events e "
                "ON e.call_id = c.call_id AND e.tx_id = c.tx_id "
                "WHERE c.jsonrpc_id = ? AND c.state = 'RESPONSE_OBSERVED' AND e.event_type = 'RESPONSE_OBSERVED'",
                (key,),
            ).fetchall()
            digest = hashlib.sha256(
                json.dumps(frame["result"], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            ).hexdigest()
            if [str(r[0]) for r in observed] != [digest]:
                raise InvariantViolation(f"I12: result for id {frame['id']} has no matching RESPONSE_OBSERVED row")
    finally:
        conn.close()


_COMP_TERMINAL = ("COMPENSATION_COMPLETE", "COMPENSATION_PARTIAL", "COMPENSATION_FAILED")
_COMP_OUTCOME_EVENTS = (
    "COMPENSATION_RESPONSE_OBSERVED",
    "COMPENSATION_TRANSPORT_LOST",
    "COMPENSATION_RESTART_IN_DOUBT",
)
_COMP_DECISIONS = (
    "COMP_CONFIRMED_COMPLETE",
    "COMP_CONFIRMED_PARTIAL",
    "COMP_CONFIRMED_FAILED",
    "COMP_ACCEPTED_UNKNOWN",
)
_SNAPSHOT = (
    "target_amount_minor",
    "reversed_amount_minor",
    "remaining_amount_minor",
    "currency_code",
    "minor_unit_exponent",
)


def _check_compensations(conn: sqlite3.Connection, found: set[Violation]) -> None:
    """I17 to I24 (Phase 5 spec P5-R20)."""

    cursor = conn.execute("SELECT * FROM compensation_calls ORDER BY rowid")
    names = [c[0] for c in cursor.description]
    rows = [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]
    live_per_call: dict[tuple[str, str], int] = {}
    for row in rows:
        cid = str(row["compensation_id"])
        key = (cid,)
        events = [
            dict(r)
            for r in conn.execute("SELECT * FROM compensation_events WHERE compensation_id = ? ORDER BY seq", (cid,))
        ]
        _i17(conn, found, key, row, events)
        _i18(found, key, events)
        _i19(found, key, row, events)
        _i20(found, key, row, events)
        _i21(found, key, row, events)
        _i22(conn, found, key, row, events)
        _i23(conn, found, key, row, events)
        if row["dispatch_recorded"] == 1 and row["state"] != "COMPENSATION_FAILED":
            call = (str(row["call_id"]), str(row["tx_id"]))
            live_per_call[call] = live_per_call.get(call, 0) + 1
    for call, count in live_per_call.items():
        if count > 1:
            found.add(("I24", call))


def _i17(conn: sqlite3.Connection, found: set[Violation], key: tuple[str, ...], row: dict, events: list[dict]) -> None:
    if not events or events[0]["seq"] != 1 or events[0]["event_type"] != "COMPENSATION_PLANNED":
        found.add(("I17", key))
    call = conn.execute(
        "SELECT state FROM tool_calls WHERE call_id = ? AND tx_id = ?", (row["call_id"], row["tx_id"])
    ).fetchone()
    if call is None:
        found.add(("I17", key))
        return
    if call[0] == "RESPONSE_OBSERVED":
        return
    applied = conn.execute(
        "SELECT 1 FROM operator_resolutions WHERE call_id = ? AND tx_id = ? AND compensation_id IS NULL "
        "AND decision = 'CONFIRMED_APPLIED'",
        (row["call_id"], row["tx_id"]),
    ).fetchone()
    if call[0] != "IN_DOUBT" or applied is None:
        found.add(("I17", key))


def _i18(found: set[Violation], key: tuple[str, ...], events: list[dict]) -> None:
    if [e["seq"] for e in events] != list(range(1, len(events) + 1)):
        found.add(("I18", key))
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
            found.add(("I18", key))
            return


def _decides(phase: str, kind: str) -> bool:
    """An outcome event after the intent, or an operator resolution of an in-doubt compensation."""

    return (phase in ("intent", "forwarded") and kind in _COMP_OUTCOME_EVENTS) or (
        phase == "in_doubt" and kind == "COMPENSATION_RESOLVED"
    )


def _after(kind: str, outcome: str | None) -> str:
    if kind in ("COMPENSATION_TRANSPORT_LOST", "COMPENSATION_RESTART_IN_DOUBT") or outcome == "COMPENSATION_IN_DOUBT":
        return "in_doubt"
    return "partial" if outcome == "COMPENSATION_PARTIAL" else "terminal"


def _i19(found: set[Violation], key: tuple[str, ...], row: dict, events: list[dict]) -> None:
    intents = [e for e in events if e["event_type"] == "COMPENSATION_INTENT_RECORDED"]
    if len(intents) > 1 or (row["dispatch_recorded"] == 1) != (len(intents) == 1):
        found.add(("I19", key))


def _i20(found: set[Violation], key: tuple[str, ...], row: dict, events: list[dict]) -> None:
    if row["state"] in _COMP_TERMINAL:
        evidence = row["terminal_evidence"]
        deciding = [e for e in events if e["event_type"] in ("COMPENSATION_RESPONSE_OBSERVED", "COMPENSATION_RESOLVED")]
        ok = (
            evidence in ("RESPONSE_CONFIRMED", "EXTERNALLY_RECONCILED")
            and row["resolved_at"] is not None
            and row["resolution_recorded"] == 1
            and any(e["evidence_kind"] == evidence for e in deciding)
        )
        if not ok:
            found.add(("I20", key))
    elif row["resolved_at"] is not None:
        found.add(("I20", key))


def _i21(found: set[Violation], key: tuple[str, ...], row: dict, events: list[dict]) -> None:
    plan = events[0] if events and events[0]["event_type"] == "COMPENSATION_PLANNED" else None
    values = [row[c] for c in _SNAPSHOT]
    if all(v is None for v in values):
        if row["state"] in _COMP_TERMINAL and plan is not None and plan["amount_minor"] is not None:
            found.add(("I21", key))  # a monetary outcome without its snapshot
        return
    if any(v is None for v in values) or plan is None:
        found.add(("I21", key))
        return
    if (
        row["reversed_amount_minor"] + row["remaining_amount_minor"] != row["target_amount_minor"]
        or row["target_amount_minor"] != plan["amount_minor"]
        or row["currency_code"] != plan["currency_code"]
    ):
        found.add(("I21", key))


def _i22(conn: sqlite3.Connection, found: set[Violation], key: tuple[str, ...], row: dict, events: list[dict]) -> None:
    adjustments = conn.execute(
        "SELECT adjustment_amount_minor, cumulative_reversed_minor FROM compensation_adjustments "
        "WHERE compensation_id = ? ORDER BY adjustment_id",
        key,
    ).fetchall()
    adjusted = [e for e in events if e["event_type"] == "COMPENSATION_ADJUSTED"]
    if [a[0] for a in adjustments] != [e["amount_minor"] for e in adjusted]:
        found.add(("I22", key))
    if any(e["evidence_kind"] not in _EVIDENCE for e in adjusted):
        found.add(("I22", key))
    if adjustments and row["state"] != "COMPENSATION_PARTIAL":
        found.add(("I22", key))
    if adjustments and (row["target_amount_minor"] is None or adjustments[-1][1] > row["target_amount_minor"]):
        found.add(("I22", key))


def _i23(conn: sqlite3.Connection, found: set[Violation], key: tuple[str, ...], row: dict, events: list[dict]) -> None:
    resolutions = conn.execute(
        "SELECT decision, evidence FROM operator_resolutions WHERE compensation_id = ? ORDER BY resolution_id", key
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
                found.add(("I23", key))
    if len(resolutions) != len(resolved):
        found.add(("I23", key))
        return
    for (decision, evidence), event in zip(resolutions, resolved, strict=True):
        unknown_without_evidence = (decision == "COMP_ACCEPTED_UNKNOWN") == (evidence is None)
        bad_evidence = evidence is not None and evidence not in _EVIDENCE
        if decision not in _COMP_DECISIONS or not unknown_without_evidence or bad_evidence:
            found.add(("I23", key))
        if event["evidence_kind"] != evidence:
            found.add(("I23", key))
