"""The report layer (P4-R14, P4-R16): one data structure, rendered as JSON and as markdown.

Nothing here runs a scenario. It reads the outcome of ``runner.run_all``, adds provenance and totals, and writes the
two files. A figure for something that did not run is ``null`` and never a number; every total is a sum of instances
and is recomputed by ``validate`` (and by a test over every committed report).
"""

from __future__ import annotations

import copy
import json
import platform
import re
import sqlite3
import subprocess
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchmarks.chaos import runner
from rewind import __version__

SCHEMA = "rewind-chaos-report/1"
REPO = Path(__file__).resolve().parents[2]
EXECUTED = ("pass", "fail", "harness_error")
PROVENANCE_FIELDS = (
    "command", "seed", "scenarios", "rounds", "commit", "dirty", "os", "python", "sqlite", "rewind_version",
    "schedule_digest", "outcome_digest", "started_utc", "duration_s",
)  # fmt: skip
STATEMENTS = (
    "REWIND makes no exactly-once claim. An outcome that evidence cannot establish stays IN_DOUBT, and nothing is "
    "ever re-sent or retried automatically.",
    "Zero violations observed is not a proof. It means none was observed in the scenarios that ran, on this OS, "
    "Python and commit. It is not a score, not a comparison and not a target.",
    "Every scenario ran the real proxy as a subprocess against a local cooperative fake upstream that writes a "
    "receipt before it acts. It says nothing about a real server, a network or real power loss.",
    "Latency is informational. It is never a pass criterion and is shown only in its own section.",
)
STRONG = "strong"
FALLBACK = "CALL_ID_FALLBACK"
STRONG_LABEL = "strong (upstream-issued, contract-derived, client-supplied)"
_HASH = re.compile(r"[0-9a-f]{40}")


# --- provenance -------------------------------------------------------------------------------------------------


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False, timeout=30)


def git_state(repo: Path = REPO) -> dict[str, Any]:
    """``commit`` (40 hex or ``None`` with a reason) and ``dirty`` (``None`` when unknown)."""

    try:
        head = _git(repo, "rev-parse", "HEAD")
    except (OSError, subprocess.SubprocessError) as exc:
        return {"commit": None, "commit_reason": f"git not usable: {type(exc).__name__}", "dirty": None}
    commit = head.stdout.strip()
    if head.returncode != 0 or not _HASH.fullmatch(commit):
        return {"commit": None, "commit_reason": "not a git checkout", "dirty": None}
    status = _git(repo, "status", "--porcelain")
    return {"commit": commit, "commit_reason": None, "dirty": status.returncode != 0 or bool(status.stdout.strip())}


# --- totals -----------------------------------------------------------------------------------------------------


def _trust_group(row: Mapping[str, Any]) -> str:
    trust = row.get("business_key_trust")
    return FALLBACK if trust in (None, FALLBACK) else STRONG


def compute_totals(instances: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Sums over executed instances only: ``not_run`` instances and instances without measures add nothing."""

    executed = [i for i in instances if i["status"] in EXECUTED]
    status = Counter(i["status"] for i in executed)
    measured = [i["measures"] for i in executed if i["measures"].get("false_certainty") is not None]
    parts = [sum(m["false_certainty_parts"][k] for m in measured) for k in range(3)]
    calls = {FALLBACK: 0, STRONG: 0}
    duplicates = {FALLBACK: 0, STRONG: 0}
    unattributed = 0
    by_family: dict[str, dict[str, int]] = {}
    for instance in executed:
        rows = instance["rows"]
        groups = {_trust_group(r) for r in rows}
        for row in rows:
            calls[_trust_group(row)] += 1
        dup = (instance["measures"].get("duplicate_side_effects")) or 0
        if len(groups) == 1:
            duplicates[next(iter(groups))] += dup
        else:
            unattributed += dup  # no rows, or a mix: the count cannot be assigned to one group
        row = by_family.setdefault(
            instance["family"],
            {
                "instances": 0,
                "passed": 0,
                "false_certainty": 0,
                "lost_intent": 0,
                "duplicate_side_effects": 0,
                "in_doubt": 0,
            },
        )
        row["instances"] += 1
        row["passed"] += instance["status"] == "pass"
        for key in ("false_certainty", "lost_intent", "duplicate_side_effects", "in_doubt"):
            row[key] += instance["measures"].get(key) or 0
    return {
        "instances": {
            "executed": len(executed),
            "pass": status["pass"],
            "fail": status["fail"],
            "harness_error": status["harness_error"],
        },
        "false_certainty": sum(parts),
        "false_certainty_parts": parts,
        "lost_intent": sum(m["lost_intent"] for m in measured),
        "duplicate_side_effects": sum(m["duplicate_side_effects"] for m in measured),
        "in_doubt": sum(m["in_doubt"] for m in measured),
        "intents_sent": sum(len(i["steps"].get("client_replies", [])) for i in executed),
        "upstream_calls_after_fault": sum(i["steps"].get("upstream_calls_after_fault", 0) for i in executed),
        "rows": sum(len(i["rows"]) for i in executed),
        "dser_by_key_trust": {
            FALLBACK: {"calls": calls[FALLBACK], "duplicate_side_effects": duplicates[FALLBACK]},
            # An empty group is "not measured", never "zero duplicates": with the echo contract no call is strong.
            STRONG: {
                "calls": calls[STRONG],
                "duplicate_side_effects": duplicates[STRONG] if calls[STRONG] else None,
            },
            "unattributed_duplicate_side_effects": unattributed,
        },
        "by_family": dict(sorted(by_family.items())),
    }


# --- building ---------------------------------------------------------------------------------------------------


def _not_run_instances(outcome: Mapping[str, Any]) -> list[dict[str, Any]]:
    reasons = {str(n["template"]): str(n["reason"]) for n in outcome["not_run"]}
    executed = {str(i["id"]) for i in outcome["instances"]}
    skipped = []
    for entry in outcome["schedule"]:
        if entry["template"] in reasons and entry["id"] not in executed:
            skipped.append(
                {
                    "id": entry["id"],
                    "family": entry["family"],
                    "template": entry["template"],
                    "round": entry["round"],
                    "params": entry["params"],
                    "measures": dict(runner.NO_MEASURES),
                    "rows": [],
                    "steps": {},
                    "latency_ms": None,
                    "status": "not_run",
                    "detail": reasons[str(entry["template"])],
                }
            )
    return skipped


def build_report(
    outcome: Mapping[str, Any],
    *,
    command: Sequence[str],
    seed: int,
    scenarios: str,
    rounds: int,
    started_utc: str,
    duration_s: float,
    git: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    git = dict(git if git is not None else git_state())
    instances = [{k: v for k, v in i.items() if k != "volatile"} for i in copy.deepcopy(outcome["instances"])]
    instances += _not_run_instances(outcome)
    totals = compute_totals(instances)
    provenance: dict[str, Any] = {
        "command": list(command),
        "seed": seed,
        "scenarios": scenarios,
        "rounds": rounds,
        "commit": git["commit"],
        "dirty": git["dirty"],
        "os": platform.platform(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "rewind_version": __version__,
        "schedule_digest": outcome["schedule_digest"],
        "outcome_digest": outcome["outcome_digest"],
        "started_utc": started_utc,
        "duration_s": round(duration_s, 1),
    }
    if git["commit"] is None:
        provenance["commit_reason"] = git["commit_reason"]
    latency: dict[str, dict[str, float]] = {}
    for instance in instances:
        if instance["latency_ms"] is not None:
            slot = latency.setdefault(instance["family"], {"max": 0.0, "sum": 0.0})
            slot["max"] = max(slot["max"], instance["latency_ms"])
            slot["sum"] = round(slot["sum"] + instance["latency_ms"], 1)
    return {
        "schema": SCHEMA,
        "provenance": provenance,
        "result": outcome["result"],
        "instances": instances,
        "totals": totals,
        "not_run": list(outcome["not_run"]),
        "violations": [{"id": i["id"], "detail": i["detail"]} for i in instances if i["status"] == "fail"],
        "harness_errors": [{"id": i["id"], "detail": i["detail"]} for i in instances if i["status"] == "harness_error"],
        "statements": list(STATEMENTS),
        "informational": {"latency_ms_by_family": dict(sorted(latency.items()))},
    }


# --- checks -----------------------------------------------------------------------------------------------------


def validate(built: Mapping[str, Any]) -> list[str]:
    """Problems with a report's shape and sums; empty when it is consistent."""

    problems: list[str] = []
    if built.get("schema") != SCHEMA:
        problems.append(f"schema is {built.get('schema')!r}, expected {SCHEMA!r}")
    prov = built.get("provenance", {})
    problems += [f"provenance field {name!r} is missing" for name in PROVENANCE_FIELDS if name not in prov]
    commit = prov.get("commit")
    if commit is None:
        if not prov.get("commit_reason"):
            problems.append("provenance commit is null without a reason")
    elif not isinstance(commit, str) or not _HASH.fullmatch(commit):
        problems.append(f"provenance commit {commit!r} is not a 40-hex string")
    if built.get("statements") != list(STATEMENTS):
        problems.append("statements differ from the fixed sentences")
    instances = built.get("instances", [])
    for instance in instances:
        if instance["status"] == "not_run" and any(
            v is not None for k, v in instance["measures"].items() if k != "verify"
        ):
            problems.append(f"{instance['id']} is not_run but has measures")
    if compute_totals(instances) != built.get("totals"):
        problems.append("totals differ from the sums of the instances")
    return problems


def committable_problems(built: Mapping[str, Any], repo: Path = REPO) -> list[str]:
    """P4-R16: a report may be committed only if it came from a clean checkout at a commit in the history."""

    prov = built["provenance"]
    problems = list(validate(built))
    if prov.get("dirty") is not False:
        problems.append("provenance dirty is not false (the run was not from a clean checkout)")
    commit = prov.get("commit")
    if not commit:
        problems.append("provenance has no commit")
    elif _git(repo, "cat-file", "-e", f"{commit}^{{commit}}").returncode != 0:
        problems.append(f"commit {commit} is not in the repository history")
    return problems


# --- markdown ---------------------------------------------------------------------------------------------------


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(built: Mapping[str, Any]) -> str:
    prov = built["provenance"]
    totals = built["totals"]
    lines = ["# REWIND chaos benchmark report", "", f"schema: {built['schema']}", ""]
    lines += ["## Provenance", "", "| field | value |", "| --- | --- |"]
    for name in PROVENANCE_FIELDS:
        value = " ".join(prov[name]) if name == "command" else prov[name]
        lines.append(f"| {name} | {_cell(value)} |")
    if prov.get("commit_reason"):
        lines.append(f"| commit_reason | {_cell(prov['commit_reason'])} |")
    lines += ["", f"result: {built['result']}", "", "## What this result does and does not show", ""]
    lines += [f"- {sentence}" for sentence in built["statements"]]
    states = totals["instances"]
    lines += ["", "## Totals", "", "| measure | value |", "| --- | --- |"]
    lines += [f"| instances executed | {states['executed']} |"]
    lines += [f"| instances {name} | {states[name]} |" for name in EXECUTED]
    for key in ("false_certainty", "lost_intent", "duplicate_side_effects", "in_doubt", "intents_sent", "rows"):
        lines.append(f"| {key} | {totals[key]} |")
    lines.append(f"| upstream_calls_after_fault | {totals['upstream_calls_after_fault']} |")
    a, b, c = totals["false_certainty_parts"]
    lines += [
        "",
        f"false_certainty parts: client result without a journal row {a}; observed without an upstream receipt {b}; "
        f"resolved row changed {c}. in_doubt is compared with each scenario's expected count, not driven to zero.",
        "",
        "## Duplicate side effects by business key trust",
        "",
        "| group | calls | duplicate_side_effects |",
        "| --- | --- | --- |",
    ]
    dser = totals["dser_by_key_trust"]
    lines.append(f"| {FALLBACK} | {dser[FALLBACK]['calls']} | {dser[FALLBACK]['duplicate_side_effects']} |")
    strong = dser[STRONG]
    measured = "not measured" if strong["duplicate_side_effects"] is None else strong["duplicate_side_effects"]
    lines.append(f"| {STRONG_LABEL} | {strong['calls']} | {measured} |")
    lines += ["", f"duplicates not attributable to one group: {dser['unattributed_duplicate_side_effects']}", ""]
    lines += [
        "## Per family",
        "",
        "| family | instances | passed | false_certainty | lost_intent | duplicate_side_effects | in_doubt |",
    ]
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for family, row in totals["by_family"].items():
        lines.append(
            f"| {family} | {row['instances']} | {row['passed']} | {row['false_certainty']} | {row['lost_intent']} "
            f"| {row['duplicate_side_effects']} | {row['in_doubt']} |"
        )
    lines += ["", "## Not run", ""]
    lines += [f"- `{n['template']}`: {_cell(n['reason'])}" for n in built["not_run"]] or ["- nothing"]
    lines += ["", "## Violations and harness errors", ""]
    problems = [f"- violation `{v['id']}`: {_cell(v['detail'])}" for v in built["violations"]]
    problems += [f"- harness error `{e['id']}`: {_cell(e['detail'])}" for e in built["harness_errors"]]
    lines += problems or ["- none"]
    lines += ["", "## Reproduce", "", "```", " ".join(prov["command"]), "```", ""]
    lines += [
        "## Informational (never a pass criterion)",
        "",
        "| family | latency_ms max | latency_ms sum |",
        "| --- | --- | --- |",
    ]
    for family, slot in built["informational"]["latency_ms_by_family"].items():
        lines.append(f"| {family} | {slot['max']} | {slot['sum']} |")
    return "\n".join(lines) + "\n"


# --- writing ----------------------------------------------------------------------------------------------------


def write_outputs(built: Mapping[str, Any], out: Path, markdown: Path | None, *, force: bool) -> Path:
    """Write the JSON and the markdown. Refuses an existing file unless ``force`` (UD-39); returns the markdown path."""

    md_path = markdown if markdown is not None else out.with_suffix(".md")
    if not force:
        for path in (out, md_path):
            if path.exists():
                raise FileExistsError(f"{path} exists; use --force to replace it")
    out.write_text(json.dumps(built, indent=2, sort_keys=True) + "\n")
    md_path.write_text(render_markdown(built))
    return md_path
