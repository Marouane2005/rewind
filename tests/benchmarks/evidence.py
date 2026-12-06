"""H13: hand-built wrong evidence for the benchmark's detector self-tests (P4-R10).

Nothing here runs the proxy. Journals are built through ``Journal`` or by direct SQL, receipts and transcripts are
written by hand, so a detector is shown to fire on evidence that is known to be wrong.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from rewind.journal.store import Journal

TX = "t1"


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha(value: object) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def args_sha(text: str) -> str:
    return sha({"text": text})


RESULT = {"content": [{"type": "text", "text": "ok"}], "isError": False}


def add_call(journal: Journal, rpc_id: int, text: str, *, state: str = "RESPONSE_OBSERVED") -> str:
    """One call walked through the Journal API to ``state`` (INTENT_RECORDED to RESPONSE_OBSERVED, or IN_DOUBT)."""

    call_id = f"c{rpc_id}"
    journal.record_tool_intent(
        call_id=call_id,
        tx_id=TX,
        jsonrpc_id=json.dumps(rpc_id),
        tool_name="echo",
        business_key=f"k{rpc_id}",
        business_key_trust="CALL_ID_FALLBACK",
        arguments_sha256=args_sha(text),
    )
    if state == "INTENT_RECORDED":
        return call_id
    journal.mark_tool_state(
        call_id=call_id, tx_id=TX, state="FORWARDED", event_type="FORWARDED", only_from="INTENT_RECORDED"
    )
    if state == "RESPONSE_OBSERVED":
        journal.mark_tool_state(
            call_id=call_id,
            tx_id=TX,
            state="RESPONSE_OBSERVED",
            event_type="RESPONSE_OBSERVED",
            evidence_kind="RESPONSE_CONFIRMED",
            payload_sha256=sha(RESULT),
            only_from="FORWARDED",
        )
    elif state == "IN_DOUBT":
        journal.mark_tool_state(
            call_id=call_id,
            tx_id=TX,
            state="IN_DOUBT",
            event_type="TRANSPORT_LOST",
            evidence_kind="TRANSPORT_LOST",
            only_from="FORWARDED",
        )
    return call_id


def build_journal(db: Path, calls: list[tuple[int, str, str]]) -> None:
    """``calls`` is ``(jsonrpc id, argument text, state)``; the journal is closed on return."""

    journal = Journal.open(db)
    journal.record_proxy_session(session_id="s1", tx_id=TX)
    for rpc_id, text, state in calls:
        add_call(journal, rpc_id, text, state=state)
    journal.close()


def write_receipts(path: Path, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    path.write_text("".join(json.dumps(line, sort_keys=True) + "\n" for line in lines))
    return lines


def call_receipt(rpc_id: int, text: str) -> dict[str, Any]:
    return {"kind": "request", "method": "tools/call", "id": str(rpc_id), "tool": "echo", "args_sha256": args_sha(text)}


def responded(rpc_id: int, result: object = RESULT) -> dict[str, Any]:
    return {"kind": "responded", "id": str(rpc_id), "result_sha256": sha(result)}


def result_frame(rpc_id: int, result: object = RESULT) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "result": result}


def sql(db: Path, statement: str, *params: object) -> None:
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute(statement, params)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
