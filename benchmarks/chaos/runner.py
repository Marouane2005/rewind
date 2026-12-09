"""Harness: one scenario instance, its real processes, the send path, the shared tail and the measures.

Every instance runs in its own directory with its own journal, receipt files and processes (P4-R17). The proxy is the
real ``rewind proxy`` over stdio and the upstream is the benchmark upstream. Nothing is mocked and nothing is ever sent
a second time: the send path refuses a repeated JSON-RPC id (P4-R11).
"""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from tests.support import crash, snapshots
from tests.support.cli import run_cli
from tests.support.launcher import Fault, launched_env
from tests.support.proc import ECHO_CONTRACT, ManagedProcess

from benchmarks.chaos import metrics, schedule
from benchmarks.chaos.child import ENV as FAULT_ENV

UPSTREAM = Path(__file__).with_name("upstream.py")
PENDING_STATES = ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")
FIRST_REQUEST_ID = 7  # id 1 is initialize
RESOLVE_NOTE = "benchmark decision, not a statement about the world"


class HarnessError(Exception):
    """The harness could not decide the instance: a required step failed, so the instance is not a pass."""


class HarnessTimeout(HarnessError):
    pass


class ResendError(HarnessError):
    """The send path was asked to send a JSON-RPC id a second time. It never does (P4-R11)."""


@dataclass(frozen=True)
class Intent:
    rpc_id: int
    text: str


@dataclass
class Phase:
    """What a scenario's faulted part expects of the shared tail (restart, optional resolution, measures)."""

    expected_classified: int | None = None  # None: the number of rows pending before the restart
    expected_in_doubt: int | None = None  # None: an allowed-set check inside the scenario decides
    resolve: bool = False
    after_restart: Callable[[Instance], None] | None = None


def exit_class(code: int | None) -> str:
    if code == 0:
        return "ok"
    return "killed" if code == -signal.SIGKILL else "error"


def _ps(pid: int, field: str, *, wide: bool = False) -> str:
    command = ["ps", "-ww", "-o", f"{field}=", "-p", str(pid)] if wide else ["ps", "-o", f"{field}=", "-p", str(pid)]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    return done.stdout.strip()


def _command_line(pid: int) -> str:
    """The full command line, never cut to a display width (``ps`` honours ``COLUMNS``, so ``-ww`` is required)."""

    if sys.platform.startswith("linux"):
        try:
            return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
        except OSError:
            return ""
    return _ps(pid, "command", wide=True)


def process_running(pid: int) -> bool:
    """Alive and not a zombie: a killed orphan whose parent is gone may stay a zombie until init reaps it."""

    return crash.pid_alive(pid) and not _ps(pid, "stat").startswith("Z")


def _upstream_pid(pid: int) -> bool:
    """True only if ``pid`` is a running benchmark upstream: a recycled pid is never signalled."""

    return process_running(pid) and UPSTREAM.name in _command_line(pid)


class Instance:
    def __init__(self, spec: Mapping[str, Any], *, seed: int, root: Path, timeout: float) -> None:
        self.spec = dict(spec)
        self.id = str(spec["id"])
        self.params: dict[str, Any] = dict(spec["params"])
        self.seed = seed
        self.root = root
        self.db = root / "journal.sqlite"
        self.deadline = time.monotonic() + timeout
        self.cap = timeout
        self.step = "start"
        self.intents: list[Intent] = []
        self._used_ids: set[int] = set()
        self._next_id = FIRST_REQUEST_ID
        self.receipt_files: list[Path] = []
        self.frames: list[dict[str, Any]] = []
        self.procs: list[ManagedProcess] = []
        self.mismatches: list[str] = []
        self.steps: dict[str, Any] = {"sessions": [], "restart_classified": []}
        self.volatile: dict[str, Any] = {}
        self.measures: dict[str, Any] | None = None
        self.final_rows: list[dict[str, Any]] = []
        self.states_before: dict[metrics.CallKey, str] | None = None
        self.baseline: dict[str, int] | None = None
        self.harness_error = False
        self.expired = threading.Event()
        self._timer = threading.Timer(timeout, self._expire)
        self._timer.daemon = True
        root.mkdir(parents=True, exist_ok=True)

    # --- conditions, deadline ------------------------------------------------------------------------------

    def start_clock(self) -> None:
        self._timer.start()

    def _expire(self) -> None:
        self.expired.set()
        for proc in list(self.procs):
            if proc.proc.poll() is None:
                proc.proc.kill()
        self._terminate_orphans()

    def timeout_message(self, step: str) -> str:
        return f"timeout after {self.cap:g}s at step: {step}"

    def check(self) -> None:
        if self.expired.is_set() or time.monotonic() > self.deadline:
            raise HarnessTimeout(self.timeout_message(self.step))

    def wait(self, condition: Callable[[], bool], step: str) -> None:
        """Order events by an observable condition, never by sleeping (P4-R5)."""

        self.step = step
        try:
            crash.wait_for(
                lambda: self.expired.is_set() or condition(), timeout=max(0.1, self.deadline - time.monotonic())
            )
        except AssertionError:
            raise HarnessTimeout(self.timeout_message(step)) from None
        self.check()

    def expect(self, condition: bool, message: str) -> None:
        if not condition:
            self.mismatches.append(message)

    # --- journal, receipts ---------------------------------------------------------------------------------

    def init_journal(self) -> None:
        done = run_cli("journal", "init", "--db", self.db)
        if done.returncode != 0:
            raise HarnessError(f"journal init exited {done.returncode}")

    def new_receipts(self) -> Path:
        path = self.root / f"receipts-{len(self.receipt_files)}"
        self.receipt_files.append(path)
        return path

    def receipt_lines(self) -> list[dict[str, Any]]:
        return [line for path in self.receipt_files for line in crash.Receipts(path).lines()]

    def tool_call_receipts(self) -> list[dict[str, Any]]:
        return [line for line in self.receipt_lines() if line.get("method") == "tools/call"]

    def settle(self, calls: int, step: str = "upstream received the expected calls") -> None:
        self.wait(lambda: len(self.tool_call_receipts()) >= calls, step)
        seen = len(self.tool_call_receipts())
        self.expect(seen == calls, f"upstream tools/call receipts: {seen}, expected {calls}")

    def rows(self) -> list[dict[str, Any]]:
        conn = snapshots.ro_connect(self.db)
        try:
            rows = []
            for call in conn.execute("SELECT call_id, tx_id, jsonrpc_id, state, business_key_trust FROM tool_calls"):
                events = [
                    str(e[0])
                    for e in conn.execute(
                        "SELECT event_type FROM journal_events WHERE call_id = ? AND tx_id = ? ORDER BY seq",
                        (call["call_id"], call["tx_id"]),
                    )
                ]
                rows.append(
                    {
                        "jsonrpc_id": str(call["jsonrpc_id"]),
                        "state": str(call["state"]),
                        "business_key_trust": call["business_key_trust"],
                        "events": events,
                        "key": (str(call["call_id"]), str(call["tx_id"])),
                    }
                )
        finally:
            conn.close()
        return sorted(rows, key=lambda r: (len(r["jsonrpc_id"]), r["jsonrpc_id"]))

    def row_state(self, rpc_id: int) -> str | None:
        if not self.db.exists():
            return None
        for row in self.rows():
            if row["jsonrpc_id"] == str(rpc_id):
                return str(row["state"])
        return None

    # --- the send path -------------------------------------------------------------------------------------

    def allocate_id(self) -> int:
        while self._next_id in self._used_ids:
            self._next_id += 1
        return self._next_id

    def claim(self, request_id: int) -> Intent:
        if request_id in self._used_ids:
            raise ResendError(f"JSON-RPC id {request_id} was already sent; the harness never sends an id twice")
        self._used_ids.add(request_id)
        text = f"chaos-{self.seed}-{self.id}-{len(self.intents)}" + "x" * int(self.params.get("pad", 0))
        intent = Intent(request_id, text)
        self.intents.append(intent)
        return intent

    # --- processes -----------------------------------------------------------------------------------------

    def start(
        self,
        *,
        faults: list[tuple[Fault, int]] | None = None,
        scenario: str = "echo",
        release: Path | None = None,
        mode: str | None = None,
        at: int | None = None,
        extra: list[str] | None = None,
        env_extra: dict[str, str] | None = None,
    ) -> Session:
        receipts = self.new_receipts()
        env = launched_env([])
        env[FAULT_ENV] = json.dumps([{"fault": asdict(f), "skip": skip} for f, skip in faults or []])
        env["REWIND_FAKE_SCENARIO"] = scenario
        env["REWIND_FAKE_RECEIPTS"] = str(receipts)
        if release is not None:
            env["REWIND_FAKE_RELEASE"] = str(release)
        if mode is not None:
            env["REWIND_CHAOS_MODE"] = mode
            env["REWIND_CHAOS_AT"] = str(at or 1)
        env.update(env_extra or {})
        command = [
            sys.executable, "-c", "from benchmarks.chaos.child import child_main; child_main()",
            "proxy", "--db", str(self.db), "--contract", str(ECHO_CONTRACT), *(extra or []),
            "--upstream", sys.executable, str(UPSTREAM),
        ]  # fmt: skip
        proc = ManagedProcess(command, env=env)
        self.procs.append(proc)
        return Session(self, proc)

    def restart(self) -> crash.Restart:
        self.step = "restart"
        self.check()
        receipts = self.new_receipts()
        try:
            result = crash.restart(self.db, receipts)
            classified = result.classified
        except (AssertionError, OSError, queue.Empty) as exc:
            raise HarnessError(f"restart failed: {exc}") from exc
        if result.returncode != 0:
            raise HarnessError(f"restart exited {result.returncode}")
        self.steps["restart_classified"].append(classified)
        return result

    def _terminate_orphans(self) -> int:
        killed: list[int] = []
        for path in self.receipt_files:
            for pid in crash.Receipts(path).started_pids():
                if _upstream_pid(pid):
                    os.kill(pid, signal.SIGKILL)
                    killed.append(pid)
        deadline = time.monotonic() + 5
        while any(process_running(pid) for pid in killed) and time.monotonic() < deadline:
            time.sleep(0.01)
        return len(killed)

    def cleanup(self) -> None:
        self._timer.cancel()
        for proc in self.procs:
            proc.stop()
        self.steps["orphan_terminated"] = self._terminate_orphans()
        pids = {pid for path in self.receipt_files for pid in crash.Receipts(path).started_pids()}
        self.volatile["pids"] = sorted(pids)


class Session:
    """One proxy process as seen by the client: frames in, frames out."""

    def __init__(self, ctx: Instance, proc: ManagedProcess) -> None:
        self.ctx = ctx
        self.proc = proc

    def send_initialize(self) -> None:
        self.proc.send_json(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "chaos", "version": "0"},
                },
            }
        )

    def handshake(self) -> None:
        self.ctx.step = "handshake"
        self.send_initialize()
        reply = self.read_frame()
        if reply is None or "result" not in reply:
            raise HarnessError(f"initialize was not answered: {reply!r}")
        self.proc.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, request_id: int | None = None) -> Intent:
        intent = self.ctx.claim(self.ctx.allocate_id() if request_id is None else request_id)
        self.proc.send_json(
            {
                "jsonrpc": "2.0",
                "id": intent.rpc_id,
                "method": "tools/call",
                "params": {"name": "echo", "arguments": {"text": intent.text}},
            }
        )
        return intent

    def cancel(self, rpc_id: int) -> None:
        self.proc.send_json({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": rpc_id}})

    def read_frame(self) -> dict[str, Any] | None:
        """The next frame the proxy wrote, or None at EOF."""

        while True:
            self.ctx.check()
            try:
                line = self.proc.stdout_q.get(timeout=0.05)
            except queue.Empty:
                continue
            if line is None:
                return None
            frame: dict[str, Any] = json.loads(line)
            self.ctx.frames.append(frame)
            return frame

    def read_reply(self, rpc_id: int) -> dict[str, Any] | None:
        self.ctx.step = f"reply to {rpc_id}"
        while (frame := self.read_frame()) is not None:
            if frame.get("id") == rpc_id and ("result" in frame or "error" in frame):
                return frame
        return None

    def drain(self) -> None:
        while self.read_frame() is not None:
            pass

    def close_stdin(self) -> None:
        self.proc.close_stdin()

    def wait_exit(self, step: str = "proxy exit") -> int:
        self.ctx.wait(lambda: self.proc.proc.poll() is not None, step)
        code = self.proc.wait(timeout=10)
        self.drain()
        self.ctx.steps["sessions"].append(exit_class(code))
        return code

    def kill(self) -> int:
        self.proc.proc.kill()
        return self.wait_exit("proxy killed")


# --- the shared tail ------------------------------------------------------------------------------------


def _signature(ctx: Instance) -> list[str]:
    conn = snapshots.ro_connect(ctx.db)
    try:
        tables = ("tool_calls", "journal_events", "operator_resolutions")
        return [snapshots.table_digest(conn, table) for table in tables]
    finally:
        conn.close()


def _cli_json(ctx: Instance, *args: str | Path) -> Any:
    done = run_cli(*args, "--db", ctx.db, "--format", "json")
    if done.returncode != 0:
        raise HarnessError(f"{' '.join(map(str, args))} exited {done.returncode}: {done.stderr.strip()[:200]}")
    return json.loads(done.stdout)


def resolve_step(ctx: Instance) -> None:
    """P4-R8: seeded Phase 3 decisions on a seeded subset of the ``IN_DOUBT`` rows, through the real commands."""

    ctx.step = "resolution"
    in_doubt = [r for r in ctx.rows() if r["state"] == "IN_DOUBT"]
    plan = ctx.params.get("plan", [])
    ctx.states_before = metrics.read_states(ctx.db)
    done_rows: list[dict[str, Any]] = []
    for row, slot in zip(in_doubt, plan, strict=False):
        if not slot["select"]:
            continue
        call_id, tx_id = row["key"]
        for index, (decision, evidence) in enumerate(slot["steps"]):
            args: list[str | Path] = ["journal", "resolve", call_id, "--db", ctx.db, "--tx", tx_id]
            args += ["--decision", decision]
            args += ["--evidence", evidence] if evidence else []
            args += ["--note", RESOLVE_NOTE] + (["--supersede"] if index else [])
            done = run_cli(*args)
            if done.returncode != 0:
                raise HarnessError(f"journal resolve exited {done.returncode}: {done.stderr.strip()[:200]}")
        done_rows.append({"jsonrpc_id": row["jsonrpc_id"], "decisions": [s[0] for s in slot["steps"]]})
    ctx.steps["resolutions"] = done_rows
    if not done_rows:
        return
    after = {r["jsonrpc_id"]: r["state"] for r in ctx.rows()}
    ctx.expect(all(after[d["jsonrpc_id"]] == "IN_DOUBT" for d in done_rows), "a resolved row left IN_DOUBT")
    report = _cli_json(ctx, "report", "reconciliation")
    final_by_decision = {"CONFIRMED_APPLIED": 0, "CONFIRMED_NOT_APPLIED": 0, "ACCEPTED_UNKNOWN": 0}
    for entry in done_rows:
        final_by_decision[entry["decisions"][-1]] += 1
    observed = {
        "in_doubt_total": report["in_doubt_total"],
        "resolved": report["resolved"],
        "unresolved": report["unresolved"],
        "resolved_by_decision": report["resolved_by_decision"],
        "superseded_resolutions": report["superseded_resolutions"],
    }
    recorded = {
        "in_doubt_total": len(in_doubt),
        "resolved": len(done_rows),
        "unresolved": len(in_doubt) - len(done_rows),
        "resolved_by_decision": final_by_decision,
        "superseded_resolutions": sum(len(d["decisions"]) - 1 for d in done_rows),
    }
    ctx.steps["reconciliation"] = observed
    ctx.expect(observed == recorded, f"reconciliation totals {observed} differ from the recorded decisions {recorded}")
    # Phase 5 (P5-R17): compensation runs only on an explicit operator command, never automatically.
    guarantees = {
        "automatic_compensation": False,
        "automatic_retry": False,
        "compensation_execution": "operator-run",
        "exactly_once": False,
    }
    ctx.expect(report["guarantees"] == guarantees, "the reconciliation report's guarantees block changed")


def finish(ctx: Instance, phase: Phase) -> None:
    """Restart and classify, resolve (when asked), restart again, measure, verify last (P4-R7, P4-R8, P4-R9)."""

    ctx.baseline = metrics.receipt_counts(ctx.receipt_lines())
    ctx.steps["upstream_calls_after_fault"] = sum(ctx.baseline.values())
    pending = [r for r in ctx.rows() if r["state"] in PENDING_STATES]
    first = ctx.restart()
    expected = len(pending) if phase.expected_classified is None else phase.expected_classified
    ctx.expect(first.classified == expected, f"first restart classified {first.classified}, expected {expected}")
    ctx.expect(first.classified == len(pending), f"classified {first.classified} but {len(pending)} rows were pending")
    ctx.expect(not first.receipts.tool_calls(), "a restart sent a tools/call to the upstream")
    if phase.after_restart is not None:
        phase.after_restart(ctx)
    if phase.resolve:
        resolve_step(ctx)
    before = _signature(ctx)
    for _ in range(int(ctx.params.get("restarts", 1))):
        again = ctx.restart()
        ctx.expect(again.classified == 0, f"a later restart classified {again.classified} rows")
        ctx.expect(not again.receipts.tool_calls(), "a later restart sent a tools/call to the upstream")
        ctx.expect(_signature(ctx) == before, "rows, events or resolutions changed across a restart")
    measure(ctx, phase)


def record_client_view(ctx: Instance) -> None:
    """What the client was shown per intent: ``result``, ``EVIDENCE_NOT_RECORDED``, ``error`` or ``none``."""

    replies: list[str] = []
    results: list[int] = []
    for intent in ctx.intents:
        frames = [f for f in ctx.frames if f.get("id") == intent.rpc_id and ("result" in f or "error" in f)]
        errors = [f["error"] for f in frames if "error" in f]
        code = (errors[0].get("data") or {}).get("rewind_code") if errors else None
        results.append(sum(1 for f in frames if "result" in f))
        if results[-1]:
            replies.append("result")
        elif code == "EVIDENCE_NOT_RECORDED":
            replies.append(code)
        else:
            replies.append("error" if errors else "none")
    ctx.steps["client_replies"] = replies
    ctx.steps["client_results_per_id"] = results


def measure(ctx: Instance, phase: Phase) -> None:
    ctx.step = "measures"
    lines = ctx.receipt_lines()
    certainty = metrics.false_certainty(ctx.db, ctx.frames, lines, states_before=ctx.states_before)
    lost = metrics.lost_intent(ctx.db, lines)
    duplicates = metrics.duplicate_side_effects(lines, baseline=ctx.baseline)
    in_doubt = metrics.in_doubt_count(ctx.db)
    if phase.expected_in_doubt is not None:
        matched = metrics.matches_expected(in_doubt, phase.expected_in_doubt)
        ctx.expect(matched, f"{in_doubt} rows IN_DOUBT, expected {phase.expected_in_doubt}")
    ctx.expect(len(ctx.tool_call_receipts()) <= len(ctx.intents), "more tools/call receipts than intents sent")
    ctx.final_rows = ctx.rows()
    record_client_view(ctx)
    verify = metrics.run_verify(ctx.db)  # last: it raises the fencing epoch (P3-R16)
    ctx.harness_error = verify.harness_error
    ctx.measures = {
        "false_certainty": certainty.total,
        "false_certainty_parts": list(certainty.parts()),
        "lost_intent": lost,
        "duplicate_side_effects": duplicates,
        "in_doubt": in_doubt,
        "in_doubt_expected": phase.expected_in_doubt,
        "verify": verify.value,
        "outcome_match": not ctx.mismatches,
    }


# --- running instances ----------------------------------------------------------------------------------

ScenarioFn = Callable[[Instance], Phase]
NO_MEASURES: dict[str, Any] = {
    "false_certainty": None,
    "false_certainty_parts": None,
    "lost_intent": None,
    "duplicate_side_effects": None,
    "in_doubt": None,
    "in_doubt_expected": None,
    "verify": metrics.NOT_RUN,
    "outcome_match": None,
}


def _status(ctx: Instance) -> tuple[str, str]:
    m = ctx.measures
    assert m is not None
    if ctx.harness_error:
        return "harness_error", f"journal verify {m['verify']}"
    ok = metrics.passes(
        false_certainty=m["false_certainty"],
        lost_intent=m["lost_intent"],
        duplicate_side_effects=m["duplicate_side_effects"],
        verify=m["verify"],
        outcome_match=m["outcome_match"],
        harness_error=False,
    )
    if ok:
        return "pass", ""
    return "fail", ctx.mismatches[0] if ctx.mismatches else f"measures: {m}"


def run_instance(
    spec: Mapping[str, Any],
    *,
    seed: int,
    root: Path,
    timeout: float,
    scenarios: Mapping[str, ScenarioFn] | None = None,
) -> dict[str, Any]:
    if scenarios is None:
        from benchmarks.chaos.scenarios import SCENARIOS

        scenarios = SCENARIOS
    ctx = Instance(spec, seed=seed, root=root, timeout=timeout)
    status, detail = "pass", ""
    started = time.monotonic()
    latency = 0.0
    ctx.start_clock()
    try:
        phase = scenarios[str(spec["template"])](ctx)
        latency = (time.monotonic() - started) * 1000
        finish(ctx, phase)
        status, detail = _status(ctx)
    except Exception as exc:  # any harness failure is reported, never counted as a pass
        status = "harness_error"
        if isinstance(exc, HarnessTimeout) or ctx.expired.is_set():
            detail = str(exc) if isinstance(exc, HarnessTimeout) else ctx.timeout_message(ctx.step)
        else:
            detail = f"{type(exc).__name__}: {exc} (step: {ctx.step})"
    finally:
        ctx.cleanup()
    return {
        "id": spec["id"],
        "family": spec["family"],
        "template": spec["template"],
        "round": spec["round"],
        "params": spec["params"],
        "measures": ctx.measures or dict(NO_MEASURES),
        "rows": [{k: v for k, v in r.items() if k != "key"} for r in ctx.final_rows],
        "steps": ctx.steps,
        "status": status,
        "detail": detail,
        "latency_ms": round(latency, 1),
        "volatile": ctx.volatile,
    }


def tally(instances: list[dict[str, Any]]) -> dict[str, int]:
    """Counts over executed instances only: ``not_run`` templates are never in this list."""

    counts = {"executed": len(instances), "pass": 0, "fail": 0, "harness_error": 0}
    for instance in instances:
        counts[instance["status"]] += 1
    return counts


def exit_code(outcome: Mapping[str, Any]) -> int:
    statuses = {i["status"] for i in outcome["instances"]}
    return 2 if "harness_error" in statuses else 1 if "fail" in statuses else 0


def run_all(
    seed: int,
    spec: str = "all",
    rounds: int = 1,
    *,
    timeout: float = 60.0,
    workdir: Path | None = None,
    scenarios: Mapping[str, ScenarioFn] | None = None,
) -> dict[str, Any]:
    """Build the schedule and run every runnable instance in order. The report layer (step 3) builds on this."""

    sched = schedule.build_schedule(seed, spec, rounds)
    not_run = schedule.not_run(schedule.select(spec))
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="rewind-chaos-", dir=workdir) as temp:
        for entry in sched:
            if not schedule.runnable(schedule.TEMPLATES[entry["template"]]):
                continue
            root = Path(temp) / str(entry["id"]).replace("#", "-")
            results.append(run_instance(entry, seed=seed, root=root, timeout=timeout, scenarios=scenarios))
    outcome: dict[str, Any] = {
        "schedule": sched,
        "schedule_digest": metrics.schedule_digest(sched),
        "instances": results,
        "outcome_digest": metrics.outcome_digest(results),
        "not_run": not_run,
    }
    outcome["result"] = {0: "pass", 1: "fail", 2: "harness_error"}[exit_code(outcome)]
    return outcome
