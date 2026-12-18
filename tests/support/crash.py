"""Helpers for crash tests: kill a launched proxy at a named point, restart, read receipts and transcript.

Every wait is a condition poll with a timeout, never a fixed sleep.
"""

from __future__ import annotations

import json
import os
import queue
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.support.launcher import Fault, launched_command, launched_env
from tests.support.proc import ECHO_CONTRACT, FAKE_UPSTREAM, ManagedProcess, handshake, start_proxy

STORE = "rewind.journal.store"
RESTART_LINE = "restart classification: "


def wait_for(condition: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached before the timeout")
        time.sleep(0.01)


@dataclass(frozen=True)
class Receipts:
    """H2: the exact, ordered record of what reached the upstream."""

    path: Path

    def lines(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()]

    def tool_calls(self) -> list[dict[str, Any]]:
        return [x for x in self.lines() if x.get("method") == "tools/call"]

    def started_pids(self) -> list[int]:
        return [int(x["pid"]) for x in self.lines() if x["kind"] == "started"]


def kill_at(target: str, *, when: str, **match: Any) -> Fault:
    """A ``kill`` fault on ``module:function`` (or ``module:Class.method``)."""

    return Fault(target, "kill", when, **match)


def mark_state_fault(state: str, *, when: str = "after") -> Fault:
    """Kill around ``Journal.mark_tool_state(state=...)``: ``after`` means the transaction committed."""

    return kill_at(f"{STORE}:Journal.mark_tool_state", when=when, kwarg="state", kwarg_equals=state)


def start_faulted_proxy(
    db: Path,
    faults: list[Fault],
    *,
    receipts: Path,
    scenario: str = "echo",
    release: Path | None = None,
    spawn_log: Path | None = None,
    contract: Path = ECHO_CONTRACT,
    extra_env: dict[str, str] | None = None,
) -> ManagedProcess:
    all_faults = list(faults)
    if spawn_log is not None:
        all_faults.append(Fault("asyncio:create_subprocess_exec", "spawn_log", params={"path": str(spawn_log)}))
    env = launched_env(all_faults)
    env["REWIND_FAKE_SCENARIO"] = scenario
    env["REWIND_FAKE_RECEIPTS"] = str(receipts)
    if release is not None:
        env["REWIND_FAKE_RELEASE"] = str(release)
    env.update(extra_env or {})
    command = [
        "proxy", "--db", db, "--contract", contract, "--upstream", sys.executable, FAKE_UPSTREAM,
    ]  # fmt: skip
    return ManagedProcess(launched_command(command), env=env)


def tool_call(proc: ManagedProcess, request_id: int, text: str = "x") -> None:
    proc.send_json(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": "echo", "arguments": {"text": text}},
        }
    )


def transcript(proc: ManagedProcess) -> list[dict[str, Any]]:
    """H7: every frame the proxy wrote to stdout, read until EOF (the process is dead or exiting)."""

    frames: list[dict[str, Any]] = []
    while True:
        try:
            line = proc.stdout_q.get(timeout=10)
        except queue.Empty as exc:
            raise AssertionError("stdout did not reach EOF") from exc
        if line is None:
            return frames
        frames.append(json.loads(line))


def killed(proc: ManagedProcess) -> list[dict[str, Any]]:
    """Wait for the self-inflicted SIGKILL, return the client transcript."""

    assert proc.wait(timeout=20) == -9
    return transcript(proc)


@dataclass(frozen=True)
class Restart:
    returncode: int
    stderr: str
    receipts: Receipts

    @property
    def classified(self) -> int:
        for line in self.stderr.splitlines():
            if line.startswith(f"rewind: {RESTART_LINE}"):
                return int(line.split(RESTART_LINE)[1].split()[0])
        raise AssertionError(f"no classification line in {self.stderr!r}")


def restart(db: Path, receipts: Path, *, scenario: str = "echo") -> Restart:
    """Start a plain proxy, send only initialize and initialized, close stdin, wait for a clean exit (P2-21)."""

    proc = start_proxy(
        db,
        scenario=scenario,
        env_extra={"REWIND_FAKE_RECEIPTS": str(receipts)},
    )
    try:
        handshake(proc)
        log = Receipts(receipts)
        # The notification must reach the upstream before stdin closes, or the proxy may shut down first.
        wait_for(lambda: any(x.get("method") == "notifications/initialized" for x in log.lines()))
        proc.close_stdin()
        code = proc.wait(timeout=20)
        transcript(proc)
    finally:
        proc.stop()
    return Restart(code, proc.stderr.decode(errors="replace"), Receipts(receipts))


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True
