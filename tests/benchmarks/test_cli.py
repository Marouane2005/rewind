"""P4-44, P4-50, P4-51, P4-52: the command line (``python -m benchmarks.chaos``).

Usage errors and ``--list`` run as real subprocesses (they must work as a user types them). The three exit codes of a
run go through ``main()`` in-process with a scenario table as input, so a violation and a timeout can be forced
without touching the proxy.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from benchmarks.chaos import __main__ as cli
from benchmarks.chaos import metrics, report, runner, schedule
from benchmarks.chaos.scenarios import SCENARIOS

REPO = Path(__file__).resolve().parents[2]
OPTIONS = ("--seed", "--scenarios", "--rounds", "--out", "--markdown", "--force", "--timeout", "--list")


def _main(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "benchmarks.chaos", *map(str, args)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )


def test_p4_50_help_exits_0_and_names_every_option() -> None:
    done = _main("--help")
    assert done.returncode == 0 and "Traceback" not in done.stderr
    for option in OPTIONS:
        assert option in done.stdout, option


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--list",),
        ("--seed", "abc", "--list"),
        ("--seed", "-1", "--list"),
        ("--seed", str(2**63), "--list"),
        ("--seed", "4", "--scenarios", "nope", "--list"),
        ("--seed", "4", "--rounds", "0", "--list"),
        ("--seed", "4", "--timeout", "0", "--scenarios", "control.clean"),
        ("--seed", "4", "--scenarios", "control.clean"),  # --out is required to run
    ],
)
def test_p4_50_each_usage_error_exits_2_with_one_line_and_no_traceback(args: tuple[str, ...]) -> None:
    done = _main(*args)
    assert done.returncode == 2, done.stdout
    assert "Traceback" not in done.stderr
    message = [line for line in done.stderr.splitlines() if line.startswith("python -m benchmarks.chaos: error:")]
    assert len(message) == 1, done.stderr


def test_p4_52_list_prints_instances_and_the_digest_and_runs_nothing(tmp_path: Path) -> None:
    digests = []
    for seed in (4, 5):
        done = _main("--seed", seed, "--scenarios", "ci", "--list")
        assert done.returncode == 0, done.stderr
        sched = schedule.build_schedule(seed, "ci", 1)
        assert f"schedule_digest: {metrics.schedule_digest(sched)}" in done.stdout
        assert all(str(i["id"]) in done.stdout for i in sched)
        digests.append(metrics.schedule_digest(sched))
    assert digests[0] != digests[1]
    assert not list(tmp_path.iterdir())


def test_p4_52_list_spawns_no_process_and_creates_no_database(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("--list started a process or a run")

    monkeypatch.setattr(runner, "run_all", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["--seed", "4", "--scenarios", "ci", "--list"]) == 0
    assert list(tmp_path.iterdir()) == []


def test_p4_44_an_existing_out_is_refused_without_force_and_nothing_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "r.json"
    out.write_text("keep")

    def boom(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a run started although --out exists")

    monkeypatch.setattr(runner, "run_all", boom)
    assert cli.main(["--seed", "4", "--scenarios", "control.clean", "--out", str(out)]) == 2
    assert out.read_text() == "keep" and not out.with_suffix(".md").exists()
    md = tmp_path / "r.md"
    md.write_text("keep")
    other = tmp_path / "new.json"
    assert cli.main(["--seed", "4", "--scenarios", "control.clean", "--out", str(other), "--markdown", str(md)]) == 2
    assert md.read_text() == "keep" and not other.exists()


def test_p4_44_force_replaces_the_report(tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    out.write_text("old")
    args = ["--seed", "4", "--scenarios", "control.clean", "--out", str(out)]
    assert cli.main([*args, "--force"]) == 0
    loaded = json.loads(out.read_text())
    assert loaded["schema"] == report.SCHEMA and loaded["result"] == "pass"
    assert report.validate(loaded) == []
    assert out.with_suffix(".md").exists()


def _run(tmp_path: Path, extra: list[str], scenarios: Any = None) -> tuple[int, dict[str, Any]]:
    out = tmp_path / "r.json"
    code = cli.main(["--seed", "4", "--scenarios", "control.clean", "--out", str(out), *extra], scenarios=scenarios)
    return code, json.loads(out.read_text())


def test_p4_51_exit_0_for_a_passing_set_and_the_report_records_the_command(tmp_path: Path) -> None:
    code, loaded = _run(tmp_path, [])
    assert code == 0 and loaded["result"] == "pass"
    assert loaded["provenance"]["command"][:3] == ["python", "-m", "benchmarks.chaos"]
    assert "--out" in loaded["provenance"]["command"]
    assert loaded["provenance"]["scenarios"] == "control.clean" and loaded["provenance"]["seed"] == 4
    assert (tmp_path / "r.md").read_text().startswith("# REWIND chaos benchmark report")


def test_p4_51_exit_1_when_a_detector_reports_a_violation_and_the_report_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(metrics, "lost_intent", lambda db, receipts: 1)  # test-only: the detector is forced
    code, loaded = _run(tmp_path, [])
    assert code == 1 and loaded["result"] == "fail"
    assert loaded["totals"]["lost_intent"] == 1
    assert [v["id"] for v in loaded["violations"]] == [i["id"] for i in loaded["instances"]]
    assert "violation" in (tmp_path / "r.md").read_text()


def test_p4_51_exit_2_for_a_timeout_and_the_report_is_written(tmp_path: Path) -> None:
    def stalls(ctx: runner.Instance) -> runner.Phase:
        ctx.init_journal()
        ctx.start(scenario="hold-call").handshake()
        ctx.wait(lambda: False, "a condition that never holds")
        return runner.Phase()

    table = {**SCENARIOS, "control.clean": stalls}
    code, loaded = _run(tmp_path, ["--timeout", "2"], scenarios=table)
    assert code == 2 and loaded["result"] == "harness_error"
    assert loaded["harness_errors"] and "timeout" in loaded["harness_errors"][0]["detail"]
    assert loaded["totals"]["instances"]["harness_error"] == 1
    assert (tmp_path / "r.md").exists()
