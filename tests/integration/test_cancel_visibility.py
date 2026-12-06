"""UD-15 visibility: P3-60 and P3-61.

A response that arrives after ``CANCEL_REQUESTED`` is not recorded as evidence. The call becomes ``IN_DOUBT``
with a ``TRANSPORT_LOST`` event after the cancel, the client gets ``-32603`` / ``EVIDENCE_NOT_RECORDED``, and
``rewind journal in-doubt`` shows ``cancel_requested`` so the operator knows the outcome must be found elsewhere.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tests.integration.test_session_lifecycle import MemoryIO, _call, _events, _frame, _rows, _run
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.invariants import assert_valid

from rewind.journal.store import Journal
from rewind.proxy.session import ProxySession

CANCEL = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 4}}
RESPONSE = {"jsonrpc": "2.0", "id": 4, "result": {"content": []}}


def _event_types(db: Path) -> list[str]:
    return [str(e["event_type"]) for e in snapshots.events(db)]


def _in_doubt(db: Path) -> list[dict[str, Any]]:
    completed = run_cli("journal", "in-doubt", "--db", db, "--format", "json")
    assert completed.returncode == 0, completed.stderr
    calls: list[dict[str, Any]] = json.loads(completed.stdout)["calls"]
    return calls


def _resolve_it(db: Path, call: dict[str, Any]) -> None:
    done = run_cli(
        "journal", "resolve", call["call_id"], "--db", db, "--tx", call["tx_id"],
        "--decision", "ACCEPTED_UNKNOWN", "--note", "outcome not established",
    )  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert _in_doubt(db) == []
    assert [c["resolution_status"] for c in _all(db)] == ["ACCEPTED_UNKNOWN"]


def _all(db: Path) -> list[dict[str, Any]]:
    completed = run_cli("journal", "in-doubt", "--db", db, "--format", "json", "--include-resolved")
    calls: list[dict[str, Any]] = json.loads(completed.stdout)["calls"]
    return calls


def test_p3_60_a_response_after_a_cancel_is_withheld_and_the_cancel_is_visible(tmp_path: Path) -> None:
    seen: dict[str, Any] = {}

    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(4))
        await session.handle_downstream_frame(_frame(CANCEL))
        await session.handle_upstream_frame(_frame(RESPONSE))
        seen["downstream"] = list(io.downstream)
        seen["events"] = _events(journal)
        seen["rows"] = _rows(journal)

    _run(tmp_path, scenario)
    errors = [m for m in seen["downstream"] if m.get("id") == 4]
    assert len(errors) == 1 and "result" not in errors[0]  # the upstream result is never relayed
    assert errors[0]["error"]["code"] == -32603
    assert errors[0]["error"]["data"]["rewind_code"] == "EVIDENCE_NOT_RECORDED"
    assert seen["rows"] == [("4", "IN_DOUBT")]
    assert [e[0] for e in seen["events"]] == ["INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED", "TRANSPORT_LOST"]
    assert "RESPONSE_OBSERVED" not in [e[0] for e in seen["events"]]

    db = tmp_path / "journal.sqlite"
    (call,) = _in_doubt(db)
    assert call["cancel_requested"] is True
    assert call["last_event"]["event_type"] == "TRANSPORT_LOST"
    text = run_cli("journal", "in-doubt", "--db", db).stdout
    assert "cancel_requested: true" in text
    _resolve_it(db, call)  # resolve works on it
    assert _event_types(db)[-1] == "OPERATOR_RESOLVED"
    assert_valid(db)


def test_p3_61_a_cancel_that_commits_before_the_dispatch_is_recorded(tmp_path: Path) -> None:
    """The cancel lands while the request is being handed to the upstream, after the intent write.

    Only the journal and the client outcome are asserted. Whether the request reached the upstream is not
    assumed here; ``io.upstream`` is read and reported by the test, not relied on.
    """

    seen: dict[str, Any] = {}

    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        original = io.send_upstream

        async def send_with_cancel(message: dict[str, Any]) -> bool:
            if message.get("method") == "tools/call":
                await session.handle_downstream_frame(_frame(CANCEL))  # commits between intent and dispatch
            return await original(message)

        session._send_up = send_with_cancel  # type: ignore[method-assign]
        await session.handle_downstream_frame(_call(4))
        await session.handle_upstream_frame(_frame(RESPONSE))
        seen["downstream"] = list(io.downstream)
        seen["events"] = [e[0] for e in _events(journal)]
        seen["rows"] = _rows(journal)

    _run(tmp_path, scenario)
    assert seen["rows"] == [("4", "IN_DOUBT")]
    assert seen["events"][0] == "INTENT_RECORDED"
    assert "CANCEL_REQUESTED" in seen["events"] and seen["events"][-1] == "TRANSPORT_LOST"
    assert "RESPONSE_OBSERVED" not in seen["events"]
    errors = [m for m in seen["downstream"] if m.get("id") == 4]
    assert errors and all("result" not in m for m in errors)
    assert errors[-1]["error"]["data"]["rewind_code"] == "EVIDENCE_NOT_RECORDED"
    db = tmp_path / "journal.sqlite"
    (call,) = _in_doubt(db)
    assert call["cancel_requested"] is True
    _resolve_it(db, call)
