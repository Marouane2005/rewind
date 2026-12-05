"""Minimal MCP stdio server with one ``echo`` tool.

It speaks newline-delimited JSON-RPC at MCP revision 2025-11-25 and matches
``examples/contracts/echo.yaml``. It uses only the standard library and is
meant for trying the proxy locally, not for deployment.

    rewind proxy --db ./rewind.sqlite \\
        --contract examples/contracts/echo.yaml \\
        --upstream python examples/echo_server.py
"""

from __future__ import annotations

import json
import sys
from typing import Any

PROTOCOL_VERSION = "2025-11-25"

ECHO_TOOL = {
    "name": "echo",
    "description": "Return the input text unchanged.",
    "inputSchema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"text": {"type": "string"}},
    },
}


def handle(message: dict[str, Any]) -> dict[str, Any] | None:
    """Return the reply for one request, or ``None`` for a notification."""

    method = message.get("method")
    if "id" not in message:
        return None
    request_id = message["id"]
    if method == "initialize":
        result: dict[str, Any] = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "rewind-example-echo", "version": "0.1.0"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [ECHO_TOOL]}
    elif method == "tools/call":
        params = message.get("params") or {}
        if params.get("name") != "echo":
            return _error(request_id, -32602, f"unknown tool: {params.get('name')!r}")
        text = (params.get("arguments") or {}).get("text", "")
        result = {"content": [{"type": "text", "text": text}], "isError": False}
    else:
        return _error(request_id, -32601, f"method not found: {method}")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def main() -> int:
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict):
            continue
        reply = handle(message)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
