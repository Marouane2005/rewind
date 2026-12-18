"""Real disk-full failures during backup and migration (P2-66, P2-74, P3-12, P5-15; Linux only).

Every test runs once for a version 1, a version 2 and a version 3 source (P3-12, P5-15); the version 1
source also crosses the combined v1 to v4 transaction.

The journal lives on a tmpfs of a measured size inside an unprivileged user and
mount namespace. Sizes come from a migration of an identical copy on an
unconstrained filesystem. The tmpfs also holds the 32 KiB ``-shm`` file that
SQLite creates next to a WAL database, so it is part of the budget; the test
plan's formula does not mention it.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from tests.support.launcher import REPO
from tests.support.v1_fixture import V1Fixture

from rewind.journal import migrate as migrate_module
from rewind.journal.store import Journal

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="needs Linux user and mount namespaces")

PAGE = 4096
SHM = 32768
EVENT_ROWS = 3000

_CHILD = r"""
import json, os, shutil, subprocess, sys
from pathlib import Path
from tests.support import snapshots
from tests.support.invariants import assert_valid

source, size, epoch, version = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
subprocess.check_call(["mount", "--make-rprivate", "/"])
mount = Path("/tmp") / f"rewind-disk-full-{os.getpid()}"
mount.mkdir()
subprocess.check_call(["mount", "-t", "tmpfs", "-o", f"size={size}", "tmpfs", str(mount)])
db = mount / "journal.sqlite"
shutil.copy2(source, db)
before_sha = snapshots.file_sha256(db)
digests = snapshots.preserved_digests(db)
lease = snapshots.lease_row(db)
run = subprocess.run(
    [sys.executable, "-m", "rewind", "journal", "migrate", "--db", str(db), "--allow-tmpfs"],
    capture_output=True, text=True, timeout=120,
)
facts = {
    "returncode": run.returncode,
    "stderr": run.stderr,
    "backups": sorted(p.name for p in mount.glob("*-backup-*") if not p.name.endswith(".tmp")),
    "temporaries": sorted(p.name for p in mount.glob("*.tmp")),
    "byte_unchanged": snapshots.file_sha256(db) == before_sha,
    "preserved_equal": snapshots.preserved_digests(db) == digests,
    "lease_equal": snapshots.lease_row(db) == lease,
    "leftover_old_tables": [n for n in snapshots.object_names(db) if n.endswith(("_v1", "_v2", "_v3"))],
}
snapshots.verify_version(db, version)
assert_valid(db, expect_epoch=epoch, legacy_compensation_rows=True)
backups = [mount / name for name in facts["backups"]]
for backup in backups:
    snapshots.verify_version(backup, version)
print("FACTS " + json.dumps(facts))
"""


def _require_namespaces() -> None:
    probe = (
        subprocess.run(
            ["unshare", "-Urm", "sh", "-c", "mkdir -p /tmp/rewind-probe && mount -t tmpfs tmpfs /tmp/rewind-probe"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if shutil.which("unshare")
        else None
    )
    if probe is None or probe.returncode != 0:
        reason = (
            "unshare is not installed" if probe is None else f"namespaces are not permitted: {probe.stderr.strip()}"
        )
        if os.environ.get("REWIND_REQUIRE_LIVE_OVERMOUNT") == "1":
            pytest.fail(reason)
        pytest.skip(reason)


def _inflate(db: Path) -> None:
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("BEGIN")
        for i in range(EVENT_ROWS):
            call = f"bulk-{i:05d}"
            conn.execute(
                "INSERT INTO tool_calls (call_id, tx_id, jsonrpc_id, tool_name, state, created_at) "
                "VALUES (?, 't1', ?, 'echo', 'INTENT_RECORDED', '2026-01-01T00:00:00Z')",
                (call, call),
            )
            conn.execute(
                "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
                "VALUES (?, 't1', 1, 'INTENT_RECORDED', '2026-01-01T00:00:00Z')",
                (call,),
            )
        conn.execute("COMMIT")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


@pytest.fixture(params=["v1", "v2", "v3"])
def source(request: pytest.FixtureRequest) -> tuple[V1Fixture, int]:
    fixture: V1Fixture = request.getfixturevalue(f"{request.param}_journal")
    return fixture, int(request.param[1])


@pytest.fixture
def sizes(source: tuple[V1Fixture, int], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Measure S (journal), B (backup) and W (WAL growth at commit) on an unconstrained copy."""

    _require_namespaces()
    v1_journal = source[0]
    _inflate(v1_journal.path)
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    probe = probe_dir / "journal.sqlite"
    shutil.copy2(v1_journal.path, probe)
    measured: dict[str, int] = {"S": probe.stat().st_size}
    original_commit = migrate_module._commit

    def spy(conn: sqlite3.Connection) -> None:
        original_commit(conn)
        # Pages reach the WAL at COMMIT; a passive checkpoint does not shrink the file.
        measured["W"] = os.path.getsize(str(probe) + "-wal")

    monkeypatch.setattr(migrate_module, "_commit", spy)
    with Journal.open(probe, migrate=True) as journal:
        assert journal.migration is not None and journal.migration.backup_path is not None
        measured["B"] = journal.migration.backup_path.stat().st_size
    return measured


def _run_on_tmpfs(source: Path, size: int, epoch: int, version: int) -> dict[str, object]:
    completed = subprocess.run(
        ["unshare", "-Urm", sys.executable, "-c", _CHILD, str(source), str(size), str(epoch), str(version)],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    lines = [line for line in completed.stdout.splitlines() if line.startswith("FACTS ")]
    assert lines, (completed.returncode, completed.stdout, completed.stderr)
    facts: dict[str, object] = json.loads(lines[-1][len("FACTS ") :])
    return facts


def test_p2_66_p3_12_p5_15_disk_full_inside_the_migration_transaction(
    source: tuple[V1Fixture, int], sizes: dict[str, int]
) -> None:
    v1_journal, version = source
    # The backup step briefly needs a second -shm (a smaller budget fails before the backup is published), so the
    # transaction always has at least SHM bytes. v1 and v2 rebuild tables and write far more WAL than that; v3 to v4
    # only adds one table, its index and two triggers (P5-15), so its WAL must merely exceed SHM to hit the limit.
    if version == 3:
        assert -(-sizes["W"] // PAGE) * PAGE > SHM, f"the v3 migration fits in the -shm budget: {sizes}"
    else:
        assert sizes["W"] // 2 >= 8 * PAGE, f"the migration writes too little WAL to halve: {sizes}"
    limit = (sizes["S"] + sizes["B"] + SHM + max(SHM, sizes["W"] // 2)) // PAGE * PAGE
    facts = _run_on_tmpfs(v1_journal.path, limit, v1_journal.epoch, version)
    stderr = str(facts["stderr"])
    assert facts["returncode"] == 2, facts
    assert len([line for line in stderr.splitlines() if line.strip()]) == 1, stderr
    assert "MigrationError" in stderr and "category=operational" in stderr and "SQLITE_FULL" in stderr
    assert "Traceback" not in stderr and "corruption" not in stderr
    assert len(facts["backups"]) == 1 and facts["temporaries"] == []  # type: ignore[arg-type]
    assert facts["preserved_equal"] and facts["lease_equal"] and facts["leftover_old_tables"] == []


def test_p2_74_p3_12_p5_15_disk_full_during_the_backup(source: tuple[V1Fixture, int], sizes: dict[str, int]) -> None:
    v1_journal, version = source
    limit = (sizes["S"] + SHM + sizes["B"] // 2) // PAGE * PAGE
    facts = _run_on_tmpfs(v1_journal.path, limit, v1_journal.epoch, version)
    stderr = str(facts["stderr"])
    assert facts["returncode"] == 2, facts
    assert len([line for line in stderr.splitlines() if line.strip()]) == 1, stderr
    assert "MigrationError" in stderr and "category=operational" in stderr
    assert "Traceback" not in stderr and "corruption" not in stderr
    assert facts["backups"] == [] and facts["temporaries"] == []
    assert facts["byte_unchanged"] and facts["lease_equal"]
