"""P4-05 and P4-07: two runs with the same seed give the same outcome table (real subprocesses).

The digest ignores times, pids, paths, ``call_id``, ``tx_id`` and epochs, which are random or host-dependent
(docs/PHASE_4_SPEC.md P4-R4). A difference is a failure of the run and is never retried away.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from benchmarks.chaos import metrics, runner, schedule

CI_SEED = 4


def _first_difference(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> str:
    stable = metrics.STABLE_KEYS
    for left, right in zip(a, b, strict=False):
        view = [{k: i[k] for k in stable} for i in (left, right)]
        if metrics.canonical_json(view[0]) != metrics.canonical_json(view[1]):
            return f"{left['id']}:\n{json.dumps(view[0], sort_keys=True)}\n{json.dumps(view[1], sort_keys=True)}"
    return "no differing instance (lengths differ)" if len(a) != len(b) else "identical"


def test_p4_05_the_ci_set_twice_gives_equal_schedule_and_outcome_digests(tmp_path: Path) -> None:
    first = runner.run_all(CI_SEED, "ci", 1, timeout=90, workdir=tmp_path)
    second = runner.run_all(CI_SEED, "ci", 1, timeout=90, workdir=tmp_path)
    for run in (first, second):
        assert len(run["instances"]) == 12 and run["not_run"] == [schedule.REAL_DISK_FULL]
        assert [i["status"] for i in run["instances"] if i["status"] != "pass"] == [], [
            (i["id"], i["detail"]) for i in run["instances"] if i["status"] != "pass"
        ]
    assert first["schedule_digest"] == second["schedule_digest"]
    assert first["outcome_digest"] == second["outcome_digest"], _first_difference(
        first["instances"], second["instances"]
    )
    assert first["result"] == "pass" and runner.exit_code(first) == 0
    assert runner.tally(first["instances"]) == {"executed": 12, "pass": 12, "fail": 0, "harness_error": 0}


def _call_ids(root: Path) -> list[str]:
    conn = sqlite3.connect(root / "journal.sqlite")
    try:
        return sorted(str(r[0]) for r in conn.execute("SELECT call_id FROM tool_calls"))
    finally:
        conn.close()


def test_p4_07_a_resolution_instance_twice_has_equal_results_with_different_ids(tmp_path: Path) -> None:
    (spec,) = schedule.build_schedule(CI_SEED, "resolve.mixed")
    runs = [
        runner.run_instance(spec, seed=CI_SEED, root=tmp_path / name, timeout=90, scenarios=None) for name in ("a", "b")
    ]
    for result in runs:
        assert result["status"] == "pass", result["detail"]
        assert result["steps"]["resolutions"], "the seeded plan must resolve at least one row"
    first, second = runs
    assert first["steps"]["resolutions"] == second["steps"]["resolutions"]
    assert first["steps"]["reconciliation"] == second["steps"]["reconciliation"]
    assert [r["state"] for r in first["rows"]] == [r["state"] for r in second["rows"]]
    assert metrics.outcome_digest([first]) == metrics.outcome_digest([second])
    ids_a, ids_b = _call_ids(tmp_path / "a"), _call_ids(tmp_path / "b")
    assert len(ids_a) == len(ids_b) == 5 and not set(ids_a) & set(ids_b)  # random per run, excluded from the digest
