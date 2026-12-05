"""Drive ``rewind proxy`` in front of ``echo_server.py`` and print the journal.

    python examples/demo_client.py [--db PATH]

The script starts the proxy as a subprocess, performs the MCP handshake,
lists tools, makes one allowed call and one call the contract rejects, closes
stdin, and then prints the journal rows the proxy recorded. Everything runs
locally; no network access is needed.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import IO, Any

HERE = Path(__file__).resolve().parent
CONTRACT = HERE / "contracts" / "echo.yaml"
SERVER = HERE / "echo_server.py"
PROTOCOL_VERSION = "2025-11-25"


def send(stdin: IO[bytes], message: dict[str, Any]) -> None:
    print(f">>> {json.dumps(message)}")
    stdin.write(json.dumps(message).encode("utf-8") + b"\n")
    stdin.flush()


def receive(stdout: IO[bytes]) -> dict[str, Any]:
    line = stdout.readline()
    if not line:
        raise SystemExit("proxy closed stdout before replying")
    reply = json.loads(line)
    print(f"<<< {json.dumps(reply)}")
    return reply


def run(db: Path) -> int:
    command = [
        sys.executable,
        "-m",
        "rewind",
        "proxy",
        "--db",
        str(db),
        "--contract",
        str(CONTRACT),
        "--upstream",
        sys.executable,
        str(SERVER),
    ]
    proxy = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    assert proxy.stdin is not None
    assert proxy.stdout is not None
    send(
        proxy.stdin,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "rewind-demo", "version": "0.1.0"},
            },
        },
    )
    receive(proxy.stdout)
    send(proxy.stdin, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    send(proxy.stdin, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    receive(proxy.stdout)
    send(
        proxy.stdin,
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "hi"}}},
    )
    receive(proxy.stdout)
    # The contract forbids extra properties, so this call never reaches the server.
    send(
        proxy.stdin,
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "echo", "arguments": {"txt": "x"}}},
    )
    receive(proxy.stdout)
    proxy.stdin.close()
    code = proxy.wait(timeout=10)
    print(f"proxy exited with {code}")

    with sqlite3.connect(db) as conn:
        print("\ntool_calls:")
        for row in conn.execute("SELECT jsonrpc_id, tool_name, state, business_key_trust FROM tool_calls"):
            print(f"  id={row[0]} tool={row[1]} state={row[2]} trust={row[3]}")
        print("journal_events:")
        for row in conn.execute("SELECT seq, event_type, evidence_kind FROM journal_events ORDER BY event_id"):
            print(f"  seq={row[0]} {row[1]} evidence={row[2]}")
    return code


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, help="journal path (default: a temporary directory)")
    options = parser.parse_args()
    if options.db is not None:
        return run(options.db)
    # A temporary directory under the working tree, so it sits on the same
    # (allowlisted) filesystem as the checkout rather than a possible tmpfs /tmp.
    with tempfile.TemporaryDirectory(prefix=".rewind-demo-", dir=Path.cwd()) as scratch:
        return run(Path(scratch) / "rewind.sqlite")


if __name__ == "__main__":
    raise SystemExit(main())
