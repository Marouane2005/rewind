from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from rewind.proxy.framing import FrameDecoder, encode_frame, write_frame_unlocked
from rewind.proxy.jsonrpc import canonical_id, error_message, parse_frame, reserved_request_id, valid_request_id
from rewind.reporting import render_report


@pytest.mark.parametrize(
    ("payload", "kind"),
    [
        (b'{"jsonrpc":"2.0","id":1,"method":"ping"}', "request"),
        (b'{"jsonrpc":"2.0","method":"notifications/initialized"}', "notification"),
        (b'{"jsonrpc":"2.0","id":1,"result":{}}', "response"),
        (b'{"jsonrpc":"2.0","id":1,"error":{"code":1,"message":"x"}}', "response"),
        (b"[]", "batch"),
        (b"{bad", "parse"),
        (b"\xc3\x28", "parse"),
        (b'{"jsonrpc":"2.0","id":1,"method":"m","params":{"x":NaN}}', "parse"),
        (b'{"jsonrpc":"2.0","id":1,"result":Infinity}', "parse"),
        (b'{"jsonrpc":"2.0","id":-Infinity,"method":"m"}', "parse"),
        (b'"text"', "invalid"),
        (b'{"id":1,"method":"ping"}', "invalid"),
        (b'{"jsonrpc":"2.0","id":1,"method":5}', "invalid"),
        (b'{"jsonrpc":"2.0","id":1,"method":"m","result":{}}', "invalid"),
        (b'{"jsonrpc":"2.0","id":1,"result":{},"error":{}}', "invalid"),
        (b'{"jsonrpc":"2.0","id":1}', "invalid"),
    ],
)
def test_parse_frame_classification(payload: bytes, kind: str) -> None:
    assert parse_frame(payload)[0] == kind


def test_request_ids() -> None:
    for value in (0, -3, "x", "", 1.5):
        assert valid_request_id(value)
    for value in (None, True, False, float("nan"), float("inf"), [], {}):
        assert not valid_request_id(value)
    assert reserved_request_id("__rewind_int_abc")
    assert not reserved_request_id("rewind_int_abc")
    assert not reserved_request_id(5)
    # 1 and "1" are different ids.
    assert canonical_id(1) != canonical_id("1")


def test_error_message_shape() -> None:
    message = error_message(3, -32010, "Contract validation failed", rewind_code="CONTRACT_FAILED", category="C")
    assert message == {
        "jsonrpc": "2.0",
        "id": 3,
        "error": {
            "code": -32010,
            "message": "Contract validation failed",
            "data": {"rewind_code": "CONTRACT_FAILED", "category": "C"},
        },
    }
    extra = error_message(None, -32600, "x", rewind_code="R", category="C", extra={"max_frame_bytes": 9})
    assert extra["error"]["data"]["max_frame_bytes"] == 9


def test_encode_frame_limits_and_unencodable_values() -> None:
    assert encode_frame({"a": "é"}, 100) == '{"a":"é"}\n'.encode()
    assert encode_frame({"a": "x" * 10}, 5) is None
    assert encode_frame({"a": {1, 2}}, 100) is None
    assert encode_frame({"a": float("nan")}, 100) is None
    assert encode_frame({"a": float("inf")}, 100) is None


def test_decoder_rejects_bad_limit_and_ignores_input_after_halt() -> None:
    with pytest.raises(ValueError):
        FrameDecoder(0)
    decoder = FrameDecoder(4)
    assert len(decoder.feed(b"123456\n")) == 1
    assert decoder.halted
    assert decoder.feed(b"{}\n") == []
    assert decoder.finish() is None


def test_write_frame_reports_broken_streams() -> None:
    class Broken:
        def write(self, _data: bytes) -> None:
            raise BrokenPipeError

        async def drain(self) -> None:
            return None

    class Sink:
        def __init__(self) -> None:
            self.data = b""

        def write(self, data: bytes) -> None:
            self.data += data

        async def drain(self) -> None:
            return None

    sink = Sink()
    assert asyncio.run(write_frame_unlocked(sink, {"id": 1}, 100)) is True
    assert sink.data == b'{"id":1}\n'
    assert asyncio.run(write_frame_unlocked(Broken(), {"id": 1}, 100)) is False
    assert asyncio.run(write_frame_unlocked(sink, {"id": "x" * 200}, 100)) is False


REPORT: dict[str, Any] = {
    "phase": 1,
    "mcp_protocol": "2025-11-25",
    "schema_version": 1,
    "lease_epoch": 7,
    "integrity": "ok",
    "counts": {"tables": 9, "triggers": 8, "indexes": 4},
    "total_explicit_objects": 21,
    "filesystem": {"fs_type": "ext4", "system": "Linux", "machine": "x86_64"},
}


def test_render_report_formats() -> None:
    text = render_report(REPORT, "text")
    assert "lease_epoch: 7" in text
    assert "platform: Linux x86_64" in text
    assert "exactly_once: false" in text
    markdown = render_report(REPORT, "markdown")
    assert "| Filesystem | ext4 |" in markdown
    assert json.loads(render_report(REPORT, "json")) == REPORT
    without_fs = render_report({**REPORT, "filesystem": None}, "text")
    assert "filesystem: unknown" in without_fs
    with pytest.raises(ValueError, match="unsupported report format"):
        render_report(REPORT, "html")
