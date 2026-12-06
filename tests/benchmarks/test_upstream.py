"""P4-11: the benchmark upstream shares the receipt format of H2 and writes a ``responded`` receipt first."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from benchmarks.chaos import metrics, upstream

from tests.support.crash import Receipts

SCRIPT = Path(upstream.__file__)
CALL = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "t"}}}
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def _run(tmp_path: Path, mode: str | None, at: int = 1) -> tuple[list[str], Receipts]:
    receipts = tmp_path / "receipts"
    env = {**os.environ, "REWIND_FAKE_SCENARIO": "echo", "REWIND_FAKE_RECEIPTS": str(receipts)}
    if mode is not None:
        env.update(REWIND_CHAOS_MODE=mode, REWIND_CHAOS_AT=str(at))
    proc = subprocess.Popen(
        [sys.executable, str(SCRIPT)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True, bufsize=1
    )
    assert proc.stdin is not None and proc.stdout is not None
    guard = threading.Timer(30, proc.kill)  # a hung upstream must not hang the test run
    guard.start()
    lines: list[str] = []
    log = Receipts(receipts)
    try:
        for message in (INIT, INITIALIZED, CALL):
            proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.close()  # EOF: the upstream answers what it read, then exits
        while line := proc.stdout.readline():
            lines.append(line.rstrip("\n"))
            frame = _frame(line)
            if frame.get("id") == 7 and "content" in (frame.get("result") or {}):
                # the receipt is on disk by the time the frame is readable
                assert any(r["kind"] == "responded" and r["id"] == "7" for r in log.lines()), "no receipt first"
        proc.wait(timeout=10)
    finally:
        guard.cancel()
        proc.kill()
        proc.wait()
    return lines, log


def test_p4_11_plain_echo_has_one_responded_receipt_before_the_frame(tmp_path: Path) -> None:
    lines, log = _run(tmp_path, None)
    assert len(lines) == 2  # initialize result, tool result
    assert len(log.tool_calls()) == 1 and len(log.started_pids()) == 1
    (responded,) = [r for r in log.lines() if r["kind"] == "responded"]
    result = json.loads(lines[1])["result"]
    assert responded["id"] == "7" and responded["result_sha256"] == metrics.result_digest(result)


@pytest.mark.parametrize("mode", ["garbage-line", "unknown-id", "duplicate-response", "bad-id-type"])
def test_p4_11_hostile_modes_are_logged_and_parse_with_receipts(mode: str, tmp_path: Path) -> None:
    lines, log = _run(tmp_path, mode)
    assert len(log.tool_calls()) == 1 and len(log.started_pids()) == 1  # Receipts parses the shared format
    hostile = [r for r in log.lines() if r["kind"] == "hostile"]
    assert [h["mode"] for h in hostile] == [mode]
    assert len([r for r in log.lines() if r["kind"] == "responded"]) == 1
    if mode == "garbage-line":
        assert any(not _is_json(x) for x in lines)
    if mode == "unknown-id":
        assert any(_id(x) == "chaos-unknown" for x in lines)
    if mode == "bad-id-type":
        assert any(_id(x) is True for x in lines)
    if mode == "duplicate-response":
        assert [_id(x) for x in lines].count(7) == 2


def test_p4_11_a_later_call_is_unaffected_when_at_is_one_and_it_is_the_second(tmp_path: Path) -> None:
    # at=2: the first tool response is clean, so a single call produces no hostile receipt
    lines, log = _run(tmp_path, "garbage-line", at=2)
    assert all(_is_json(x) for x in lines)
    assert not [r for r in log.lines() if r["kind"] == "hostile"]


def _frame(text: str) -> dict[str, object]:
    try:
        frame = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return frame if isinstance(frame, dict) else {}


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return False
    return True


def _id(text: str) -> object:
    return _frame(text).get("id")
