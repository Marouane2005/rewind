"""Release and documentation guards for the end of Phase 2 (spec section 9, test plan sections 6 and 8)."""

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


def test_version_is_0_2_0_everywhere() -> None:
    """Phase 5: the package version, the pyproject version and the description agree."""

    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert meta["version"] == "0.2.0"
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
    for name in ("durability.md", "migration.md", "PHASE_2_ACCEPTANCE.md"):
        assert (DOCS / name).is_file()
        assert f"docs/{name}" in readme
