"""P2-69 (UD-17): the frozen Phase 1 build refuses a version 2 journal."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.v1_fixture import V1Fixture, run_frozen

from rewind.journal.store import Journal

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="UD-17 is required on Linux")

_FROZEN_VERIFY = """
import sys
src, db = sys.argv[1], sys.argv[2]
sys.path.insert(0, src)
import rewind
assert rewind.__file__.startswith(src), rewind.__file__
from rewind.cli import main
raise SystemExit(main(["journal", "verify", "--db", db]))
"""


def _assert_refused(frozen_phase1_src: Path, db: Path) -> None:
    before = snapshots.file_sha256(db)
    epoch = snapshots.lease_row(db)["epoch"]
    completed = run_frozen(frozen_phase1_src, _FROZEN_VERIFY, str(db))
    assert completed.returncode == 2, (completed.returncode, completed.stderr)
    # A version 2 or 3 journal differs in DDL text; a version 4 journal also has an extra table (inventory).
    assert "fingerprint mismatch" in completed.stderr or "inventory does not match" in completed.stderr
    assert "Traceback" not in completed.stderr
    assert snapshots.file_sha256(db) == before  # byte-unchanged
    assert snapshots.lease_row(db)["epoch"] == epoch  # the epoch was not incremented


def test_p2_69_frozen_phase_1_refuses_a_migrated_journal(frozen_phase1_src: Path, v1_journal: V1Fixture) -> None:
    db = v1_journal.path
    completed = run_cli("journal", "migrate", "--db", db)
    assert completed.returncode == 0, completed.stderr
    _assert_refused(frozen_phase1_src, db)


def test_p2_69_frozen_phase_1_refuses_a_fresh_version_2_journal(frozen_phase1_src: Path, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    _assert_refused(frozen_phase1_src, db)


def test_p2_69_the_frozen_build_still_accepts_its_own_version_1_journal(
    frozen_phase1_src: Path, v1_journal: V1Fixture
) -> None:
    """Guards the guard: the refusal above is caused by the schema, not by a broken frozen build."""

    completed = run_frozen(frozen_phase1_src, _FROZEN_VERIFY, str(v1_journal.path))
    assert completed.returncode == 0, completed.stderr
