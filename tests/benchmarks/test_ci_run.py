"""P4-60 and P4-61: the CI-sized run (template set ``ci``, fixed seed) through the same ``main()`` the CLI uses (H14).

Real subprocesses. The elapsed time is printed (visible with ``-rP`` or on failure), never asserted: it depends on the
machine, and a time limit would make the run depend on timing (spec P4-R15).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from benchmarks.chaos import __main__ as cli
from benchmarks.chaos import report, schedule

CI_SEED = 4
CAP = 60


@pytest.fixture(scope="module")
def ci_report(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out = tmp_path_factory.mktemp("ci-run") / "ci.json"
    started = time.monotonic()
    code = cli.main(["--seed", str(CI_SEED), "--scenarios", "ci", "--timeout", str(CAP), "--out", str(out)])
    print(f"P4-60 elapsed: {time.monotonic() - started:.1f}s for the ci set at seed {CI_SEED}")
    loaded: dict[str, Any] = json.loads(out.read_text())
    loaded["_exit_code"] = code
    loaded["_markdown"] = out.with_suffix(".md").read_text()
    return loaded


def test_p4_60_the_ci_set_passes_with_all_three_counts_at_zero(ci_report: dict[str, Any]) -> None:
    failing = [(i["id"], i["status"], i["detail"]) for i in ci_report["instances"] if i["status"] != "pass"]
    assert failing == []
    assert ci_report["_exit_code"] == 0 and ci_report["result"] == "pass"
    totals = ci_report["totals"]
    assert totals["false_certainty"] == 0 and totals["lost_intent"] == 0 and totals["duplicate_side_effects"] == 0
    assert totals["instances"]["harness_error"] == 0 and ci_report["harness_errors"] == []
    assert {i["measures"]["verify"] for i in ci_report["instances"]} == {"clean"}
    assert len(ci_report["instances"]) == len(schedule.CI_TEMPLATES)
    assert report.validate({k: v for k, v in ci_report.items() if not k.startswith("_")}) == []


def test_p4_60_not_run_lists_only_reasons_the_platform_explains(ci_report: dict[str, Any]) -> None:
    for entry in ci_report["not_run"]:
        explained = (
            entry == schedule.REAL_DISK_FULL or f"this platform is {schedule.platform_name()}" in entry["reason"]
        )
        assert explained, entry
    assert schedule.REAL_DISK_FULL in ci_report["not_run"]  # the ci set includes io.full
    assert all(i["status"] != "not_run" for i in ci_report["instances"])  # every ci template runs on this platform


def test_p4_61_the_report_of_the_ci_run_carries_the_statements(ci_report: dict[str, Any]) -> None:
    text = " ".join(ci_report["statements"]).lower()
    markdown = ci_report["_markdown"]
    for needle in ("no exactly-once claim", "not a proof", "local cooperative fake", "latency is informational"):
        assert needle in text, needle
        assert needle in markdown.lower(), needle
    for sentence in ci_report["statements"]:
        assert sentence in markdown
    assert "exactly-once guarantee" not in markdown.lower()


def test_p4_61_the_report_names_the_gap_instead_of_hiding_it(ci_report: dict[str, Any], tmp_path: Path) -> None:
    assert "io.real-disk-full" in ci_report["_markdown"]
    assert ci_report["provenance"]["scenarios"] == "ci" and ci_report["provenance"]["seed"] == CI_SEED
