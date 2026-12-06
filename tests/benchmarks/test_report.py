"""P4-40 to P4-45: the report layer (JSON and markdown from one data structure, honest records).

One small real run (``control.clean``) is recorded once and reused; the not-run, violation and trust-group cases are
built by hand from that record, so nothing here depends on timing.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from benchmarks.chaos import report, runner, schedule

REPO = Path(__file__).resolve().parents[2]
PROVENANCE = (
    "command", "seed", "scenarios", "rounds", "commit", "dirty", "os", "python", "sqlite",
    "rewind_version", "schedule_digest", "outcome_digest", "started_utc", "duration_s",
)  # fmt: skip


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return runner.run_all(4, "control.clean", 1, timeout=60, workdir=tmp_path_factory.mktemp("rec"))


def _build(outcome: dict[str, Any], **extra: Any) -> dict[str, Any]:
    git = extra.pop("git", {"commit": "a" * 40, "commit_reason": None, "dirty": False})
    return report.build_report(
        outcome,
        command=["python", "-m", "benchmarks.chaos", "--seed", "4", "--out", "x.json"],
        seed=4,
        scenarios=extra.pop("scenarios", "control.clean"),
        rounds=1,
        started_utc="2026-12-06T00:00:00Z",
        duration_s=1.5,
        git=git,
        **extra,
    )


def test_p4_40_report_has_schema_and_every_provenance_field(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    assert built["schema"] == "rewind-chaos-report/1"
    assert set(PROVENANCE) <= set(built["provenance"])
    prov = built["provenance"]
    assert prov["schedule_digest"] == recorded["schedule_digest"]
    assert prov["outcome_digest"] == recorded["outcome_digest"]
    assert re.fullmatch(r"[0-9a-f]{40}", prov["commit"]) and prov["dirty"] is False
    assert prov["python"] and prov["sqlite"] and prov["os"] and prov["rewind_version"]
    assert report.validate(built) == []


def test_p4_40_commit_is_null_with_a_reason_when_not_a_checkout(recorded: dict[str, Any], tmp_path: Path) -> None:
    git = report.git_state(tmp_path)  # a directory that is not a repository
    assert git["commit"] is None and git["commit_reason"] and git["dirty"] is None
    built = _build(recorded, git=git)
    assert built["provenance"]["commit"] is None and built["provenance"]["commit_reason"]
    assert report.validate(built) == []
    here = report.git_state(REPO)
    assert re.fullmatch(r"[0-9a-f]{40}", str(here["commit"])) and isinstance(here["dirty"], bool)


def test_p4_40_validate_names_a_missing_provenance_field(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    del built["provenance"]["sqlite"]
    assert any("sqlite" in problem for problem in report.validate(built))
    built = _build(recorded)
    built["provenance"]["commit"] = "not-a-hash"
    assert report.validate(built)


def _numbers(text: str) -> list[str]:
    return re.findall(r"\d+", text)


def test_p4_41_markdown_prints_the_numbers_of_the_json(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    markdown = report.render_markdown(built)
    parsed = json.loads(json.dumps(built))
    assert parsed == built
    totals = built["totals"]
    for key in ("false_certainty", "lost_intent", "duplicate_side_effects", "in_doubt", "intents_sent", "rows"):
        assert f"| {key} | {totals[key]} |" in markdown, key
    for family, row in totals["by_family"].items():
        expected = f"| {family} | {row['instances']} | {row['passed']} | {row['false_certainty']} |"
        assert expected in markdown
    assert f"result: {built['result']}" in markdown
    for sentence in built["statements"]:
        assert sentence in markdown
    for field in ("commit", "seed", "schedule_digest", "outcome_digest"):
        assert str(built["provenance"][field]) in markdown
    assert "python -m benchmarks.chaos --seed 4" in markdown  # the reproduce command


def test_p4_41_latency_appears_only_under_informational(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    markdown = report.render_markdown(built)
    for sentence in built["statements"]:  # the statements themselves say latency is informational
        markdown = markdown.replace(sentence, "")
    head, _, informational = markdown.partition("## Informational")
    assert informational and "latency" in informational.lower()
    assert "latency" not in head.lower()
    assert "latency_ms" not in built["totals"]
    assert set(built["informational"]["latency_ms_by_family"]) == {"control"}


def test_p4_42_totals_equal_the_sums_of_the_instances(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    assert report.compute_totals(built["instances"]) == built["totals"]
    totals = built["totals"]
    assert totals["instances"] == {"executed": 1, "pass": 1, "fail": 0, "harness_error": 0}
    assert totals["intents_sent"] >= 1 and totals["rows"] >= 1
    sent = sum(len(i["steps"]["client_replies"]) for i in built["instances"])
    assert totals["intents_sent"] == sent
    tampered = copy.deepcopy(built)
    tampered["totals"]["lost_intent"] = 3
    assert any("totals" in problem for problem in report.validate(tampered))


def test_p4_42_dser_is_split_by_key_trust_and_the_strong_group_has_zero_calls(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    dser = built["totals"]["dser_by_key_trust"]
    assert dser["CALL_ID_FALLBACK"]["calls"] == built["totals"]["rows"]
    assert dser["CALL_ID_FALLBACK"]["duplicate_side_effects"] == 0
    strong = dser["strong"]
    assert strong["calls"] == 0 and strong["duplicate_side_effects"] is None  # empty, not "zero duplicates"
    markdown = report.render_markdown(built)
    assert "| strong (upstream-issued, contract-derived, client-supplied) | 0 | not measured |" in markdown


def test_p4_42_a_strong_trust_row_moves_into_the_strong_group(recorded: dict[str, Any]) -> None:
    changed = copy.deepcopy(recorded)
    changed["instances"][0]["rows"][0]["business_key_trust"] = "CLIENT_SUPPLIED_KEY"
    dser = report.compute_totals(changed["instances"])["dser_by_key_trust"]
    assert dser["strong"]["calls"] == 1 and dser["strong"]["duplicate_side_effects"] == 0


def test_p4_43_not_run_templates_have_null_measures_and_no_total(recorded: dict[str, Any]) -> None:
    outcome = copy.deepcopy(recorded)
    outcome["not_run"] = [{"template": "control.clean", "reason": "needs linux; this platform is darwin"}]
    outcome["instances"] = []  # the runner skipped it
    built = _build(outcome)
    skipped = [i for i in built["instances"] if i["status"] == "not_run"]
    assert [i["template"] for i in skipped] == ["control.clean"]
    assert all(v is None for k, v in skipped[0]["measures"].items() if k != "verify")
    assert skipped[0]["measures"]["verify"] == "not_run"
    assert built["not_run"] == outcome["not_run"]
    assert built["totals"]["instances"]["executed"] == 0
    assert built["totals"]["intents_sent"] == 0 and built["totals"]["rows"] == 0
    assert (
        built["totals"]["false_certainty"] == 0
        and built["totals"]["dser_by_key_trust"]["CALL_ID_FALLBACK"]["calls"] == 0
    )
    assert report.validate(built) == []
    assert "needs linux" in report.render_markdown(built)


def test_p4_43_the_real_disk_full_gap_is_listed_not_counted() -> None:
    built = _build(_empty("io-error"), scenarios="io-error")
    assert built["not_run"] == [schedule.REAL_DISK_FULL]
    assert built["totals"]["instances"]["executed"] == 0
    assert "io.real-disk-full" in report.render_markdown(built)


def _empty(spec: str) -> dict[str, Any]:
    sched = schedule.build_schedule(4, spec, 1)
    from benchmarks.chaos import metrics

    return {
        "schedule": sched,
        "schedule_digest": metrics.schedule_digest(sched),
        "instances": [],
        "outcome_digest": metrics.outcome_digest([]),
        "not_run": schedule.not_run(schedule.select(spec)),
        "result": "pass",
    }


def test_a_violation_and_a_harness_error_are_named_in_the_report(recorded: dict[str, Any]) -> None:
    outcome = copy.deepcopy(recorded)
    base = outcome["instances"][0]
    bad = copy.deepcopy(base)
    bad.update({"id": "kill.CP3#0", "status": "fail", "detail": "measures: lost_intent 1"})
    bad["measures"]["lost_intent"] = 1
    broken = copy.deepcopy(base)
    broken.update({"id": "slow.eof#0", "status": "harness_error", "detail": "timed out in step: restart"})
    outcome["instances"] = [base, bad, broken]
    outcome["result"] = "harness_error"
    built = _build(outcome)
    assert built["result"] == "harness_error"
    assert built["totals"]["lost_intent"] == 1
    assert built["totals"]["instances"] == {"executed": 3, "pass": 1, "fail": 1, "harness_error": 1}
    assert built["violations"] == [{"id": "kill.CP3#0", "detail": "measures: lost_intent 1"}]
    assert built["harness_errors"] == [{"id": "slow.eof#0", "detail": "timed out in step: restart"}]
    markdown = report.render_markdown(built)
    assert "kill.CP3#0" in markdown and "slow.eof#0" in markdown


def test_the_report_carries_no_host_paths_or_pids(recorded: dict[str, Any]) -> None:
    built = _build(recorded)
    assert all("volatile" not in i for i in built["instances"])
    text = json.dumps(built)
    assert tempfile.gettempdir() not in text and "rewind-chaos-2" not in text  # the temporary root of the run
    assert "journal.sqlite" not in text


def test_statements_deny_exactly_once_and_say_what_zero_means(recorded: dict[str, Any]) -> None:
    text = " ".join(_build(recorded)["statements"]).lower()
    assert "no exactly-once claim" in text
    assert "not a proof" in text and "zero" in text
    assert "local" in text and "cooperative" in text
    assert "latency" in text and "informational" in text


# --- P4-44 and P4-45 -------------------------------------------------------------------------------------------


def test_p4_44_write_refuses_an_existing_file_without_force(recorded: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / "r.json"
    out.write_text("keep")
    with pytest.raises(FileExistsError):
        report.write_outputs(_build(recorded), out, None, force=False)
    assert out.read_text() == "keep"
    assert not out.with_suffix(".md").exists()
    report.write_outputs(_build(recorded), out, None, force=True)
    assert json.loads(out.read_text())["schema"] == "rewind-chaos-report/1"
    assert out.with_suffix(".md").read_text().startswith("# ")


def test_p4_44_markdown_path_defaults_to_the_json_path_with_md(recorded: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / "run.json"
    md = tmp_path / "other.md"
    report.write_outputs(_build(recorded), out, md, force=False)
    assert md.exists() and not out.with_suffix(".md").exists()


def _committed_reports() -> list[Path]:
    return sorted((REPO / "benchmarks" / "reports").glob("*.json"))


def _commit_exists(commit: str) -> bool:
    done = subprocess.run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=REPO, capture_output=True, check=False)
    return done.returncode == 0


def test_p4_45_every_committed_report_is_valid_clean_and_in_history() -> None:
    files = _committed_reports()
    if not files:
        pytest.skip("no committed report")
    for path in files:
        loaded = json.loads(path.read_text())
        assert report.validate(loaded) == [], path.name
        assert report.committable_problems(loaded, REPO) == [], path.name
        prov = loaded["provenance"]
        assert prov["dirty"] is False, f"{path.name} was produced from a dirty checkout"
        assert _commit_exists(prov["commit"]), f"{path.name}: commit not in history"
        assert report.compute_totals([i for i in loaded["instances"] if i["status"] != "not_run"]) == loaded["totals"]


def test_p4_45_a_dirty_or_unknown_commit_report_is_rejected(recorded: dict[str, Any]) -> None:
    head = str(report.git_state(REPO)["commit"])
    dirty = _build(recorded, git={"commit": head, "commit_reason": None, "dirty": True})
    assert any("dirty" in p for p in report.committable_problems(dirty, REPO))
    unknown = _build(recorded, git={"commit": None, "commit_reason": "not a git checkout", "dirty": None})
    assert any("commit" in p for p in report.committable_problems(unknown, REPO))
    missing = _build(recorded, git={"commit": "b" * 40, "commit_reason": None, "dirty": False})
    assert any("history" in p for p in report.committable_problems(missing, REPO))
    clean = _build(recorded, git={"commit": head, "commit_reason": None, "dirty": False})
    assert report.committable_problems(clean, REPO) == []
