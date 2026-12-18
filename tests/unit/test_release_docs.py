"""Release and documentation guards: the end of Phase 2 (spec section 9, plan sections 6 and 8) and P3-70 (Phase 3)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import rewind

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"

# A line that mentions the phrase must also say that REWIND does not provide it.
NEGATION = re.compile(
    r"\b(no|none|not|never|cannot|can't|without|does not|do not|makes no|neither|nor|isn't|is not)\b",
    re.IGNORECASE,
)
PHRASE = re.compile(r"exactly[- ]once", re.IGNORECASE)


def _plan_ids() -> list[str]:
    text = (DOCS / "PHASE_2_TEST_PLAN.md").read_text(encoding="utf-8")
    return sorted(set(re.findall(r"^\| (P2-\d{2}) \|", text, flags=re.MULTILINE)))


def test_version_is_the_current_release_everywhere() -> None:
    """Phase 2 guard (was 0.2.0, 0.3.0, 0.4.0, 0.5.0), updated at the Phase 6 release (0.6.0); P3-70 covers the rest."""

    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert meta["version"] == "0.6.0"
    assert rewind.__version__ == meta["version"]
    description = meta["description"].lower()
    assert "phase 1" not in description
    assert "durable journal" in description


def test_acceptance_record_lists_every_test_plan_id() -> None:
    """Test plan section 6, item 5: the acceptance record has one row for every P2 test."""

    ids = _plan_ids()
    assert len(ids) >= 60
    acceptance = (DOCS / "PHASE_2_ACCEPTANCE.md").read_text(encoding="utf-8")
    rows = set(re.findall(r"^\| (P2-\d{2}) \|", acceptance, flags=re.MULTILINE))
    assert sorted(rows) == ids


def test_acceptance_records_the_macos_ci_run_and_keeps_skips_as_skips() -> None:
    acceptance = (DOCS / "PHASE_2_ACCEPTANCE.md").read_text(encoding="utf-8")
    assert "verified by CI: pending" not in acceptance
    assert "47568194616" in acceptance
    assert "These are skips, not passes" in acceptance
    assert "skipped by design" in acceptance
    assert "UD-22" in acceptance
    for decision in range(1, 23):
        assert f"UD-{decision}" in acceptance


def test_exactly_once_is_only_ever_denied() -> None:
    """Spec section 6.2: every mention of the phrase says REWIND does not provide it."""

    paths = [ROOT / "README.md", ROOT / "CHANGELOG.md", *sorted(DOCS.rglob("*.md"))]
    offenders: list[str] = []
    for path in paths:
        lines = path.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, start=1):
            if not PHRASE.search(line):
                continue
            window = " ".join(lines[max(0, number - 2) : number + 1])
            if not NEGATION.search(window):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []


def test_new_user_docs_exist_and_are_linked_from_readme() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in ("durability.md", "migration.md", "PHASE_2_ACCEPTANCE.md", "PHASE_3_ACCEPTANCE.md"):
        assert (DOCS / name).is_file()
        assert f"docs/{name}" in readme


# --- P3-70 -----------------------------------------------------------------------------------------------


def _p3_plan_ids() -> list[str]:
    text = (DOCS / "PHASE_3_TEST_PLAN.md").read_text(encoding="utf-8")
    return sorted(set(re.findall(r"^\| (P3-\d{2}) \|", text, flags=re.MULTILINE)))


def _p3_rows() -> dict[str, list[str]]:
    text = (DOCS / "PHASE_3_ACCEPTANCE.md").read_text(encoding="utf-8")
    rows: dict[str, list[str]] = {}
    for line in text.splitlines():
        match = re.match(r"^\| (P3-\d{2}) \|", line)
        if match:
            rows[match.group(1)] = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return rows


def test_p3_70_version_and_description() -> None:
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert meta["version"] == "0.6.0"
    assert rewind.__version__ == meta["version"]
    assert "reconciliation" in meta["description"].lower()
    assert "0.2.0" not in (ROOT / "src" / "rewind" / "__init__.py").read_text(encoding="utf-8")


def test_p3_70_acceptance_has_one_row_for_every_plan_id() -> None:
    ids = _p3_plan_ids()
    assert len(ids) >= 50
    assert sorted(_p3_rows()) == ids


def test_p3_70_acceptance_has_no_pass_for_a_test_that_did_not_run() -> None:
    """A row may say ``pass`` only if tests back it; the CI column never claims a result."""

    for test_id, cells in _p3_rows().items():
        assert len(cells) == 6, test_id
        _id, _what, where, _platforms, local, ci = cells
        assert local.startswith(("pass", "not run", "skipped")), (test_id, local)
        if local.startswith("pass"):
            assert where != "none" and re.search(r"\(\d+\)", where), (test_id, where)
        else:
            assert "not run" in local or "skipped" in local
        assert ci.startswith(("see the PR's CI run", "not run")), (test_id, ci)
        assert "pass" not in ci.lower().replace("not a pass", ""), (test_id, ci)


def test_p3_70_acceptance_states_what_ran_and_what_did_not() -> None:
    acceptance = (DOCS / "PHASE_3_ACCEPTANCE.md").read_text(encoding="utf-8")
    assert "see the PR's CI run" in acceptance
    assert "not run" in acceptance
    assert "macOS" in acceptance and "Python 3.11" in acceptance and "3.13" in acceptance
    assert "These are skips, not passes" in acceptance
    assert "Adopted (recommended option), owner instruction 2026-12-06" in acceptance
    for decision in (2, 13, 14, 15, 23, 24, 25, 26, 27, 28, 29):
        assert f"UD-{decision}" in acceptance
    assert "P3-71" in acceptance and "spec section 10" in acceptance


def test_p3_70_plan_header_no_longer_says_no_test_exists() -> None:
    plan = (DOCS / "PHASE_3_TEST_PLAN.md").read_text(encoding="utf-8")
    assert "No test exists yet" not in plan


def test_p3_70_readme_and_changelog_describe_the_phase() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for text in (readme, changelog):
        for needle in ("journal in-doubt", "journal resolve", "report reconciliation", "UD-15", "OPERATOR_RESOLVED"):
            assert needle in text, needle
    assert "Phase 3 is implemented" in readme
    assert "not a production deployment" in readme
    assert "0.3.0" in changelog and "schema version 3" in changelog
    # The known gaps stay visible.
    assert "epoch" in readme and "epoch" in changelog
    for name in ("PHASE_3_SPEC.md", "PHASE_3_TEST_PLAN.md", "PHASE_3_ACCEPTANCE.md"):
        assert f"docs/{name}" in readme, name


def test_p3_70_operations_explains_reconciliation_with_an_example() -> None:
    operations = (DOCS / "operations.md").read_text(encoding="utf-8")
    assert "## Reconciling an IN_DOUBT call" in operations
    for needle in ("journal in-doubt", "journal resolve", "--supersede", "CONFIRMED_NOT_APPLIED", "re-send"):
        assert needle in operations, needle
    schema = (DOCS / "schema.md").read_text(encoding="utf-8")
    assert "## Version 3" in schema and "OPERATOR_RESOLVED" in schema
    migration = (DOCS / "migration.md").read_text(encoding="utf-8")
    assert "version 2 to version 3" in migration.lower() and "v2-backup" in migration
    traceability = (DOCS / "traceability.md").read_text(encoding="utf-8")
    for requirement in range(1, 20):
        assert f"P3-R{requirement} " in traceability or f"P3-R{requirement}," in traceability, requirement
