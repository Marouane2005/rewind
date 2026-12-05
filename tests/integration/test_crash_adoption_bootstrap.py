"""P2-19 (kill inside adoption) and P2-20 (kill inside bootstrap), real subprocesses with SIGKILL."""

from __future__ import annotations

import signal
import sqlite3
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched, start_launched

from rewind.journal.integrity import LATEST_SCHEMA_VERSION, schema_statements

KILLED = -signal.SIGKILL


def _kill_sql(when: str, **params: object) -> Fault:
    return Fault("sqlite3:connect", "kill_sql", when, params=dict(params))


def _lease(db: Path) -> dict[str, object]:
    return snapshots.lease_row(db)


def test_p2_19_kill_after_the_epoch_update_before_commit_leaves_the_lease_unchanged(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    assert run_cli("journal", "verify", "--db", db).returncode == 0  # epoch 2, a lease that was really adopted
    before = _lease(db)
    assert before["epoch"] == 2

    killed = run_launched(
        ["journal", "verify", "--db", db], [_kill_sql("after", contains="UPDATE proxy_leases", nth=1)]
    )
    assert killed.returncode == KILLED, (killed.returncode, killed.stderr)
    assert _lease(db) == before  # every column, not only the epoch

    reopened = start_launched(["journal", "verify", "--db", db])
    result = reopened.communicate_result()
    assert result.returncode == 0, result.stderr
    after = _lease(db)
    assert after["epoch"] == before["epoch"] + 1
    assert after["holder_pid"] == reopened.proc.pid
    assert after["fence_token"] != before["fence_token"]
    assert_valid(db, expect_epoch=3)


def test_p2_19_kill_right_before_commit_is_the_same(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    assert run_cli("journal", "init", "--db", db).returncode == 0
    before = _lease(db)
    killed = run_launched(["journal", "verify", "--db", db], [_kill_sql("before", contains="COMMIT", nth=1)])
    assert killed.returncode == KILLED, (killed.returncode, killed.stderr)
    assert _lease(db) == before
    assert run_cli("journal", "verify", "--db", db).returncode == 0
    assert _lease(db)["epoch"] == before["epoch"] + 1  # type: ignore[operator]
    assert_valid(db, expect_epoch=2)


BOOTSTRAP_POINTS = {
    "first": {"index": 0},
    "middle": {"index": len(schema_statements(LATEST_SCHEMA_VERSION)) // 2},
    "last": {"contains": "COMMIT", "nth": 1},
}


@pytest.mark.parametrize("point", BOOTSTRAP_POINTS)
def test_p2_20_kill_inside_bootstrap_never_leaves_a_partial_schema(point: str, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    killed = run_launched(["journal", "init", "--db", db], [_kill_sql("before", **BOOTSTRAP_POINTS[point])])
    assert killed.returncode == KILLED, (killed.returncode, killed.stderr)

    conn = sqlite3.connect(db)
    try:
        objects = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]
    finally:
        conn.close()
    assert objects == 0  # nothing from the unfinished transaction is visible

    reopened = run_cli("journal", "init", "--db", db)
    assert reopened.returncode == 0, reopened.stderr
    assert snapshots.meta_row(db)["schema_version"] == LATEST_SCHEMA_VERSION
    assert _lease(db)["epoch"] == 1
    assert_valid(db, expect_epoch=1)
