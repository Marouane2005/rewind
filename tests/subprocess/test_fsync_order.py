"""P2-50 (Linux): the journal is flushed before a request leaves and before a result is delivered (I11, P2-R22).

H6 here is an LD_PRELOAD tracer (tests/support/syscall_trace.py) instead of strace, which is not installed. It
shows the order in which the proxy process issues its calls. It does not show that the device persisted anything.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.support import syscall_trace
from tests.support.crash import tool_call
from tests.support.proc import handshake, start_proxy
from tests.support.syscall_trace import Event

pytestmark = pytest.mark.skipif(
    not syscall_trace.tracer_available(), reason="P2-50 needs Linux and a C compiler for the H6 tracer"
)

CALLS = [101, 102, 103, 104, 105]


def _frame(event: Event) -> dict[str, object] | None:
    if not event.path.startswith("pipe:") or event.length != len(event.data):
        return None
    try:
        decoded = json.loads(event.data)
    except ValueError:
        return None
    return decoded if isinstance(decoded, dict) else None


def _last_wal_write_is_synced(events: list[Event], before: int) -> int:
    """Index of the last WAL write before ``before``; assert an fsync/fdatasync on the WAL follows it."""

    writes = [i for i in range(before) if events[i].is_wal and events[i].op == "write"]
    assert writes, "no WAL write precedes the pipe write"
    last = writes[-1]
    assert any(events[i].is_wal and events[i].op == "fsync" for i in range(last + 1, before)), (
        "the WAL was not flushed between its last write and the pipe write"
    )
    return last


def test_p2_50_wal_is_flushed_before_forwarding_and_before_delivery(tmp_path: Path) -> None:
    trace = tmp_path / "trace.log"
    library = syscall_trace.build(tmp_path)
    proc = start_proxy(
        tmp_path / "journal.sqlite",
        env_extra={"LD_PRELOAD": str(library), "REWIND_SYSCALL_TRACE": str(trace)},
    )
    try:
        handshake(proc)
        for request_id in CALLS:
            tool_call(proc, request_id)
            reply = proc.read_json(timeout=10)
            assert reply["id"] == request_id and "result" in reply
        proc.close_stdin()
        assert proc.wait(timeout=10) == 0
    finally:
        proc.stop()

    everything = syscall_trace.parse(trace)
    wal_pids = {event.pid for event in everything if event.is_wal and event.op == "write"}
    assert len(wal_pids) == 1, "exactly one process (the proxy) writes the journal"
    (proxy_pid,) = wal_pids
    events = [event for event in everything if event.pid == proxy_pid]

    for request_id in CALLS:
        requests = [
            i
            for i, event in enumerate(events)
            if (frame := _frame(event)) and frame.get("method") == "tools/call" and frame.get("id") == request_id
        ]
        results = [
            i
            for i, event in enumerate(events)
            if (frame := _frame(event)) and "result" in frame and frame.get("id") == request_id
        ]
        assert len(requests) == 1 and len(results) == 1, f"call {request_id}: one request write, one result write"
        request_at, result_at = requests[0], results[0]
        assert request_at < result_at

        # Forwarding: the intent (C1) is in the WAL and flushed before the request is written upstream.
        _last_wal_write_is_synced(events, request_at)
        # Delivery: C2 and C3 wrote after the request left, and the last of them is flushed before stdout.
        last_before_result = _last_wal_write_is_synced(events, result_at)
        assert last_before_result > request_at
