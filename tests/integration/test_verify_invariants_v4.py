"""``rewind journal verify`` and the Phase 5 invariants I17 to I24: P5-50 to P5-57 and the verify side of P5-16.

The planted journals are the ones of ``test_invariant_checker_v4.py``. The production check must report the
same invariants as the test-side checker, print one line per finding, exit 0 and change nothing but the epoch.
"""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

import pytest
from tests.integration.test_invariant_checker_v4 import (  # noqa: F401
    _PLAN_EVENT,
    EXTRA_PLANTS,
    PLANTS,
    _extra_row,
    base,
)
from tests.support import comp_calls as h12
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.invariants import violations
from tests.support.v1_fixture import V1Fixture

from rewind.journal.invariants import CHECKED

FINDING = re.compile(
    r"^invariant_violation: (I\d+) call_id=(\S+) tx_id=(\S+)(?: compensation_id=(\S+))?$", re.MULTILINE
)


def _plant(db: Path, comp: str, invariant: str) -> str:
    key, plant = PLANTS[invariant]
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        plant(conn, comp)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return key.replace("{comp}", comp)


def test_verify_declares_the_phase_5_invariants_as_checked() -> None:
    assert CHECKED == (
        "I1", "I2", "I3", "I4", "I5", "I8", "I13", "I14", "I15", "I16",
        "I17", "I18", "I19", "I20", "I21", "I22", "I23", "I24",
    )  # fmt: skip


def test_p5_50_to_57_an_older_journal_does_not_claim_the_compensation_invariants(v3_journal: V1Fixture) -> None:
    """Review fix: I17 to I24 run only from version 4, so a v3 report must not list them as checked."""

    from rewind.journal.store import Journal

    with Journal.open(v3_journal.path, allow_older=True) as journal:
        checked = journal.status(include_invariants=True)["invariants"]["checked"]
    assert checked == list(CHECKED[:10])
    assert not [i for i in checked if i in {"I17", "I18", "I19", "I20", "I21", "I22", "I23", "I24"}]


def test_p5_50_to_57_a_valid_v4_journal_is_clean(base: tuple[Path, str], tmp_path: Path) -> None:  # noqa: F811
    db, _comp = base
    completed = run_cli("journal", "verify", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert "invariants: ok" in completed.stdout
    assert "invariant_violation" not in completed.stdout


@pytest.mark.parametrize("invariant", sorted(PLANTS))
def test_p5_50_to_57_verify_reports_each_planted_invariant(invariant: str, base: tuple[Path, str]) -> None:  # noqa: F811
    db, comp = base
    key = _plant(db, comp, invariant)
    assert (invariant, (key,)) in violations(db)  # the test-side checker agrees
    before = {table: snapshots.table_digest(snapshots.ro_connect(db), table) for table in snapshots.PRESERVED_TABLES}
    epoch = snapshots.lease_row(db)["epoch"]

    completed = run_cli("journal", "verify", "--db", db)

    assert completed.returncode == 0, completed.stderr  # report-only (UD-12)
    findings = FINDING.findall(completed.stdout)
    assert invariant in {inv for inv, *_ in findings}, completed.stdout
    assert any(inv == invariant and comp == key for inv, _c, _t, comp in findings), completed.stdout
    after = {table: snapshots.table_digest(snapshots.ro_connect(db), table) for table in snapshots.PRESERVED_TABLES}
    assert after == before
    assert snapshots.lease_row(db)["epoch"] == epoch + 1


@pytest.mark.parametrize("name", sorted(EXTRA_PLANTS))
def test_p5_55_p5_56_verify_reports_i22_evidence_and_i23_position(name: str, base: tuple[Path, str]) -> None:  # noqa: F811
    db, comp = base
    invariant, _key, plant = EXTRA_PLANTS[name]
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        plant(conn, comp)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    completed = run_cli("journal", "verify", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert any(inv == invariant and c == comp for inv, _c, _t, c in FINDING.findall(completed.stdout)), completed.stdout


def test_p5_57_verify_reports_two_live_compensations_of_one_call(base: tuple[Path, str]) -> None:  # noqa: F811
    db, _comp = base
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute(
            _extra_row("x24", "c-1", ", dispatch_recorded", ", 1").replace(
                "'COMPENSATION_PLANNED'", "'COMPENSATION_IN_DOUBT'"
            )
        )
        conn.execute(_PLAN_EVENT.replace("{id}", "x24"))
    finally:
        conn.close()
    completed = run_cli("journal", "verify", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert ("I24", "c-1", h12.TX, "") in FINDING.findall(completed.stdout)


def test_verify_on_a_v3_journal_checks_no_compensation_invariant(v3_journal: V1Fixture) -> None:
    path = v3_journal.path
    completed = run_cli("journal", "verify", "--db", path)
    assert completed.returncode == 0, completed.stderr
    assert "I17" not in completed.stdout
    assert "invariant_violation" not in completed.stdout
