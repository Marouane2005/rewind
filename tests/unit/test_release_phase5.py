"""P5-70, P5-71, P5-72: release guards for the end of Phase 5 (version 0.5.0)."""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

import rewind

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
SPEC = DOCS / "PHASE_5_SPEC.md"
PLAN = DOCS / "PHASE_5_TEST_PLAN.md"
ACCEPTANCE = DOCS / "PHASE_5_ACCEPTANCE.md"
PHASE_4_MERGE = "6395c2c"
PHASE_5_MERGE = "236f9f1"  # Phase 5 ends here; later phases list their own test changes (P6-11)
ADOPTED = (
    "Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review"
)
# Built from pieces so that this file does not contain the terms it forbids elsewhere.
FORBIDDEN = re.compile("|".join(["cla" + "ude", "anthro" + "pic", "ai-gener" + "ated", "copi" + "lot"]), re.IGNORECASE)
LABELLED_RUN = re.compile(r"^Linux, Python \d+\.\d+\.\d+, SQLite \d+\.\d+\.\d+, commit [0-9a-f]{7,40}: ")


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _flat(path: Path) -> str:
    return " ".join(_text(path).split())


def _plan_ids() -> list[str]:
    return sorted(set(re.findall(r"^\| (P5-\d{2}) \|", _text(PLAN), flags=re.MULTILINE)))


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


# --- P5-70 -----------------------------------------------------------------------------------------------


def test_p5_70_version_is_the_current_release_in_both_places_and_the_description() -> None:
    """Was 0.5.0 at the Phase 5 release; the Phase 6 release (0.6.0) updates the expected string (P6-12)."""

    meta = tomllib.loads(_text(ROOT / "pyproject.toml"))["project"]
    assert meta["version"] == "0.6.0"
    assert rewind.__version__ == "0.6.0"
    assert "compensation" in meta["description"].lower()


def test_p5_70_acceptance_has_one_row_per_plan_id_with_labelled_results() -> None:
    plan_ids = _plan_ids()
    assert len(plan_ids) >= 60
    rows = [line for line in _text(ACCEPTANCE).splitlines() if re.match(r"^\| P5-\d{2} \|", line)]
    ids = [_cells(line)[0] for line in rows]
    assert sorted(ids) == plan_ids, sorted(set(plan_ids) ^ set(ids))
    assert len(ids) == len(set(ids)), "an id has two rows"
    for line in rows:
        cells = _cells(line)
        local, other = cells[-2], cells[-1]
        assert LABELLED_RUN.match(local) or local.startswith("not run"), f"{cells[0]}: {local[:80]}"
        assert other.startswith(("see the PR's CI run", "not run")), f"{cells[0]}: {other[:80]}"
        if re.search(r"\bpass\b", local):
            assert not re.search(r"\b0 passed\b", local), f"{cells[0]} claims a pass with nothing passed"


def test_p5_70_acceptance_lists_every_requirement_and_says_what_did_not_run() -> None:
    text = _text(ACCEPTANCE)
    for number in range(1, 21):
        assert re.search(rf"\| P5-R{number} \|", text), f"P5-R{number}"
    for number in range(45, 55):
        assert f"UD-{number}" in text, f"UD-{number}"
    flat = _flat(ACCEPTANCE)
    assert "not run" in flat and "see the PR's CI run" in flat
    assert "macOS" in flat and "Python 3.11" in flat and "3.13" in flat
    assert re.search(r"owner has not reviewed", flat)


def test_p5_70_readme_and_changelog_describe_the_phase() -> None:
    readme, changelog = _flat(ROOT / "README.md"), _flat(ROOT / "CHANGELOG.md")
    assert "Phase 5" in readme and "0.5.0" in readme
    for command in ("plan", "run", "resolve", "supplement", "list"):
        assert f"rewind compensation {command}" in readme, command
    assert "rewind report compensation" in readme
    assert "New journals are schema version 4" in readme
    assert "Phase 5" in changelog and "0.5.0" in changelog and "schema version 4" in changelog
    assert "makes no exactly-once claim" in readme.lower() or "does not provide exactly-once" in readme.lower()


def test_p5_70_new_docs_are_linked_from_the_readme() -> None:
    readme = _text(ROOT / "README.md")
    for name in ("PHASE_5_SPEC.md", "PHASE_5_TEST_PLAN.md", "PHASE_5_ACCEPTANCE.md"):
        assert (DOCS / name).is_file(), name
        assert f"docs/{name}" in readme, name
    assert "docs/operations.md#running-a-compensation" in readme


def test_p5_70_operations_walks_an_operator_through_a_compensation() -> None:
    text = _text(DOCS / "operations.md")
    assert "## Running a compensation" in text
    section = text.split("## Running a compensation", 1)[1].split("\n## ", 1)[0]
    for needle in (
        "rewind compensation plan",
        "rewind compensation run",
        "rewind compensation resolve",
        "rewind compensation supplement",
        "rewind compensation list",
        "rewind report compensation",
        "--source",
        "IN_DOUBT",
        "TRANSPORT_LOST",
        "restart classification:",
    ):
        assert needle in section, needle
    flat = " ".join(section.split())
    for code in ("`0`", "`1`", "`2`"):
        assert code in flat, code
    assert "never retried" in flat.lower() or "never re-sent" in flat.lower()


def test_p5_70_contract_schema_and_migration_docs_describe_version_4() -> None:
    contract = _text(DOCS / "contract-format.md")
    assert "## Compensation" in contract
    for needle in ("compensation:", "tool:", "arguments:", "success_rule", "partial_rule", "path", "const", "logic"):
        assert needle in contract, needle
    schema = _text(DOCS / "schema.md")
    assert "## Version 4" in schema and "compensation_events" in schema
    for invariant in ("I17", "I24"):
        assert invariant in schema, invariant
    migration = _text(DOCS / "migration.md")
    assert migration.startswith("# Migrating a journal to version 4")
    assert "## Version 3 to version 4" in migration and ".v3-backup-" in migration


def test_p5_70_traceability_has_every_phase_5_requirement_and_test() -> None:
    text = _text(DOCS / "traceability.md")
    assert "## Phase 5 requirements to tests" in text
    section = text.split("## Phase 5 requirements to tests", 1)[1]
    for number in range(1, 21):
        assert re.search(rf"\| P5-R{number} \|", section), f"P5-R{number}"
    for plan_id in _plan_ids():
        assert plan_id in section, plan_id


# --- P5-71 -----------------------------------------------------------------------------------------------


def test_p5_71_no_forbidden_term_in_the_shipped_text() -> None:
    suffixes = {".py", ".md", ".yml", ".yaml", ".json", ".toml", ".txt", ".cfg"}
    hits = []
    for name in ("src", "tests", "docs", "examples", "README.md", "CHANGELOG.md"):
        target = ROOT / name
        files = [target] if target.is_file() else sorted(p for p in target.rglob("*") if p.is_file())
        for path in files:
            if "__pycache__" in path.parts or path.suffix not in suffixes:
                continue
            for number, line in enumerate(_text(path).splitlines(), 1):
                if FORBIDDEN.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{number}")
    assert hits == []


def test_p5_71_every_decision_row_carries_the_adopted_status() -> None:
    section = _text(SPEC).split("## 13. Decisions", 1)[1].split("\n## ", 1)[0]
    rows = [line for line in section.splitlines() if re.match(r"^\| UD-\d+ \|", line)]
    assert [_cells(row)[0] for row in rows] == [f"UD-{n}" for n in range(45, 55)]
    for row in rows:
        assert ADOPTED in row, _cells(row)[0]


def test_p5_71_no_document_says_the_owner_reviewed_an_item() -> None:
    """Phase 5 documents, and any line naming a Phase 5 decision, never claim an owner review.

    The Phase 2 spec records approvals the owner did give (UD-5, UD-7, UD-9 on 2026-11-26); those lines are history.
    """

    claim = re.compile(r"owner (has )?(reviewed|approved)|(reviewed|approved) by the owner", re.IGNORECASE)
    phase_5_decision = re.compile(r"\bUD-(4[5-9]|5[0-4])\b")
    phase_5_docs = {ROOT / "README.md", ROOT / "CHANGELOG.md", *DOCS.glob("PHASE_5_*.md")}
    for path in (ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted(DOCS.rglob("*.md"))):
        for number, line in enumerate(_text(path).splitlines(), 1):
            if path not in phase_5_docs and not phase_5_decision.search(line):
                continue
            for match in claim.finditer(line):
                before = line[max(0, match.start() - 24) : match.start()]
                assert re.search(r"\b(no|not|never)\b", before, re.I), f"{path.name}:{number}: {line[:120]}"


# --- P5-72 -----------------------------------------------------------------------------------------------


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout


def test_p5_72_every_earlier_test_file_changed_by_phase_5_is_named_in_the_acceptance_record() -> None:
    for commit in (PHASE_4_MERGE, PHASE_5_MERGE):
        if _git("rev-parse", "--verify", f"{commit}^{{commit}}") is None:
            pytest.skip("not a git checkout that contains the Phase 4 and Phase 5 merge commits")
    status = _git("diff", "--name-status", PHASE_4_MERGE, PHASE_5_MERGE, "--", "tests") or ""
    changed = [line.split("\t")[-1] for line in status.splitlines() if line.startswith("M\t")]
    changed = [path for path in changed if Path(path).name.startswith("test_")]
    assert changed, "Phase 5 updated earlier test files (spec section 10); the diff should show them"
    record = _text(ACCEPTANCE)
    missing = [path for path in changed if path not in record]
    assert missing == [], missing
