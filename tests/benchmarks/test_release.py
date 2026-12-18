"""P4-70, P4-71, P4-72: packaging and release guards for the end of Phase 4 (version 0.4.0)."""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest
from benchmarks.chaos import report

import rewind

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
PLAN = DOCS / "PHASE_4_TEST_PLAN.md"
ACCEPTANCE = DOCS / "PHASE_4_ACCEPTANCE.md"
# Built from pieces so that this file does not contain the terms it forbids elsewhere.
FORBIDDEN = re.compile("|".join(["cla" + "ude", "anthro" + "pic", "ai-gener" + "ated", "copi" + "lot"]), re.IGNORECASE)
NEGATION = re.compile(r"\b(no|not|never|cannot|without|does not|do not|makes no|neither|nor|isn't|is not)\b", re.I)
LABELLED_RUN = re.compile(r"^[A-Za-z][\w .-]*, Python \d+\.\d+\.\d+, SQLite \d+\.\d+\.\d+, commit [0-9a-f]{7,40}\b")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _pyproject() -> dict[str, object]:
    return tomllib.loads(_text(ROOT / "pyproject.toml"))


def test_p4_70_the_wheel_is_built_from_src_only() -> None:
    packages = _pyproject()["tool"]["setuptools"]["packages"]["find"]  # type: ignore[index]
    assert packages["where"] == ["src"]
    assert not (ROOT / "src" / "benchmarks").exists()
    assert "benchmarks" not in str(_pyproject()["tool"]["setuptools"].get("package-data", {}))  # type: ignore[attr-defined]
    assert not (ROOT / "MANIFEST.in").exists() or "benchmarks" not in _text(ROOT / "MANIFEST.in")


def test_p4_70_a_built_wheel_has_no_benchmark_file(tmp_path: Path) -> None:
    if importlib.util.find_spec("build") is None:
        pytest.skip("the build package is not installed; the CI wheel smoke test builds the wheel")
    done = subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(tmp_path), str(ROOT)],
        capture_output=True,
        text=True,
        check=False,
    )
    if done.returncode != 0:
        pytest.skip(f"the wheel could not be built offline in this environment: {done.stderr[-200:]}")
    (wheel,) = tmp_path.glob("*.whl")
    names = zipfile.ZipFile(wheel).namelist()
    assert names and not [n for n in names if n.startswith(("benchmarks/", "tests/"))], names


def test_p4_70_ci_lints_the_benchmark_path() -> None:
    ci = _text(ROOT / ".github" / "workflows" / "ci.yml")
    assert "ruff check src tests examples benchmarks" in ci
    assert "ruff format --check src tests examples benchmarks" in ci
    assert "python -m mypy" in ci  # mypy stays on src only (UD-42): its scope is pyproject's `files`
    assert _pyproject()["tool"]["mypy"]["files"] == ["src"]  # type: ignore[index]


def test_p4_71_version_is_the_current_release_in_both_places() -> None:
    """Was 0.4.0 at the Phase 4 release; then 0.5.0 (P5-72); the Phase 6 release (0.6.0) updates the expected string (P6-12)."""

    meta = _pyproject()["project"]
    assert meta["version"] == "0.6.0"  # type: ignore[index]
    assert rewind.__version__ == "0.6.0"


def test_p4_71_changelog_and_readme_describe_phase_4() -> None:
    changelog, readme = _text(ROOT / "CHANGELOG.md"), _text(ROOT / "README.md")
    assert "Phase 4" in changelog and "0.4.0" in changelog
    for needle in ("python -m benchmarks.chaos", "docs/benchmark.md", "PHASE_4_ACCEPTANCE.md", "PHASE_4_SPEC.md"):
        assert needle in readme, needle
    assert "Phase 4" in readme and "0.4.0" in readme
    assert "makes no exactly-once claim" in readme.lower() or "does not provide exactly-once" in readme.lower()


def test_p4_71_phase_3_is_described_as_merged_everywhere() -> None:
    """Phase 3 was merged as PR #5: no current document may call it unmerged or put it on a branch."""

    stale = re.compile(r"not yet merged|unmerged|`phase-3` branch|phase-3 branch|on the .phase-3. branch", re.I)
    for path in (ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted(DOCS.glob("*.md"))):
        if path.name.startswith("PHASE_3_"):
            continue  # the Phase 3 records are history and say what was true when they were written
        for number, line in enumerate(_text(path).splitlines(), 1):
            if stale.search(line):
                pytest.fail(f"{path.name}:{number} calls Phase 3 unmerged: {line[:120]}")
    assert "#5" in _text(ROOT / "README.md")
    assert "merged as pull request #5" in _text(DOCS / "PHASE_3_ACCEPTANCE.md")  # history kept, status stated


def test_p4_71_benchmark_doc_carries_the_statements_and_the_commands() -> None:
    text = " ".join(_text(DOCS / "benchmark.md").split())
    for sentence in report.STATEMENTS:
        assert sentence in text, sentence
    for needle in ("python -m benchmarks.chaos --seed", "--list", "--force", "false_certainty", "lost_intent"):
        assert needle in text, needle
    for heading in ("## How to run", "## What each measure means", "## What this does not prove"):
        assert heading in _text(DOCS / "benchmark.md"), heading
    for line in _text(DOCS / "benchmark.md").splitlines():
        if re.search(r"exactly[- ]once", line, re.I):
            assert NEGATION.search(line), line


def test_p4_71_traceability_has_every_phase_4_requirement_and_test() -> None:
    traceability = _text(DOCS / "traceability.md")
    assert "## Phase 4 requirements to tests" in traceability
    for number in range(1, 20):
        assert re.search(rf"\| P4-R{number} \|", traceability), f"P4-R{number}"
    plan_ids = _plan_ids()
    for plan_id in plan_ids:
        assert plan_id in traceability, plan_id


def _plan_ids() -> list[str]:
    return sorted(set(re.findall(r"^\| (P4-\d{2}) \|", _text(PLAN), flags=re.MULTILINE)))


def test_p4_72_no_forbidden_term_anywhere_in_the_shipped_text() -> None:
    skipped = {"__pycache__", ".venv", ".git"}
    suffixes = {".py", ".md", ".yml", ".yaml", ".json", ".toml", ".txt", ".cfg"}
    hits = []
    targets = [ROOT / name for name in ("benchmarks", "src", "tests", "docs", "examples", "README.md", "CHANGELOG.md")]
    for target in targets:
        files = [target] if target.is_file() else [p for p in sorted(target.rglob("*")) if p.is_file()]
        for path in files:
            if skipped & set(path.parts) or path.suffix not in suffixes:
                continue
            for number, line in enumerate(_text(path).splitlines(), 1):
                if FORBIDDEN.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{number}")
    assert hits == []


def test_p4_72_acceptance_has_a_row_per_plan_id_and_every_result_cell_is_labelled() -> None:
    text = _text(ACCEPTANCE)
    rows = re.findall(r"^\| (P4-\d{2}) \|", text, flags=re.MULTILINE)
    assert sorted(set(rows)) == _plan_ids() and len(rows) == len(set(rows))
    checked = 0
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("| ") or not cells or not re.fullmatch(r"P4-\d{2}", cells[0]):
            continue
        for result in cells[-2:]:  # the local result and the other-platform result
            labelled = LABELLED_RUN.match(result) or result.startswith(("not run", "see the PR's CI run"))
            assert labelled, f"{cells[0]}: a result cell does not start with a labelled run or 'not run': {result[:80]}"
        checked += 1
    assert checked == len(_plan_ids())


def test_p4_72_acceptance_quotes_numbers_only_from_a_committed_report() -> None:
    text = _text(ACCEPTANCE)
    reports = sorted((ROOT / "benchmarks" / "reports").glob("*.json"))
    if not reports:
        pytest.skip("no committed report yet: the acceptance record quotes none")
    for path in reports:
        assert path.name in text, f"{path.name} is committed but not referenced by the acceptance record"
    assert "not run" in text and "see the PR's CI run" in text  # macOS and the other Pythons are not claimed
