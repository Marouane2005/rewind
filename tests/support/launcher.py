"""H1: launcher. Runs ``rewind.cli.main()`` in a fresh interpreter after wrapping named functions.

Production code is unchanged: the wrapping happens in the child process, from
a JSON list of faults passed in the environment. A fault names a function
(``module:function``), whether it fires ``before`` or ``after`` the call, an
optional condition on one positional argument (``arg_index``/``arg_equals``) or one keyword
argument (``kwarg``/``kwarg_equals``), and one action. A target may name a method
(``module:Class.method``):

- ``kill``: the process sends itself SIGKILL (no cleanup handler runs).
- ``raise``: raise a configured exception. SQLite exceptions are given the
  configured ``sqlite_errorcode`` / ``sqlite_errorname`` (or deliberately none).
- ``rewrite``: replace text inside a positional string argument before the call.
- ``tamper``: run one SQL statement through a separate raw connection, then continue.
- ``log``: append a label to a file (records the order of calls).
- ``wait``: touch ``reached`` and block until ``release`` exists (a barrier).
- ``constant``: make the function return a fixed value (fixes the backup clock).
- ``spawn_log``: target ``asyncio:create_subprocess_exec``. Appends the command (JSON) to ``path``
  before delegating, so a test can assert that no upstream was ever started (H1 spawn log).
- ``kill_sql``: target ``sqlite3:connect``. Every file-backed connection the child opens kills
  the process (SIGKILL) at a chosen SQL statement, before or after it runs. Statements are
  matched by a substring (``contains`` and the 1-based ``nth`` match) or counted from the
  last ``BEGIN IMMEDIATE`` (``index``, 0 is the first statement after it). This reaches
  points inside a transaction that no production function names, without production hooks.
"""

from __future__ import annotations

import importlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
ENV_NAME = "REWIND_TEST_FAULTS"


@dataclass
class Fault:
    target: str
    action: str
    when: str = "before"
    arg_index: int | None = None
    arg_equals: Any = None
    params: dict[str, Any] = field(default_factory=dict)
    kwarg: str | None = None
    kwarg_equals: Any = None


def run_launched(
    args: list[str | Path],
    faults: list[Fault] | None = None,
    *,
    timeout: float = 120,
) -> subprocess.CompletedProcess[str]:
    return start_launched(args, faults).communicate_result(timeout)


class LaunchedProcess:
    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc

    def communicate_result(self, timeout: float = 120) -> subprocess.CompletedProcess[str]:
        stdout, stderr = self.proc.communicate(input="", timeout=timeout)  # EOF on stdin
        return subprocess.CompletedProcess(self.proc.args, self.proc.returncode, stdout, stderr)


def launched_command(args: list[str | Path]) -> list[str]:
    return [sys.executable, "-c", "from tests.support.launcher import child_main; child_main()", *map(str, args)]


def launched_env(faults: list[Fault] | None = None, base: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for a launched child; ``PYTHONPATH`` lets ``-c`` import ``tests.support`` from anywhere."""

    env = dict(os.environ if base is None else base)
    env[ENV_NAME] = json.dumps([asdict(fault) for fault in faults or []])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO), env.get("PYTHONPATH", "")]))
    return env


def start_launched(args: list[str | Path], faults: list[Fault] | None = None) -> LaunchedProcess:
    proc = subprocess.Popen(
        launched_command(args),
        cwd=REPO,
        env=launched_env(faults),
        stdin=subprocess.PIPE,  # a pipe (not /dev/null): asyncio cannot poll /dev/null
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return LaunchedProcess(proc)


def _build_exception(params: dict[str, Any]) -> BaseException:
    module_name, _, class_name = str(params["class"]).rpartition(".")
    module = sys.modules["builtins"] if not module_name else importlib.import_module(module_name)
    exc = getattr(module, class_name)(params.get("message", "injected fault"))
    if "sqlite_errorcode" in params:
        exc.sqlite_errorcode = params["sqlite_errorcode"]
    if "sqlite_errorname" in params:
        exc.sqlite_errorname = params["sqlite_errorname"]
    return exc


def _act(fault: Fault, args: tuple[Any, ...]) -> tuple[Any, ...]:
    if fault.action == "kill":
        os.kill(os.getpid(), signal.SIGKILL)
    elif fault.action == "raise":
        raise _build_exception(fault.params)
    elif fault.action == "rewrite":
        index = int(fault.params["index"])
        changed = list(args)
        changed[index] = str(changed[index]).replace(fault.params["old"], fault.params["new"], 1)
        if changed[index] == args[index]:
            raise AssertionError("rewrite fault did not change the argument")
        return tuple(changed)
    elif fault.action == "tamper":
        raw = sqlite3.connect(fault.params["db"], isolation_level=None)
        try:
            raw.execute(fault.params["sql"])
        finally:
            raw.close()
    elif fault.action == "log":
        with Path(fault.params["path"]).open("a", encoding="utf-8") as log:
            log.write(fault.params["label"] + "\n")
    elif fault.action == "wait":
        Path(fault.params["reached"]).write_text("reached")
        deadline = time.monotonic() + float(fault.params.get("timeout", 60))
        while not Path(fault.params["release"]).exists():
            if time.monotonic() > deadline:
                raise AssertionError("barrier release file did not appear")
            time.sleep(0.01)
    return args


def _wrap_sql_kill(fault: Fault) -> None:
    real_connect = sqlite3.connect
    params = fault.params
    when = fault.when
    state = {"matches": 0, "since_begin": -1}

    class Killer(sqlite3.Connection):
        def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:  # type: ignore[override]
            if sql.strip().upper().startswith("BEGIN IMMEDIATE"):
                state["since_begin"] = -1
            state["since_begin"] += 1
            hit = False
            if "index" in params:
                hit = state["since_begin"] - 1 == int(params["index"]) and state["since_begin"] > 0
            elif str(params["contains"]) in sql:
                state["matches"] += 1
                hit = state["matches"] == int(params.get("nth", 1))
            if hit and when == "before":
                os.kill(os.getpid(), signal.SIGKILL)
            cursor = super().execute(sql, *args)
            if hit and when == "after":
                os.kill(os.getpid(), signal.SIGKILL)
            return cursor

    def connect(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        if str(database) != ":memory:":  # the in-memory reference schema is not the journal
            kwargs["factory"] = Killer
        return real_connect(database, *args, **kwargs)

    sqlite3.connect = connect  # type: ignore[assignment]


def _owner(target: str) -> tuple[Any, str]:
    """Resolve ``module:name`` or ``module:Class.name`` to the object that holds the attribute."""

    module_name, _, dotted = target.partition(":")
    owner: Any = importlib.import_module(module_name)
    *path, name = dotted.split(".")
    for part in path:
        owner = getattr(owner, part)
    return owner, name


def _wrap_spawn_log(fault: Fault) -> None:
    path = Path(fault.params["path"])
    path.write_text("", encoding="utf-8")  # an existing, empty log means "nothing was spawned"
    owner, name = _owner(fault.target)
    original = getattr(owner, name)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with path.open("a", encoding="utf-8") as log:
            log.write(json.dumps([str(arg) for arg in args]) + "\n")
        return original(*args, **kwargs)

    setattr(owner, name, wrapper)


def _wrap(fault: Fault) -> None:
    if fault.action == "kill_sql":
        _wrap_sql_kill(fault)
        return
    if fault.action == "spawn_log":
        _wrap_spawn_log(fault)
        return
    owner, function_name = _owner(fault.target)
    original = getattr(owner, function_name)
    if fault.action == "constant":
        setattr(owner, function_name, lambda *_a, **_k: fault.params["value"])
        return

    def matches(args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
        if fault.kwarg is not None and kwargs.get(fault.kwarg) != fault.kwarg_equals:
            return False
        return fault.arg_index is None or (len(args) > fault.arg_index and args[fault.arg_index] == fault.arg_equals)

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if fault.when == "before" and matches(args, kwargs):
            args = _act(fault, args)
        result = original(*args, **kwargs)
        if fault.when == "after" and matches(args, kwargs):
            _act(fault, args)
        return result

    setattr(owner, function_name, wrapper)


def child_main() -> None:
    for item in json.loads(os.environ.get(ENV_NAME, "[]")):
        _wrap(Fault(**item))
    from rewind.cli import main

    raise SystemExit(main(sys.argv[1:]))
