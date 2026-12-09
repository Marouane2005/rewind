"""P4-10, P4-12, P4-13, P4-14 and P4-73: the harness (reuse guard, cleanup, not_run, observation-only, no re-send)."""

from __future__ import annotations

import ast
import importlib
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from benchmarks.chaos import metrics, runner, schedule

from tests.support.crash import Receipts

REPO = Path(__file__).resolve().parents[2]
CHAOS = REPO / "benchmarks" / "chaos"
BASELINE_COMMIT = "6026513"
PHASE_4_MERGE = "6395c2c"  # the guard below judges what Phase 4 changed; later phases may change src


def _used_support_names() -> list[tuple[str, str | None]]:
    """(module, attribute) pairs the benchmark takes from ``tests.support``: imported names and ``alias.attr`` uses."""

    found: list[tuple[str, str | None]] = []
    for path in sorted(CHAOS.glob("*.py")):
        tree = ast.parse(path.read_text())
        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("tests.support"):
                for name in node.names:
                    if node.module == "tests.support":
                        aliases[name.asname or name.name] = f"tests.support.{name.name}"
                        found.append((f"tests.support.{name.name}", None))
                    else:
                        found.append((str(node.module), name.name))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
                found.append((aliases[node.value.id], node.attr))
    return found


def test_p4_10_every_tests_support_name_the_benchmark_uses_resolves() -> None:
    names = _used_support_names()
    assert {module for module, _ in names} >= {
        "tests.support.crash",
        "tests.support.launcher",
        "tests.support.snapshots",
    }
    for module_name, attribute in names:
        module = importlib.import_module(module_name)
        assert attribute is None or hasattr(module, attribute), f"{module_name}.{attribute} is gone"


def _instance(tmp_path: Path, timeout: float = 30.0) -> runner.Instance:
    spec: dict[str, Any] = {"id": "test.x#0", "family": "test", "template": "test.x", "round": 0}
    spec["params"] = {"pad": 2, "restarts": 1}
    return runner.Instance(spec, seed=4, root=tmp_path / "inst", timeout=timeout)


class _Writer:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    def send_json(self, message: dict[str, Any]) -> None:
        self.frames.append(message)


def test_p4_73_the_send_path_refuses_to_send_a_request_id_twice(tmp_path: Path) -> None:
    ctx = _instance(tmp_path)
    writer = _Writer()
    session = runner.Session(ctx, writer)  # type: ignore[arg-type]
    first = session.call(request_id=7)
    with pytest.raises(runner.ResendError):
        session.call(request_id=7)
    assert len(writer.frames) == 1 and writer.frames[0]["id"] == 7  # no second frame was written
    assert len(ctx.intents) == 1 and first.rpc_id == 7
    second = session.call()  # allocated ids never repeat either
    assert second.rpc_id not in {7} and second.text != first.text
    assert re.fullmatch(r"chaos-4-test\.x#0-0x{2}", first.text), first.text  # unique payload per instance and index


def test_p4_73_a_resend_makes_the_instance_a_harness_error(tmp_path: Path) -> None:
    def scenario(ctx: runner.Instance) -> runner.Phase:
        session = runner.Session(ctx, _Writer())  # type: ignore[arg-type]
        session.call(request_id=9)
        session.call(request_id=9)
        return runner.Phase()

    result = runner.run_instance(_spec(), seed=4, root=tmp_path / "r", timeout=20, scenarios={"test.x": scenario})
    assert result["status"] == "harness_error" and "ResendError" in result["detail"]
    assert result["measures"]["verify"] == metrics.NOT_RUN


def _spec(template: str = "test.x") -> dict[str, Any]:
    return {
        "id": f"{template}#0",
        "family": "test",
        "template": template,
        "round": 0,
        "params": {"pad": 0, "restarts": 1},
    }


def _alive(pid: int) -> bool:
    return runner.process_running(pid)


@pytest.mark.parametrize("columns", [None, "40"], ids=["default-width", "narrow-ps-width"])
def test_p4_12_a_killed_proxy_leaves_an_orphan_upstream_that_is_terminated_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, columns: str | None
) -> None:
    if columns is not None:
        monkeypatch.setenv("COLUMNS", columns)  # ps cuts a long command line to this width unless asked not to
    pids: list[int] = []

    def scenario(ctx: runner.Instance) -> runner.Phase:
        ctx.init_journal()
        session = ctx.start(scenario="hold-open")  # on EOF this upstream sleeps 30 s: it outlives a killed proxy
        session.handshake()
        session.call()
        ctx.wait(lambda: bool(ctx.tool_call_receipts()), "upstream received the call")
        pids.extend(Receipts(ctx.receipt_files[0]).started_pids())
        session.kill()
        ctx.wait(lambda: ctx.row_state(7) == "FORWARDED", "row forwarded")
        return runner.Phase(expected_classified=1, expected_in_doubt=1)

    root = tmp_path / "root"
    result = runner.run_instance(_spec(), seed=4, root=root, timeout=60, scenarios={"test.x": scenario})
    assert result["status"] == "pass", result["detail"]
    assert result["steps"]["orphan_terminated"] >= 1
    assert pids and not any(_alive(pid) for pid in pids)
    assert result["steps"]["sessions"][0] == "killed"


def test_p4_12_an_instance_over_its_cap_is_a_harness_error_and_leaves_nothing_behind(tmp_path: Path) -> None:
    pids: list[int] = []

    def scenario(ctx: runner.Instance) -> runner.Phase:
        ctx.init_journal()
        session = ctx.start(scenario="hold-call")
        session.handshake()
        pids.extend(Receipts(ctx.receipt_files[0]).started_pids())
        ctx.wait(lambda: False, "a condition that never holds")
        return runner.Phase()

    root = tmp_path / "root"
    started = time.monotonic()
    result = runner.run_instance(_spec(), seed=4, root=root, timeout=2, scenarios={"test.x": scenario})
    assert time.monotonic() - started < 30
    assert result["status"] == "harness_error" and "timeout" in result["detail"]
    assert "a condition that never holds" in result["detail"]
    ctx_pids = pids or [
        int(x) for x in re.findall(r'"pid": (\d+)', "\n".join(p.read_text() for p in root.rglob("receipts*")))
    ]
    assert ctx_pids and not any(_alive(pid) for pid in ctx_pids)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["root"]  # nothing written outside the temporary root
    assert runner.exit_code({"instances": [result]}) == 2


def test_p4_12_exit_codes() -> None:
    ok, bad, broken = ({"status": s} for s in ("pass", "fail", "harness_error"))
    assert runner.exit_code({"instances": [ok]}) == 0
    assert runner.exit_code({"instances": [ok, bad]}) == 1
    assert runner.exit_code({"instances": [ok, bad, broken]}) == 2
    assert runner.exit_code({"instances": []}) == 0


def test_p4_13_a_template_that_needs_a_missing_feature_is_not_run_and_never_counted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    needs = schedule.Template("test.linux-only", "test", False, lambda rng: {"pad": 0, "restarts": 1}, requires="linux")
    monkeypatch.setitem(schedule.TEMPLATES, needs.id, needs)
    monkeypatch.setattr(schedule, "platform_name", lambda: "darwin")
    listed = schedule.not_run([needs])
    assert listed == [{"template": "test.linux-only", "reason": "needs linux; this platform is darwin"}]
    outcome = runner.run_all(4, "test.linux-only", 1, timeout=10, workdir=tmp_path)
    assert outcome["instances"] == [] and outcome["not_run"] == listed
    assert runner.tally(outcome["instances"])["executed"] == 0
    assert all(i["status"] != "pass" for i in outcome["instances"])


def test_p4_13_real_disk_full_is_listed_as_not_run_with_a_reason() -> None:
    listed = schedule.not_run(schedule.select("io-error"))
    assert [item["template"] for item in listed] == ["io.real-disk-full"]
    assert "user and mount namespaces" in listed[0]["reason"]
    assert schedule.not_run(schedule.select("kill")) == []
    assert "io.real-disk-full" not in schedule.TEMPLATES


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout


def test_p4_14_the_benchmark_adds_nothing_under_src_and_edits_no_existing_test() -> None:
    if any(_git("rev-parse", "--verify", f"{ref}^{{commit}}") is None for ref in (BASELINE_COMMIT, PHASE_4_MERGE)):
        pytest.skip("not a git checkout that contains the Phase 3 baseline commit")
    diff = _git("diff", BASELINE_COMMIT, PHASE_4_MERGE, "--", "src", "tests/support") or ""
    changed = [x for x in diff.splitlines() if x[:1] in "+-" and not x.startswith(("+++", "---"))]
    assert all("__version__" in line for line in changed), changed  # step 3 may change only this one string
    status = _git("diff", "--name-status", BASELINE_COMMIT, PHASE_4_MERGE, "--", "tests") or ""
    # The release bump to 0.4.0 changes the two version assertions of the existing release guard (spec 13.2); no other
    # existing test is edited.
    allowed = "M\ttests/unit/test_release_docs.py"
    assert all(
        (line.startswith("A\t") and "tests/benchmarks/" in line) or line == allowed for line in status.splitlines()
    ), status
    assert sys.version_info >= (3, 11)
