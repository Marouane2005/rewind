"""The step 2 entry point: ``--list`` runs nothing, a bad selection and an existing ``--out`` are usage errors.

The report, markdown summary and provenance belong to step 3 (P4-40 to P4-52); this is only the stub that exposes
``runner.run_all``.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from benchmarks.chaos import metrics, schedule

REPO = Path(__file__).resolve().parents[2]


def _main(*args: str | Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "benchmarks.chaos", *map(str, args)],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )


def test_list_prints_the_schedule_and_its_digest_and_runs_nothing(tmp_path: Path) -> None:
    done = _main("--seed", "4", "--scenarios", "ci", "--list")
    assert done.returncode == 0, done.stderr
    sched = schedule.build_schedule(4, "ci", 1)
    assert f"schedule_digest: {metrics.schedule_digest(sched)}" in done.stdout
    assert all(str(i["id"]) in done.stdout for i in sched)
    assert not list(tmp_path.iterdir())


def test_usage_errors_exit_2(tmp_path: Path) -> None:
    assert _main("--seed", "4", "--scenarios", "nope", "--list").returncode == 2
    assert _main("--seed", "-1", "--list").returncode == 2
    assert _main("--seed", "4", "--scenarios", "control.clean").returncode == 2  # --out is required to run
    out = tmp_path / "out.json"
    out.write_text("keep")
    done = _main("--seed", "4", "--scenarios", "control.clean", "--out", out)
    assert done.returncode == 2 and out.read_text() == "keep"  # evidence is never silently replaced
