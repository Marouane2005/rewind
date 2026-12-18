"""Controllable MCP stdio peer for subprocess tests.

This process speaks newline-delimited JSON-RPC revision 2025-11-25. It is not
an upstream people should deploy.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import TextIO

PROTOCOL = "2025-11-25"

# H14: behaviours of the compensating tool. REWIND_FAKE_COMP_MODE selects one for tools/call of
# REWIND_FAKE_COMP_TOOL (default cancel_order); REWIND_FAKE_COMP_RESULT is the JSON result object to send.
#   reply    send the result (default result: status "cancelled")      error    send a JSON-RPC error
#   silent   never reply                                               exit     exit while the call is pending
#   garbage  send a line that is not JSON, then nothing                 late     reply only after stdin closes
#   deep     send a reply whose result nests 100000 arrays deep (valid JSON, about 200 KB, under the frame limit)
# REWIND_FAKE_EXTRA_TOOLS lists extra tool names for tools/list; REWIND_FAKE_INIT_FAIL makes initialize fail.
DEFAULT_COMP_RESULT = {
    "content": [{"type": "text", "text": "ok"}],
    "isError": False,
    "structuredContent": {"status": "cancelled", "order_id": "o-1"},
}


def _canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _receipt(path: str | None, entry: dict[str, object]) -> None:
    """H2: append one line and fsync before the message is acted on (REWIND_FAKE_RECEIPTS)."""

    if not path:
        return
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, (json.dumps(entry, sort_keys=True) + "\n").encode())
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _log_receipt(path: str | None, line: bytes, message: object) -> None:
    if not isinstance(message, dict):
        _receipt(path, {"kind": "invalid", "bytes": len(line)})
        return
    method = message.get("method")
    entry: dict[str, object] = {"kind": "request" if "method" in message and "id" in message else "notification"}
    if "method" not in message:
        entry["kind"] = "response"
    if method is not None:
        entry["method"] = method
    if "id" in message:
        entry["id"] = _canonical(message["id"])
    if method == "tools/call":
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        entry["tool"] = params.get("name")
        entry["args_sha256"] = hashlib.sha256(_canonical(params.get("arguments")).encode()).hexdigest()
        entry["has_rewind_meta"] = "_rewind" in params or "_rewind" in (params.get("arguments") or {})
        entry["params_keys"] = sorted(params)
    _receipt(path, entry)


def _tool_name(message: dict[str, object]) -> object:
    params = message.get("params")
    return params.get("name") if isinstance(params, dict) else None


def main() -> int:
    scenario = os.environ.get("REWIND_FAKE_SCENARIO", "echo")
    receipts = os.environ.get("REWIND_FAKE_RECEIPTS")
    _receipt(receipts, {"kind": "started", "pid": os.getpid()})
    if scenario == "exit-idle":
        return 0
    log_path = os.environ.get("REWIND_FAKE_LOG")
    max_frame = int(os.environ.get("REWIND_FAKE_MAX", "1024"))
    calls: list[object] = []
    tool_names = ["echo", *filter(None, os.environ.get("REWIND_FAKE_EXTRA_TOOLS", "").split(","))]

    log_handle: TextIO | None = None

    def log(message: str) -> None:
        nonlocal log_handle
        if not log_path:
            return
        if log_handle is None:
            log_handle = open(log_path, "a", encoding="utf-8")  # noqa: SIM115 - open for the process lifetime
        log_handle.write(message + "\n")
        log_handle.flush()

    write_lock = threading.Lock()

    def write(message: dict[str, object]) -> None:
        with write_lock:
            sys.stdout.buffer.write(json.dumps(message, separators=(",", ":")).encode() + b"\n")
            sys.stdout.buffer.flush()

    release = os.environ.get("REWIND_FAKE_RELEASE")
    held: list[object] = []
    comp_tool = os.environ.get("REWIND_FAKE_COMP_TOOL", "cancel_order")
    comp_mode = os.environ.get("REWIND_FAKE_COMP_MODE")
    comp_result = json.loads(os.environ.get("REWIND_FAKE_COMP_RESULT", json.dumps(DEFAULT_COMP_RESULT)))
    late_replies: list[object] = []

    if scenario == "release-file":
        # tools/call replies wait for REWIND_FAKE_RELEASE to exist; stdin keeps being read meanwhile.
        def releaser() -> None:
            while not (release and Path(release).exists()):
                time.sleep(0.01)
            while True:
                if held:
                    write(
                        {
                            "jsonrpc": "2.0",
                            "id": held.pop(0),
                            "result": {"content": [{"type": "text", "text": "ok"}], "isError": False},
                        }
                    )
                else:
                    time.sleep(0.01)

        threading.Thread(target=releaser, daemon=True).start()

    if scenario == "ignore-sigterm":

        def on_term(_signum: int, _frame: object) -> None:
            log("GOT-SIGTERM")

        signal.signal(signal.SIGTERM, on_term)
        log("IGNORING-SIGTERM")

    while True:
        line = sys.stdin.buffer.readline()
        if line == b"":
            for pending_id in late_replies:
                _receipt(receipts, {"kind": "late-reply-written"})
                write({"jsonrpc": "2.0", "id": pending_id, "result": comp_result})
            if scenario == "hold-open":
                time.sleep(30)
            if scenario == "ignore-sigterm":
                while True:
                    signal.pause()
            return 0
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            _receipt(receipts, {"kind": "invalid", "bytes": len(line)})
            log("BAD")
            continue
        _log_receipt(receipts, line, message)
        method = message.get("method")
        request_id = message.get("id", None)
        if "method" in message:
            log(f"RECV {json.dumps(request_id)} {method}")
        else:
            log(f"RESP {json.dumps(request_id)}")
        if method == "initialize" and os.environ.get("REWIND_FAKE_INIT_FAIL"):
            write({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32603, "message": "init refused"}})
            continue
        if method == "initialize":
            write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": PROTOCOL,
                        "capabilities": {"tools": {"listChanged": True}},
                        "serverInfo": {
                            "name": os.environ.get("REWIND_SENTINEL", "fake"),
                            "version": "0",
                        },
                        "instructions": "parent" if "REWIND_PARENT_ONLY" in os.environ else "no-parent",
                    },
                }
            )
            if scenario == "exit-after-init":
                return 0
            continue
        if method == "notifications/initialized":
            if scenario == "server-ping":
                write({"jsonrpc": "2.0", "id": "srv-7", "method": "ping"})
            continue
        if method == "tools/list":
            write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"tools": [{"name": name, "inputSchema": {"type": "object"}} for name in tool_names]},
                }
            )
            continue
        if method == "tools/call" and comp_mode and _tool_name(message) == comp_tool:
            if comp_mode == "reply":
                write({"jsonrpc": "2.0", "id": request_id, "result": comp_result})
            elif comp_mode == "error":
                write({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32000, "message": "refused"}})
            elif comp_mode == "exit":
                return 0
            elif comp_mode == "garbage":
                with write_lock:
                    sys.stdout.buffer.write(b"this is not json{\n")
                    sys.stdout.buffer.flush()
            elif comp_mode == "deep":
                head = b'{"jsonrpc": "2.0", "id": ' + json.dumps(request_id).encode() + b', "result": '
                with write_lock:
                    sys.stdout.buffer.write(head + b"[" * 100000 + b"]" * 100000 + b"}\n")
                    sys.stdout.buffer.flush()
            elif comp_mode == "late":
                late_replies.append(request_id)
            continue
        if method == "tools/call":
            if scenario == "exit-with-pending":
                return 0
            if scenario == "upstream-oversize":
                calls.append(request_id)
                if len(calls) >= 2:
                    first = json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": calls[0],
                            "result": {"content": [], "isError": False},
                        },
                        separators=(",", ":"),
                    ).encode()
                    trailing = json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": calls[1],
                            "result": {"content": [], "isError": False},
                        },
                        separators=(",", ":"),
                    ).encode()
                    blob = b"".join(
                        (
                            first + b"\n",
                            b"x" * (max_frame + 1) + b"\n",
                            trailing + b"\n",
                            b"trailing-garbage\n",
                        )
                    )
                    sys.stdout.buffer.write(blob)
                    sys.stdout.buffer.flush()
                    time.sleep(30)
                continue
            if scenario in {"hold-call", "hold-open"}:
                continue
            if scenario == "release-file":
                held.append(request_id)
                continue
            write(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"content": [{"type": "text", "text": "ok"}], "isError": False},
                }
            )
            continue
        if method == "ping":
            write({"jsonrpc": "2.0", "id": request_id, "result": {}})
            continue
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
