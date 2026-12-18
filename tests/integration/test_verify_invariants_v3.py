"""``rewind journal verify`` and the Phase 3 invariants: P3-50 to P3-57, and the verify side of P3-15.

The planted journals are the ones of ``test_invariant_checker_v3.py``. The production check must report the
same set as the test-side checker, print one line per finding, exit 0 and change nothing but the epoch.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path

import pytest
from tests.integration.test_invariant_checker_v3 import BAD, CASES
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.in_doubt import build_resolved_journal
from tests.support.invariants import violations

from rewind.journal.invariants import CHECKED

FINDING = re.compile(r"^invariant_violation: (I\d+) call_id=(\S+) tx_id=(\S+)(?: compensation_id=\S+)?$", re.MULTILINE)


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("verify-v3") / "journal.sqlite"
    build_resolved_journal(db)
    return db


def _copy(template: Path, tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    shutil.copy2(template, db)
    return db


def _findings(stdout: str) -> set[tuple[str, str, str]]:
    return {(inv, call, tx) for inv, call, tx in FINDING.findall(stdout)}


def test_p3_50_healthy_journal_with_resolutions_and_supersessions(template: Path, tmp_path: Path) -> None:
    db = _copy(template, tmp_path)
    resolved = [e for e in snapshots.events(db) if e["event_type"] == "OPERATOR_RESOLVED"]
    assert len(resolved) == 3  # two on one call (a supersession), one on another
    completed = run_cli("journal", "verify", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert "invariants: ok" in completed.stdout
    assert "invariant_violation" not in completed.stdout
    assert violations(db) == set()


def test_verify_declares_the_phase_3_invariants_as_checked() -> None:
    # Phase 5 appends I17 to I24 (test_verify_invariants_v4.py); the Phase 3 set is unchanged and first.
    assert CHECKED[:10] == ("I1", "I2", "I3", "I4", "I5", "I8", "I13", "I14", "I15", "I16")


@pytest.mark.parametrize("name", [n for n, (_p, expected) in CASES.items() if expected])
def test_p3_51_to_57_verify_reports_exactly_the_planted_invariants(name: str, template: Path, tmp_path: Path) -> None:
    plant, expected = CASES[name]
    db = _copy(template, tmp_path)
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        raw.execute("PRAGMA foreign_keys=ON")
        plant(raw)
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.close()
    assert violations(db) == {(inv, BAD) for inv in expected}  # the test-side checker agrees
    before = {table: snapshots.table_digest(snapshots.ro_connect(db), table) for table in snapshots.PRESERVED_TABLES}
    epoch = snapshots.lease_row(db)["epoch"]

    completed = run_cli("journal", "verify", "--db", db)

    assert completed.returncode == 0, completed.stderr  # report-only (UD-12)
    assert f"invariants: {len(expected)} violation(s)" in completed.stdout
    assert _findings(completed.stdout) == {(inv, *BAD) for inv in expected}
    after = {table: snapshots.table_digest(snapshots.ro_connect(db), table) for table in snapshots.PRESERVED_TABLES}
    assert after == before  # no row changed
    assert snapshots.lease_row(db)["epoch"] == epoch + 1  # only the epoch moved


def test_p3_57_the_valid_cases_print_ok(template: Path, tmp_path: Path) -> None:
    for name, (plant, expected) in CASES.items():
        if expected:
            continue
        sub = tmp_path / name
        sub.mkdir()
        db = _copy(template, sub)
        raw = sqlite3.connect(db, isolation_level=None)
        try:
            raw.execute("PRAGMA foreign_keys=ON")
            plant(raw)
            raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            raw.close()
        completed = run_cli("journal", "verify", "--db", db)
        assert completed.returncode == 0, completed.stderr
        # I17 to I24 (Phase 5) judge the compensation row this case plants; the Phase 3 invariants never do.
        phase3 = {inv for inv, _call, _tx in FINDING.findall(completed.stdout) if int(inv[1:]) <= 16}
        assert phase3 == set(), name
