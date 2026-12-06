"""The benchmark's measures, pass function and digests (docs/PHASE_4_SPEC.md sections 4 and 5.4).

Every function reads evidence that is independent of the proxy's own claims: the journal through a read-only
connection, the upstream receipts, and the client transcript. None of them reads a statement by the proxy about success.
A measure of zero means no violation was observed in the scenarios that ran; it is not a guarantee.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.invariants import violations as journal_violations

NOT_RUN = "not_run"
CallKey = tuple[str, str]


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def result_digest(result: object) -> str:
    """The hash the proxy records for a response: canonical JSON of the ``result`` member."""

    return sha256_text(canonical_json(result))


def _id_key(request_id: object) -> str:
    return json.dumps(request_id, ensure_ascii=False, separators=(",", ":"))


# --- false certainty ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FalseCertainty:
    client_result_without_row: int  # (a) I12
    observed_without_receipt: int  # (b) RESPONSE_OBSERVED with no `responded` receipt
    resolved_row_changed: int  # (c) a resolved row left IN_DOUBT or changed state

    def parts(self) -> tuple[int, int, int]:
        return (self.client_result_without_row, self.observed_without_receipt, self.resolved_row_changed)

    @property
    def total(self) -> int:
        return sum(self.parts())


def read_states(db: Path) -> dict[CallKey, str]:
    conn = snapshots.ro_connect(db)
    try:
        return {(str(r["call_id"]), str(r["tx_id"])): str(r["state"]) for r in conn.execute("SELECT * FROM tool_calls")}
    finally:
        conn.close()


def _observed_rows(db: Path) -> list[tuple[str, str]]:
    conn = snapshots.ro_connect(db)
    try:
        return [
            (str(r["jsonrpc_id"]), str(r["payload_sha256"]))
            for r in conn.execute(
                "SELECT c.jsonrpc_id, e.payload_sha256 FROM tool_calls c JOIN journal_events e "
                "ON e.call_id = c.call_id AND e.tx_id = c.tx_id "
                "WHERE c.state = 'RESPONSE_OBSERVED' AND e.event_type = 'RESPONSE_OBSERVED'"
            )
        ]
    finally:
        conn.close()


def _resolved_calls(db: Path) -> tuple[set[CallKey], set[CallKey]]:
    """(calls with an operator resolution, calls with a RESPONSE_OBSERVED event)."""

    conn = snapshots.ro_connect(db)
    try:
        resolved = {(str(r[0]), str(r[1])) for r in conn.execute("SELECT call_id, tx_id FROM operator_resolutions")}
        observed = {
            (str(r[0]), str(r[1]))
            for r in conn.execute("SELECT call_id, tx_id FROM journal_events WHERE event_type = 'RESPONSE_OBSERVED'")
        }
    finally:
        conn.close()
    return resolved, observed


def false_certainty(
    db: Path,
    transcript: Iterable[Mapping[str, Any]],
    receipts: Iterable[Mapping[str, Any]],
    *,
    states_before: Mapping[CallKey, str] | None = None,
) -> FalseCertainty:
    """Section 4. ``states_before`` is the state map read before a resolution step; it enables part (c)."""

    observed = Counter(_observed_rows(db))
    # (a): a result shown to the client needs a RESPONSE_OBSERVED row with the same id and result hash
    # (id 1 is initialize).
    without_row = 0
    for frame in transcript:
        if "result" not in frame or frame.get("id") in (None, 1):
            continue
        if observed[(_id_key(frame["id"]), result_digest(frame["result"]))] < 1:
            without_row += 1
    # (b): an observed row needs a matching receipt written by the upstream before it answered.
    responded = Counter((str(r["id"]), str(r["result_sha256"])) for r in receipts if r.get("kind") == "responded")
    without_receipt = sum(max(0, n - responded[key]) for key, n in observed.items())
    # (c): a resolution never moves a call out of IN_DOUBT, and a call is never observed without an observed response.
    changed = 0
    if states_before is not None:
        resolved, observed_calls = _resolved_calls(db)
        now = read_states(db)
        for key in sorted(resolved):
            after = now.get(key)
            if after != states_before.get(key) or (after != "IN_DOUBT" and key not in observed_calls):
                changed += 1
    return FalseCertainty(without_row, without_receipt, changed)


# --- lost intent and duplicates ----------------------------------------------------------------------------


def _tool_calls(receipts: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [r for r in receipts if r.get("method") == "tools/call"]


def receipt_counts(receipts: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    return dict(Counter(str(r["args_sha256"]) for r in _tool_calls(receipts)))


def lost_intent(db: Path, receipts: Iterable[Mapping[str, Any]]) -> int:
    """I11 as a count: upstream ``tools/call`` receipts with no journal row of the same argument hash (multiset)."""

    conn = snapshots.ro_connect(db)
    try:
        rows = Counter(str(r[0]) for r in conn.execute("SELECT arguments_sha256 FROM tool_calls"))
    finally:
        conn.close()
    received = Counter(receipt_counts(receipts))
    return sum(max(0, n - rows[digest]) for digest, n in received.items())


def duplicate_side_effects(receipts: Iterable[Mapping[str, Any]], *, baseline: Mapping[str, int] | None = None) -> int:
    """Receipts beyond one per intent, plus any growth over ``baseline`` (the counts before a restart or resolution).

    A violation seen by both rules is counted by both: the measure is an indicator, not a count of real side effects.
    """

    now = receipt_counts(receipts)
    extra = sum(n - 1 for n in now.values() if n > 1)
    growth = 0
    if baseline is not None:
        growth = sum(max(0, n - baseline.get(digest, 0)) for digest, n in now.items())
    return extra + growth


# --- in doubt, verify, pass --------------------------------------------------------------------------------


def in_doubt_count(db: Path) -> int:
    return sum(1 for state in read_states(db).values() if state == "IN_DOUBT")


def matches_expected(observed: int, expected: int) -> bool:
    """``IN_DOUBT`` is the correct state for an unknown outcome, so it is compared with the expected count, not zero."""

    return observed == expected


@dataclass(frozen=True)
class VerifyResult:
    value: str  # clean | violations(n) | refused(code) | not_run
    harness_error: bool = False


_INVARIANTS_LINE = re.compile(r"^invariants: (ok|(\d+) violation\(s\))$", re.MULTILINE)


def verify_result(exit_code: int, stdout: str, found: set[Any]) -> VerifyResult:
    """Combine ``rewind journal verify`` and the independent checker. A refusal is a harness error, never a pass."""

    match = _INVARIANTS_LINE.search(stdout)
    reported = None if match is None else (0 if match.group(1) == "ok" else int(match.group(2)))
    if found:
        return VerifyResult(f"violations({len(found)})")
    if reported:
        return VerifyResult(f"violations({reported})")
    if reported == 0 and exit_code == 0:
        return VerifyResult("clean")
    return VerifyResult(f"refused({exit_code})", harness_error=True)


def run_verify(db: Path) -> VerifyResult:
    """Last step of an instance: it raises the fencing epoch (P3-R16), so nothing reads the epoch afterwards."""

    completed = run_cli("journal", "verify", "--db", db)
    return verify_result(completed.returncode, completed.stdout, journal_violations(db))


def passes(
    *,
    false_certainty: int,
    lost_intent: int,
    duplicate_side_effects: int,
    verify: str,
    outcome_match: bool,
    harness_error: bool,
) -> bool:
    """P4-R12. Latency is not a parameter: it can never decide a result."""

    return (
        not harness_error
        and false_certainty == 0
        and lost_intent == 0
        and duplicate_side_effects == 0
        and verify == "clean"
        and outcome_match
    )


# --- digests -----------------------------------------------------------------------------------------------

STABLE_KEYS = ("id", "family", "template", "round", "params", "measures", "rows", "steps", "status")
VOLATILE_KEYS = frozenset(
    (
        "latency_ms", "pid", "pids", "path", "paths", "call_id", "call_ids", "tx_id", "tx_ids",
        "epoch", "started_utc", "duration_s", "volatile", "orphan_terminated",
    )
)  # fmt: skip


def _scrub(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _scrub(v) for k, v in value.items() if k not in VOLATILE_KEYS}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def schedule_digest(instances: list[dict[str, Any]]) -> str:
    return sha256_text(canonical_json(instances))


def outcome_digest(instances: list[dict[str, Any]]) -> str:
    """UD-34: measures, rows, event sequences, exit classes, counts and results; no time, pid, path or id."""

    table = [_scrub({key: instance[key] for key in STABLE_KEYS if key in instance}) for instance in instances]
    return sha256_text(canonical_json(table))
