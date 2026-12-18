"""Journal outcomes for tool calls driven through an in-memory proxy session.

These cover what the journal records when a call completes, fails upstream,
is cancelled, or loses its upstream. No subprocess or network is involved.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from rewind.contracts.loader import load_contract
from rewind.journal.store import Journal
from rewind.proxy.session import ProxyConfig, ProxySession, SessionIO

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "contracts"
Scenario = Callable[[ProxySession, "MemoryIO", Journal], Awaitable[None]]


class MemoryIO:
    def __init__(self) -> None:
        self.downstream: list[dict[str, Any]] = []
        self.upstream: list[dict[str, Any]] = []
        self.upstream_ok = True
        self.closed = False

    async def send_downstream(self, message: dict[str, Any]) -> bool:
        self.downstream.append(message)
        return True

    async def send_upstream(self, message: dict[str, Any]) -> bool:
        if not self.upstream_ok:
            return False
        self.upstream.append(message)
        return True

    async def close_upstream_stdin(self) -> None:
        self.closed = True


def _frame(message: Any) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode()


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def _run(
    tmp_path: Path, scenario: Scenario, *, contract: str = "echo.yaml", tools: tuple[str, ...] = ("echo",)
) -> None:
    async def main() -> None:
        journal = Journal.open(tmp_path / "journal.sqlite")
        io = MemoryIO()
        session = ProxySession(
            config=ProxyConfig(shutdown_grace_ms=50, discovery_timeout_ms=500),
            journal=journal,
            contract=load_contract(EXAMPLES / contract),
            io=SessionIO(io.send_downstream, io.send_upstream, io.close_upstream_stdin),
        )
        try:
            await session.start()
            session.upstream_initialize_succeeded = True
            session.client_initialized_received = True
            session.discovery.tools = {name: {"name": name} for name in tools}
            session.discovery.state = "VALID"
            await scenario(session, io, journal)
        finally:
            journal.close()

    asyncio.run(main())


def _call(request_id: Any, name: str = "echo", arguments: Any = None, **params: Any) -> bytes:
    body: dict[str, Any] = {"name": name, "arguments": {"text": "hi"} if arguments is None else arguments}
    body.update(params)
    return _frame({"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": body})


def _rows(journal: Journal) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in journal.connection.execute("SELECT jsonrpc_id, state FROM tool_calls")]


def _events(journal: Journal) -> list[tuple[str, str | None]]:
    return [
        (str(row[0]), row[1])
        for row in journal.connection.execute("SELECT event_type, evidence_kind FROM journal_events ORDER BY event_id")
    ]


def test_successful_call_records_intent_forward_and_response(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(5))
        assert io.upstream[-1]["params"] == {"name": "echo", "arguments": {"text": "hi"}}
        assert _rows(journal) == [("5", "FORWARDED")]
        result = {"content": [{"type": "text", "text": "hi"}], "isError": False}
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": 5, "result": result}))
        assert io.downstream[-1] == {"jsonrpc": "2.0", "id": 5, "result": result}
        assert _rows(journal) == [("5", "RESPONSE_OBSERVED")]
        assert _events(journal) == [
            ("INTENT_RECORDED", None),
            ("FORWARDED", None),
            ("RESPONSE_OBSERVED", "RESPONSE_CONFIRMED"),
        ]
        stored = journal.connection.execute(
            "SELECT payload_sha256 FROM journal_events WHERE event_type = 'RESPONSE_OBSERVED'"
        ).fetchone()[0]
        assert stored == _digest(result)
        arguments_digest = journal.connection.execute("SELECT arguments_sha256 FROM tool_calls").fetchone()[0]
        assert arguments_digest == _digest({"text": "hi"})

    _run(tmp_path, scenario)


def test_upstream_error_is_an_observed_outcome(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call("a"))
        error = {"code": -32000, "message": "boom"}
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": "a", "error": error}))
        assert io.downstream[-1]["error"] == error
        assert _rows(journal) == [('"a"', "RESPONSE_OBSERVED")]
        stored = journal.connection.execute(
            "SELECT payload_sha256 FROM journal_events WHERE event_type = 'RESPONSE_OBSERVED'"
        ).fetchone()[0]
        assert stored == _digest(error)

    _run(tmp_path, scenario)


def test_upstream_exit_with_pending_call_leaves_in_doubt(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(1))
        await session.handle_upstream_eof(partial=False)
        assert io.downstream[-1]["error"]["code"] == -32014
        assert io.downstream[-1]["error"]["data"]["rewind_code"] == "UPSTREAM_TERMINATED"
        assert _rows(journal) == [("1", "IN_DOUBT")]
        assert _events(journal)[-1] == ("TRANSPORT_LOST", "TRANSPORT_LOST")
        assert session.exit_code == 1

    _run(tmp_path, scenario)


def test_upstream_write_failure_leaves_in_doubt_without_forwarding(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        io.upstream_ok = False
        await session.handle_downstream_frame(_call(2))
        assert io.upstream == []
        assert _rows(journal) == [("2", "IN_DOUBT")]
        assert ("FORWARDED", None) not in _events(journal)
        assert io.downstream[-1]["error"]["code"] == -32014
        assert session.exit_code == 1

    _run(tmp_path, scenario)


def test_grace_expiry_after_client_eof_leaves_in_doubt(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(3))
        await session.handle_downstream_eof(partial=False)
        assert io.closed
        assert io.downstream[-1]["error"]["code"] == -32014
        assert _rows(journal) == [("3", "IN_DOUBT")]
        assert session.exit_code == 1

    _run(tmp_path, scenario)


def test_cancellation_is_forwarded_and_recorded(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(4))
        cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 4}}
        await session.handle_downstream_frame(_frame(cancel))
        assert io.upstream[-1] == cancel
        assert _rows(journal) == [("4", "CANCEL_REQUESTED")]
        # A late response after a cancel is not recorded as a completion: the
        # client is told the outcome was seen but not durably recorded.
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": 4, "result": {"content": []}}))
        assert io.downstream[-1]["error"]["data"]["rewind_code"] == "EVIDENCE_NOT_RECORDED"
        assert _rows(journal) == [("4", "IN_DOUBT")]
        assert ("RESPONSE_OBSERVED", "RESPONSE_CONFIRMED") not in _events(journal)

    _run(tmp_path, scenario)


def test_cancellation_for_unknown_request_is_only_forwarded(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        cancel = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 99}}
        await session.handle_downstream_frame(_frame(cancel))
        assert io.upstream[-1] == cancel
        assert _rows(journal) == []

    _run(tmp_path, scenario)


def test_client_key_and_parent_call_are_recorded_and_stripped(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(
            _call(1, "send_notice", {"message": "hello"}, _rewind={"business_op_key": "op-7"})
        )
        assert "_rewind" not in io.upstream[-1]["params"]
        parent = journal.connection.execute("SELECT call_id FROM tool_calls").fetchone()[0]
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": 1, "result": {"content": []}}))
        await session.handle_downstream_frame(
            _call(
                2,
                "send_notice",
                {"message": "again"},
                _rewind={"business_op_key": "op-8", "parent_call_id": parent},
            )
        )
        rows = journal.connection.execute(
            "SELECT business_key, business_key_trust, parent_call_id FROM tool_calls ORDER BY created_at, rowid"
        ).fetchall()
        assert rows[0] == ("local/example-notices/send_notice/op-7", "CLIENT_SUPPLIED_KEY", None)
        assert rows[1] == ("local/example-notices/send_notice/op-8", "CLIENT_SUPPLIED_KEY", parent)

    _run(tmp_path, scenario, contract="send_notice.yaml", tools=("send_notice",))


def test_unknown_parent_call_is_rejected_before_forwarding(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(
            _call(1, "send_notice", {"message": "x"}, _rewind={"business_op_key": "k", "parent_call_id": "nope"})
        )
        assert io.upstream == []
        assert io.downstream[-1]["error"]["code"] == -32010
        assert _rows(journal) == []

    _run(tmp_path, scenario, contract="send_notice.yaml", tools=("send_notice",))


def test_rejections_never_reach_the_upstream_or_journal(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        cases = [
            (_call(1, arguments={"text": 5}), -32010, "CONTRACT_FAILED"),
            (_call(2, arguments={"_rewind": {}}), -32602, "INVALID_PARAMS"),
            (_call(3, arguments=["not", "an", "object"]), -32602, "INVALID_PARAMS"),
            (_call(4, _rewind={"business_op_key": "k"}), -32010, "CONTRACT_FAILED"),
            (_call(5, _rewind={"surprise": 1}), -32010, "CONTRACT_FAILED"),
            (_call(6, name="undeclared"), -32012, "UNDECLARED_TOOL"),
            (_frame({"jsonrpc": "2.0", "id": 7, "method": "tools/call"}), -32602, "INVALID_PARAMS"),
        ]
        for frame, code, rewind_code in cases:
            await session.handle_downstream_frame(frame)
            error = io.downstream[-1]["error"]
            assert (error["code"], error["data"]["rewind_code"]) == (code, rewind_code), frame
        assert io.upstream == []
        assert _rows(journal) == []

    _run(tmp_path, scenario)


def test_contract_tool_missing_from_discovery_is_undeclared(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(1))
        assert io.downstream[-1]["error"]["code"] == -32012
        assert io.upstream == []
        assert _rows(journal) == []

    _run(tmp_path, scenario, tools=("something_else",))


def test_client_protocol_errors(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(b"{not json")
        assert io.downstream[-1]["error"]["code"] == -32700
        assert io.downstream[-1]["id"] is None
        await session.handle_downstream_frame(b"\xff\xfe")
        assert io.downstream[-1]["error"]["code"] == -32700
        await session.handle_downstream_frame(_frame({"jsonrpc": "1.0", "id": 9, "method": "ping"}))
        assert io.downstream[-1]["error"]["code"] == -32600
        assert io.downstream[-1]["id"] == 9
        await session.handle_downstream_frame(_frame({"jsonrpc": "2.0", "id": True, "method": "ping"}))
        assert io.downstream[-1]["error"]["code"] == -32600
        assert io.downstream[-1]["id"] is None
        await session.handle_downstream_frame(_frame({"jsonrpc": "2.0", "id": 10, "method": "ping"}))
        assert io.upstream[-1]["id"] == 10
        await session.handle_downstream_frame(_frame({"jsonrpc": "2.0", "id": 10, "method": "ping"}))
        assert io.downstream[-1]["error"]["code"] == -32600  # duplicate id
        assert sum(1 for item in io.upstream if item.get("id") == 10) == 1

    _run(tmp_path, scenario)


def test_upstream_protocol_violations_fail_pending_calls(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(1))
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": 777, "result": {}}))
        assert io.downstream[-1]["error"]["code"] == -32013
        assert io.downstream[-1]["id"] == 1
        assert _rows(journal) == [("1", "IN_DOUBT")]
        assert session.exit_code == 1
        # Once fatal, later frames are ignored.
        before = len(io.downstream)
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": 1, "result": {}}))
        assert len(io.downstream) == before

    _run(tmp_path, scenario)


def test_list_changed_invalidates_discovery_and_is_forwarded(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        note = {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
        await session.handle_upstream_frame(_frame(note))
        assert io.downstream[-1] == note
        assert session.discovery.state == "STALE"

    _run(tmp_path, scenario)


def test_server_request_round_trip(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        request = {"jsonrpc": "2.0", "id": "srv-1", "method": "ping"}
        await session.handle_upstream_frame(_frame(request))
        assert io.downstream[-1] == request
        reply = {"jsonrpc": "2.0", "id": "srv-1", "result": {}}
        await session.handle_downstream_frame(_frame(reply))
        assert io.upstream[-1] == reply
        # A reply for an unknown server request is dropped, not forwarded.
        await session.handle_downstream_frame(_frame({"jsonrpc": "2.0", "id": "srv-2", "result": {}}))
        assert io.upstream[-1] == reply

    _run(tmp_path, scenario)


DEEP_FRAME = b"[" * 100_000 + b"]" * 100_000  # valid JSON, 200 KB, deeper than the decoder can recurse


def test_p6_03_parse_frame_classifies_a_too_deep_frame_as_parse() -> None:
    """P6-03: a frame nested deeper than the decoder can read is a parse error, never an exception."""

    from rewind.proxy.jsonrpc import parse_frame

    assert parse_frame(DEEP_FRAME) == ("parse", None)
    assert parse_frame(b'{"a":' * 50_000 + b"1" + b"}" * 50_000) == ("parse", None)


def test_p6_03_a_too_deep_downstream_frame_gets_a_parse_error_and_the_session_goes_on(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(DEEP_FRAME)
        assert io.downstream[-1]["error"]["code"] == -32700
        assert io.downstream[-1]["id"] is None
        assert io.upstream == []
        assert _rows(journal) == []
        await session.handle_downstream_frame(_call(1))
        assert io.upstream[-1]["id"] == 1
        assert _rows(journal) == [("1", "FORWARDED")]

    _run(tmp_path, scenario)


def test_p6_03_a_too_deep_upstream_frame_is_malformed_and_leaves_the_call_in_doubt(tmp_path: Path) -> None:
    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(1))
        await session.handle_upstream_frame(DEEP_FRAME)
        assert io.downstream[-1]["error"]["code"] == -32013
        assert io.downstream[-1]["id"] == 1
        assert _rows(journal) == [("1", "IN_DOUBT")]
        assert session.exit_code == 1
        assert sum(1 for item in io.upstream if item.get("id") == 1) == 1  # never re-sent

    _run(tmp_path, scenario)


def _deep_list(depth: int) -> list[Any]:
    value: list[Any] = []
    for _ in range(depth):
        value = [value]
    return value


def test_p6_13_encode_frame_returns_none_for_a_message_too_deep_to_encode() -> None:
    """P6-13: a message nested deeper than the encoder can recurse is unencodable, never an exception."""

    from rewind.proxy.framing import encode_frame

    assert encode_frame({"jsonrpc": "2.0", "id": 1, "result": _deep_list(200_000)}, 1 << 30) is None


def _hash_fails_on(marker: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Python 3.11 can decode a frame the encoder then cannot re-encode one stack frame deeper; simulate that."""

    import rewind.proxy.session as session_module

    real = session_module._sha256

    def fake(value: Any) -> str:
        if marker in json.dumps(value):
            raise RecursionError("maximum recursion depth exceeded while encoding a JSON object")
        return real(value)

    monkeypatch.setattr(session_module, "_sha256", fake)


def test_p6_13_arguments_too_deep_to_hash_are_rejected_before_the_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hash_fails_on("too-deep", monkeypatch)

    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(1, arguments={"text": "too-deep"}))
        assert io.downstream[-1]["id"] == 1
        assert io.downstream[-1]["error"]["code"] == -32602
        assert io.upstream == []
        assert _rows(journal) == []
        await session.handle_downstream_frame(_call(2))
        assert _rows(journal) == [("2", "FORWARDED")]

    _run(tmp_path, scenario)


def test_p6_13_a_reply_too_deep_to_hash_leaves_the_call_in_doubt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _hash_fails_on("too-deep", monkeypatch)

    async def scenario(session: ProxySession, io: MemoryIO, journal: Journal) -> None:
        await session.handle_downstream_frame(_call(1))
        result = {"content": [{"type": "text", "text": "too-deep"}]}
        await session.handle_upstream_frame(_frame({"jsonrpc": "2.0", "id": 1, "result": result}))
        assert io.downstream[-1]["id"] == 1
        assert "result" not in io.downstream[-1]
        assert io.downstream[-1]["error"]["data"]["rewind_code"] == "EVIDENCE_NOT_RECORDED"
        assert _rows(journal) == [("1", "IN_DOUBT")]
        assert sum(1 for item in io.upstream if item.get("id") == 1) == 1  # never re-sent

    _run(tmp_path, scenario)
