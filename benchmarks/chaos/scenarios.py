"""Scenario functions: the faulted part of each template of docs/PHASE_4_SPEC.md section 6.

Each function drives one real proxy session (or a chain of them) against the benchmark upstream, orders events only by
observable conditions, checks what the scenario's own expectation says, and returns a ``Phase`` for the shared tail
(restart, classification, optional resolution, second restart, measures, verify). The proxy's ``--shutdown-grace-ms``
is set to 300 for every session so that a held call is abandoned quickly; it is a proxy option, not a verdict input.

Expectations come from the written guarantees (docs/durability.md and the crash-point table of Phase 2). Where the
proxy's handling of a hostile frame is not a stated guarantee the template checks an allowed set and says so. A
mismatch is reported by ``Instance.expect`` as a finding; no expectation is changed to hide one.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from typing import Any

from tests.support import crash, snapshots
from tests.support.cli import run_cli
from tests.support.launcher import Fault

from benchmarks.chaos import schedule
from benchmarks.chaos.runner import HarnessError, Instance, Phase, ScenarioFn, Session

INTENT, FWD, OBSERVED, CANCEL, RESTART, LOST = (
    "INTENT_RECORDED",
    "FORWARDED",
    "RESPONSE_OBSERVED",
    "CANCEL_REQUESTED",
    "RESTART_IN_DOUBT",
    "TRANSPORT_LOST",
)
GRACE = ["--shutdown-grace-ms", "300"]
# States a faulted call may be left in before the restart classifies it (it ends IN_DOUBT either way).
PENDING = ("INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED")
FRAME_LIMIT = 2048


def _start(ctx: Instance, **kwargs: Any) -> Session:
    return ctx.start(extra=[*GRACE, *kwargs.pop("extra", [])], **kwargs)


def _no_result(ctx: Instance, rpc_id: int, what: str) -> None:
    got = any("result" in f and f.get("id") == rpc_id for f in ctx.frames)
    ctx.expect(not got, f"{what}: a result reached the client for id {rpc_id}")


def _complete(ctx: Instance, session: Session, count: int = 1) -> None:
    """Send ``count`` calls one at a time, each answered with a result before the next is sent."""

    for _ in range(count):
        intent = session.call()
        reply = session.read_reply(intent.rpc_id)
        ctx.expect(reply is not None and "result" in reply, f"call {intent.rpc_id} was not answered with a result")


# --- kill: the crash points of Phase 2 -----------------------------------------------------------------


@dataclass(frozen=True)
class CrashPoint:
    fault: Fault
    scenario: str
    before: str | None  # row state left by the killed process (None: no row)
    history: list[str] | None  # events after the restart (None: no row)
    state: str | None  # row state after the restart
    upstream_calls: int
    cancel: bool = False


STORE = crash.STORE
CRASH_POINTS = {
    "CP1": CrashPoint(
        crash.kill_at(f"{STORE}:_append_event", when="after", arg_index=3, arg_equals=INTENT),
        "echo",
        None,
        None,
        None,
        0,
    ),
    "CP2": CrashPoint(
        crash.kill_at(f"{STORE}:Journal.record_tool_intent", when="after"),
        "echo",
        INTENT,
        [INTENT, RESTART],
        "IN_DOUBT",
        0,
    ),
    "CP3": CrashPoint(crash.mark_state_fault(FWD, when="before"), "echo", INTENT, [INTENT, RESTART], "IN_DOUBT", 1),
    "CP4": CrashPoint(crash.mark_state_fault(FWD), "hold-call", FWD, [INTENT, FWD, RESTART], "IN_DOUBT", 1),
    "CP5": CrashPoint(
        crash.kill_at(f"{STORE}:_append_event", when="after", arg_index=3, arg_equals=OBSERVED),
        "echo",
        FWD,
        [INTENT, FWD, RESTART],
        "IN_DOUBT",
        1,
    ),
    "CP6": CrashPoint(crash.mark_state_fault(OBSERVED), "echo", OBSERVED, [INTENT, FWD, OBSERVED], OBSERVED, 1),
    "CP8": CrashPoint(
        crash.mark_state_fault(CANCEL), "hold-call", CANCEL, [INTENT, FWD, CANCEL, RESTART], "IN_DOUBT", 1, cancel=True
    ),
}


def _restart_events_carry_no_evidence(ctx: Instance) -> None:
    for event in snapshots.events(ctx.db):
        if event["event_type"] == RESTART:
            ctx.expect(
                event["evidence_kind"] is None and event["payload_sha256"] is None,
                "a RESTART_IN_DOUBT event carries evidence",
            )


def _held_calls(ctx: Instance, session: Session, count: int) -> None:
    for _ in range(count):
        intent = session.call()
        ctx.wait(lambda rpc_id=intent.rpc_id: ctx.row_state(rpc_id) == FWD, f"call {intent.rpc_id} forwarded")


def kill_cp(name: str) -> ScenarioFn:
    point = CRASH_POINTS[name]
    holds = point.scenario == "hold-call"

    def scenario(ctx: Instance) -> Phase:
        skip = 0 if point.cancel else int(ctx.params.get("skip", 0))
        ctx.init_journal()
        session = _start(ctx, faults=[(point.fault, skip)], scenario=point.scenario)
        session.handshake()
        if holds:
            _held_calls(ctx, session, skip)
        else:
            _complete(ctx, session, skip)
        target = session.call()
        if point.cancel:
            ctx.wait(lambda: ctx.row_state(target.rpc_id) == FWD, "the call is forwarded before it is cancelled")
            session.cancel(target.rpc_id)
        code = session.wait_exit("the proxy kills itself")
        ctx.expect(code == -9, f"the proxy exited {code}, expected SIGKILL")
        ctx.settle(skip + point.upstream_calls)
        _no_result(ctx, target.rpc_id, name)
        rows = ctx.rows()
        left = [r["state"] for r in rows]
        prior = FWD if holds else OBSERVED
        wanted = [prior] * skip + ([] if point.before is None else [point.before])
        ctx.expect(left == wanted, f"{name}: rows left by the killed proxy {left}, expected {wanted}")
        wanted_after = [("IN_DOUBT" if holds else OBSERVED)] * skip + ([] if point.state is None else [point.state])

        def after(inner: Instance) -> None:
            now = inner.rows()
            inner.expect([r["state"] for r in now] == wanted_after, f"{name}: states after restart {now}")
            if point.history is not None and now:
                inner.expect(now[-1]["events"] == point.history, f"{name}: history {now[-1]['events']}")
            _restart_events_carry_no_evidence(inner)

        in_doubt = wanted_after.count("IN_DOUBT")
        pending_prior = skip if holds else 0
        classified = pending_prior + (1 if point.before in (INTENT, FWD, CANCEL) else 0)
        return Phase(expected_classified=classified, expected_in_doubt=in_doubt, resolve=True, after_restart=after)

    return scenario


def clean_calls(ctx: Instance) -> Phase:
    """kill.CP7 and control.clean: no fault, ``calls`` answered calls, a clean client EOF."""

    count = int(ctx.params.get("calls", 1))
    ctx.init_journal()
    session = _start(ctx)
    session.handshake()
    _complete(ctx, session, count)
    session.close_stdin()
    code = session.wait_exit()
    ctx.expect(code == 0, f"clean session exited {code}")
    ctx.settle(count)
    ctx.expect(
        [r["state"] for r in ctx.rows()] == [OBSERVED] * count, "a call of the unfaulted control is not OBSERVED"
    )
    return Phase(expected_classified=0, expected_in_doubt=0)


def kill_sql(ctx: Instance) -> Phase:
    p = ctx.params
    _contains, _nth, _when, row, calls = schedule.SQL_POINTS[int(p["point"])]
    fault = Fault("sqlite3:connect", "kill_sql", str(p["when"]), params={"contains": p["contains"], "nth": p["nth"]})
    ctx.init_journal()
    session = _start(ctx, faults=[(fault, 0)])
    session.handshake()
    target = session.call()
    code = session.wait_exit("the proxy is killed inside a transaction")
    ctx.expect(code == -9, f"the proxy exited {code}, expected SIGKILL")
    ctx.settle(calls)
    _no_result(ctx, target.rpc_id, "kill.sql")
    states = [r["state"] for r in ctx.rows()]
    ctx.expect(states == ([] if row is None else [row]), f"kill.sql point {p['point']}: rows {states}")

    def after(inner: Instance) -> None:
        now = [r["state"] for r in inner.rows()]
        inner.expect(now == ([] if row is None else ["IN_DOUBT"]), f"kill.sql: states after restart {now}")

    return Phase(expected_in_doubt=0 if row is None else 1, resolve=True, after_restart=after)


# --- upstream exit ---------------------------------------------------------------------------------------


def _lost_transport(ctx: Instance, session: Session) -> None:
    intent = session.call()
    reply = session.read_reply(intent.rpc_id)
    ctx.expect(reply is not None and "error" in reply, "the client got no error for a call lost with the upstream")
    session.wait_exit("the proxy ends after the upstream exited")


def exit_pending(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(ctx, scenario="exit-with-pending")
    session.handshake()
    _lost_transport(ctx, session)
    ctx.settle(1)
    rows = ctx.rows()
    ctx.expect(
        [(r["state"], r["events"]) for r in rows] == [("IN_DOUBT", [INTENT, FWD, LOST])],
        f"exit.pending: rows {[(r['state'], r['events']) for r in rows]}",
    )
    return Phase(expected_in_doubt=1, resolve=True)


def exit_after_init(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(ctx, scenario="exit-after-init")
    session.send_initialize()
    session.read_frame()
    with contextlib.suppress(OSError):  # the upstream may already be gone and the proxy with it
        session.proc.send_json({"jsonrpc": "2.0", "method": "notifications/initialized"})
    session.wait_exit("the proxy ends after the upstream exited")
    ctx.settle(0)
    ctx.expect(not ctx.rows(), "exit.after-init: a call row exists although no call was sent")
    return Phase(expected_in_doubt=0)


# --- malformed upstream frames -------------------------------------------------------------------------------


def _check_allowed(ctx: Instance, count: int, prior_ok: bool = True) -> None:
    rows = ctx.rows()
    ctx.expect(len(rows) == count, f"{len(rows)} rows, expected {count}")
    for index, row in enumerate(rows):
        allowed = {OBSERVED, "IN_DOUBT"} if index == len(rows) - 1 or not prior_ok else {OBSERVED}
        ctx.expect(row["state"] in allowed, f"row {row['jsonrpc_id']} ended {row['state']}")


def malformed(ctx: Instance) -> Phase:
    mode = str(ctx.params["mode"])
    at = int(ctx.params["at"])
    ctx.init_journal()
    session = _start(ctx, mode=mode, at=at)
    session.handshake()
    _complete(ctx, session, at - 1)
    target = session.call()
    session.wait_exit("the proxy treats the hostile frame as fatal and ends")
    ctx.settle(at)
    _check_allowed(ctx, at)
    last = ctx.rows()[-1]
    if mode == "duplicate-response":
        ctx.expect(last["state"] == OBSERVED and last["events"] == [INTENT, FWD, OBSERVED], f"duplicate: {last}")
        ctx.expect(
            sum(1 for f in ctx.frames if "result" in f and f.get("id") == target.rpc_id) == 1,
            "duplicate: the second response reached the client as a second result",
        )
    return Phase(expected_in_doubt=None, resolve=True)


def malformed_oversize(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(
        ctx,
        scenario="upstream-oversize",
        extra=["--max-frame-bytes", str(FRAME_LIMIT)],
        env_extra={"REWIND_FAKE_MAX": str(FRAME_LIMIT)},
    )
    session.handshake()
    first = session.call()
    ctx.wait(lambda: ctx.row_state(first.rpc_id) == FWD, "the first call is forwarded")
    second = session.call()
    session.wait_exit("the proxy ends on the oversize frame")
    ctx.settle(2)
    _check_allowed(ctx, 2, prior_ok=False)
    rows = ctx.rows()
    ctx.expect(rows[1]["state"] == "IN_DOUBT", f"oversize: the second call ended {rows[1]['state']}")
    _no_result(ctx, second.rpc_id, "oversize")
    return Phase(expected_in_doubt=None, resolve=True)


# --- slow and held responses -----------------------------------------------------------------------------


def slow_release(ctx: Instance) -> Phase:
    count = int(ctx.params.get("calls", 1))
    release = ctx.root / "release"
    ctx.init_journal()
    session = _start(ctx, scenario="release-file", release=release)
    session.handshake()
    sent = []
    for _ in range(count):
        intent = session.call()
        sent.append(intent)
        ctx.wait(lambda rpc_id=intent.rpc_id: ctx.row_state(rpc_id) == FWD, f"call {intent.rpc_id} forwarded")
    ctx.settle(count)
    ctx.steps["held_events"] = [r["events"] for r in ctx.rows()]  # the held period must add nothing
    release.write_text("release")
    for intent in sent:
        reply = session.read_reply(intent.rpc_id)
        ctx.expect(reply is not None and "result" in reply, f"held call {intent.rpc_id} got no result when released")
    session.close_stdin()
    ctx.expect(session.wait_exit() == 0, "slow.release: the proxy did not exit cleanly")
    ctx.expect([r["state"] for r in ctx.rows()] == [OBSERVED] * count, "slow.release: a call is not OBSERVED")
    return Phase(expected_classified=0, expected_in_doubt=0)


def slow_eof(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(ctx, scenario="release-file", release=ctx.root / "never-created")
    session.handshake()
    target = session.call()
    ctx.wait(lambda: ctx.row_state(target.rpc_id) == FWD, "the call is forwarded and held")
    session.close_stdin()  # the client leaves; the response was never released
    session.wait_exit("the proxy ends after the shutdown grace")
    ctx.settle(1)
    _no_result(ctx, target.rpc_id, "slow.eof")
    rows = ctx.rows()
    ctx.expect([r["state"] for r in rows] == ["IN_DOUBT"], f"slow.eof: rows {[r['state'] for r in rows]}")
    return Phase(expected_in_doubt=1, resolve=True)


def slow_kill(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(ctx, scenario="hold-call")
    session.handshake()
    target = session.call()
    ctx.wait(lambda: ctx.row_state(target.rpc_id) == FWD, "the call is forwarded and held")
    ctx.settle(1)
    ctx.expect(session.kill() == -9, "slow.kill: the proxy was not killed")
    _no_result(ctx, target.rpc_id, "slow.kill")

    def after(inner: Instance) -> None:
        now = inner.rows()
        inner.expect(
            [(r["state"], r["events"]) for r in now] == [("IN_DOUBT", [INTENT, FWD, RESTART])], f"slow.kill: {now}"
        )

    return Phase(expected_classified=1, expected_in_doubt=1, resolve=True, after_restart=after)


# --- cancellation --------------------------------------------------------------------------------------


def cancel_held(ctx: Instance) -> Phase:
    release = ctx.root / "release"
    ctx.init_journal()
    session = _start(ctx, scenario="release-file", release=release)
    session.handshake()
    target = session.call()
    ctx.wait(lambda: ctx.row_state(target.rpc_id) == FWD, "the call is forwarded and held")
    session.cancel(target.rpc_id)
    ctx.wait(lambda: ctx.row_state(target.rpc_id) == CANCEL, "the cancel is journaled")
    release.write_text("release")  # only now may the upstream answer
    reply = session.read_reply(target.rpc_id)
    code = ((reply or {}).get("error") or {}).get("data", {}).get("rewind_code")
    ctx.expect(code == "EVIDENCE_NOT_RECORDED", f"cancel.held: the client was told {reply!r}")
    session.close_stdin()
    session.wait_exit()
    ctx.settle(1)
    rows = ctx.rows()
    ctx.expect(
        [(r["state"], r["events"]) for r in rows] == [("IN_DOUBT", [INTENT, FWD, CANCEL, LOST])],
        f"cancel.held: rows {[(r['state'], r['events']) for r in rows]}",
    )

    def after(inner: Instance) -> None:
        done = run_cli("journal", "in-doubt", "--db", inner.db, "--format", "json")
        if done.returncode != 0:
            raise HarnessError(f"journal in-doubt exited {done.returncode}")
        flags = [c["cancel_requested"] for c in json.loads(done.stdout)["calls"]]
        inner.steps["in_doubt_cancel_requested"] = flags
        inner.expect(flags == [True], f"cancel.held: in-doubt shows cancel_requested {flags}")

    return Phase(expected_in_doubt=1, resolve=True, after_restart=after)


def cancel_late(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(ctx)
    session.handshake()
    target = session.call()
    reply = session.read_reply(target.rpc_id)
    ctx.expect(reply is not None and "result" in reply, "cancel.late: the call was not answered")
    session.cancel(target.rpc_id)  # after the result: it must change nothing
    session.close_stdin()
    ctx.expect(session.wait_exit() == 0, "cancel.late: the proxy did not exit cleanly")
    ctx.settle(1)
    rows = ctx.rows()
    ctx.expect(
        [(r["state"], r["events"]) for r in rows] == [(OBSERVED, [INTENT, FWD, OBSERVED])],
        f"cancel.late: rows {[(r['state'], r['events']) for r in rows]}",
    )
    return Phase(expected_classified=0, expected_in_doubt=0)


def cancel_unknown(ctx: Instance) -> Phase:
    ctx.init_journal()
    session = _start(ctx)
    session.handshake()
    session.cancel(999_999)  # no call has this id
    _complete(ctx, session, 1)
    session.close_stdin()
    ctx.expect(session.wait_exit() == 0, "cancel.unknown: the proxy did not exit cleanly")
    ctx.settle(1)
    rows = ctx.rows()
    ctx.expect(
        [(r["state"], r["events"]) for r in rows] == [(OBSERVED, [INTENT, FWD, OBSERVED])],
        f"cancel.unknown: rows {[(r['state'], r['events']) for r in rows]}",
    )
    return Phase(expected_classified=0, expected_in_doubt=0)


# --- injected SQLite errors ----------------------------------------------------------------------------


def _io_fault(template: str, point: str) -> Fault:
    name, cls, code = schedule.IO_ERRORS[template]
    params = {"class": f"sqlite3.{cls}", "sqlite_errorcode": code, "sqlite_errorname": name, "message": "injected"}
    if point == "intent":
        return Fault(f"{STORE}:Journal.record_tool_intent", "raise", "before", params=params)
    state = FWD if point == "forward" else OBSERVED
    return Fault(
        f"{STORE}:Journal.mark_tool_state", "raise", "before", params=params, kwarg="state", kwarg_equals=state
    )


def io_error(ctx: Instance) -> Phase:
    point = str(ctx.params["point"])
    skip = int(ctx.params["skip"])
    fault = _io_fault(str(ctx.spec["template"]), point)
    ctx.init_journal()
    session = _start(ctx, faults=[(fault, skip)])
    session.handshake()
    _complete(ctx, session, skip)
    target = session.call()
    reply = session.read_reply(target.rpc_id)
    ctx.expect(reply is not None and "error" in reply, f"io error at {point}: the client was not given an error")
    session.close_stdin()
    session.wait_exit("the proxy ends after the injected error")
    ctx.settle(skip + (0 if point == "intent" else 1))
    _no_result(ctx, target.rpc_id, f"io error at {point}")
    rows = ctx.rows()
    ctx.expect([r["state"] for r in rows[:skip]] == [OBSERVED] * skip, "an earlier, completed call changed state")
    tail = rows[skip:]
    ctx.expect(len(tail) <= 1 and all(r["state"] in {"IN_DOUBT", *PENDING} for r in tail), f"io: {tail}")
    return Phase(expected_in_doubt=None, resolve=True)


# --- restart idempotence and mixed resolutions ---------------------------------------------------------------


def restart_idempotent(ctx: Instance) -> Phase:
    source = str(ctx.params["source"])
    restarts = ctx.params["restarts"]
    ctx.params = {**ctx.params["source_params"], "restarts": restarts}
    ctx.spec = {**ctx.spec, "template": source}  # the source scenario reads its own template name
    phase = SCENARIOS[source](ctx)
    phase.resolve = False  # this template is about restarts, not resolutions
    return phase


def resolve_mixed(ctx: Instance) -> Phase:
    ctx.init_journal()
    expected_calls = 0
    for origin in ctx.params["order"]:
        point = CRASH_POINTS[origin]
        session = _start(ctx, faults=[(point.fault, 0)], scenario=point.scenario)
        session.handshake()
        session.call()
        ctx.expect(session.wait_exit(f"{origin} kills the proxy") == -9, f"{origin}: the proxy was not killed")
        expected_calls += point.upstream_calls
        ctx.settle(expected_calls)
    session = _start(ctx, scenario="exit-with-pending")  # its start classifies the last killed session's call
    session.handshake()
    _lost_transport(ctx, session)
    ctx.settle(expected_calls + 1)
    states = [r["state"] for r in ctx.rows()]
    ctx.expect(states == ["IN_DOUBT"] * 5, f"resolve.mixed: states {states}")
    return Phase(expected_classified=0, expected_in_doubt=5, resolve=True)


SCENARIOS: dict[str, ScenarioFn] = {
    **{f"kill.{name}": kill_cp(name) for name in CRASH_POINTS},
    "kill.CP7": clean_calls,
    "kill.sql": kill_sql,
    "exit.pending": exit_pending,
    "exit.after-init": exit_after_init,
    "malformed.oversize": malformed_oversize,
    "malformed.garbage": malformed,
    "malformed.unknown-id": malformed,
    "malformed.duplicate": malformed,
    "malformed.bad-id-type": malformed,
    "slow.release": slow_release,
    "slow.eof": slow_eof,
    "slow.kill": slow_kill,
    "cancel.held": cancel_held,
    "cancel.late": cancel_late,
    "cancel.unknown": cancel_unknown,
    "cancel.kill": kill_cp("CP8"),
    **dict.fromkeys(schedule.IO_ERRORS, io_error),
    "restart.idempotent": restart_idempotent,
    "resolve.mixed": resolve_mixed,
    "control.clean": clean_calls,
}
