"""The benchmark upstream (docs/PHASE_4_SPEC.md section 7, UD-32).

It runs ``tests/support/fake_upstream.py`` unchanged and taps what that process writes to stdout. Before each tool
response leaves the process, a ``responded`` receipt (id and the sha256 of the canonical ``result``) is appended and
fsynced to the same receipt file, in the same format as the fake's own lines. That is the evidence the benchmark
needs that the upstream really produced a response. The tap also injects hostile frames, selected by environment:

- ``REWIND_CHAOS_MODE``: ``garbage-line``, ``unknown-id``, ``duplicate-response`` or ``bad-id-type``.
- ``REWIND_CHAOS_AT``: the 1-based number of the tool response that is made hostile (default 1).

A hostile frame is recorded as a ``hostile`` receipt before it is written. There is no timing behaviour here:
holding a response is the fake's ``release-file`` scenario and ordering is done by the harness through conditions.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.support import fake_upstream as fake  # noqa: E402


class _Tap:
    def __init__(self, real: Any) -> None:
        self._real = real
        self._receipts = os.environ.get("REWIND_FAKE_RECEIPTS")
        self._mode = os.environ.get("REWIND_CHAOS_MODE")
        self._at = int(os.environ.get("REWIND_CHAOS_AT", "1"))
        self._responses = 0

    def write(self, data: bytes) -> int:
        out = bytearray()
        for raw in data.splitlines(keepends=True):
            out += self._frame(raw)
        self._real.write(bytes(out))
        return len(data)

    def flush(self) -> None:
        self._real.flush()

    def _hostile(self) -> bytes:
        fake._receipt(self._receipts, {"kind": "hostile", "mode": self._mode, "at": self._responses})
        if self._mode == "garbage-line":
            return b"not-json\n"
        if self._mode == "unknown-id":
            frame = {"jsonrpc": "2.0", "id": "chaos-unknown", "result": {"content": [], "isError": False}}
        elif self._mode == "bad-id-type":
            frame = {"jsonrpc": "2.0", "id": True, "result": {"content": [], "isError": False}}
        else:
            return b""
        return json.dumps(frame, separators=(",", ":")).encode() + b"\n"

    def _frame(self, raw: bytes) -> bytes:
        try:
            message = json.loads(raw)
        except json.JSONDecodeError:
            return raw
        result = message.get("result") if isinstance(message, dict) else None
        if not (isinstance(result, dict) and "content" in result and "id" in message):
            return raw
        self._responses += 1
        digest = hashlib.sha256(fake._canonical(result).encode()).hexdigest()
        fake._receipt(
            self._receipts, {"kind": "responded", "id": fake._canonical(message["id"]), "result_sha256": digest}
        )
        if self._responses != self._at or self._mode is None:
            return raw
        if self._mode == "duplicate-response":
            fake._receipt(self._receipts, {"kind": "hostile", "mode": self._mode, "at": self._responses})
            return raw + raw
        return self._hostile() + raw


class _Stdout:
    def __init__(self) -> None:
        self.buffer = _Tap(sys.stdout.buffer)

    def write(self, text: str) -> int:
        return sys.__stdout__.write(text) if sys.__stdout__ else 0

    def flush(self) -> None:
        self.buffer.flush()


def main() -> int:
    sys.stdout = _Stdout()  # type: ignore[assignment]
    return int(fake.main())


if __name__ == "__main__":
    raise SystemExit(main())
