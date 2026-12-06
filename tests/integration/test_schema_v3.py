"""Schema version 3 (P3-01, P3-02, P3-05, P3-06): the two-place change and the fail-closed version gate."""

from __future__ import annotations

import difflib
import sqlite3
import sys
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.v1_fixture import run_frozen

from rewind.journal.integrity import LATEST_SCHEMA_VERSION, build_reference_connection, load_schema_sql
from rewind.journal.store import Journal

CONTRACT = Path(__file__).resolve().parents[2] / "examples" / "contracts" / "echo.yaml"


def test_p3_01_init_creates_version_3_directly(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    completed = run_cli("journal", "init", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert "schema_version: 3" in completed.stdout
    assert LATEST_SCHEMA_VERSION == 3
    assert snapshots.declared_version(db) == 3
    snapshots.verify_version(db, 3)
    assert snapshots.lease_row(db)["epoch"] == 1
    conn = snapshots.ro_connect(db)
    try:
        kinds = [r[0] for r in conn.execute("SELECT type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")]
    finally:
        conn.close()
    assert (kinds.count("table"), kinds.count("trigger"), kinds.count("index"), len(kinds)) == (9, 8, 4, 21)
    assert_valid(db, expect_epoch=1)


def test_p3_02_v3_differs_from_v2_in_exactly_two_places() -> None:
    v2 = load_schema_sql(2).splitlines()
    v3 = load_schema_sql(3).splitlines()
    changed = [
        line
        for line in difflib.unified_diff(v2, v3, lineterm="", n=0)
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    assert changed == [
        "-    schema_version INTEGER NOT NULL CHECK (schema_version = 2),",
        "+    schema_version INTEGER NOT NULL CHECK (schema_version = 3),",
        "-        'RESTART_IN_DOUBT'",
        "+        'RESTART_IN_DOUBT',",
        "+        'OPERATOR_RESOLVED'",
    ]


def test_p3_02_frozen_v2_text_is_the_phase_2_schema() -> None:
    """``schema_v2.sql`` is the frozen reference and still builds an inventory of 21 objects."""

    conn = build_reference_connection(2)
    try:
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE sql IS NOT NULL").fetchone()[0] == 21
    finally:
        conn.close()


def _accepts(version: int, event_type: str) -> bool:
    conn = build_reference_connection(version)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute(
            "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) VALUES ('c', 't', 1, ?, 'now')",
            (event_type,),
        )
        return True
    except sqlite3.IntegrityError:
        return False
    finally:
        conn.close()


def test_p3_02_only_v3_accepts_operator_resolved() -> None:
    assert [_accepts(v, "OPERATOR_RESOLVED") for v in (1, 2, 3)] == [False, False, True]
    assert [_accepts(v, "RESTART_IN_DOUBT") for v in (1, 2, 3)] == [False, True, True]


def _make_unsupported(db: Path, version: int) -> None:
    with Journal.open(db):
        pass
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        meta = conn.execute("SELECT id, applied_at FROM schema_meta").fetchone()
        conn.execute("DROP TABLE schema_meta")
        conn.execute(
            "CREATE TABLE schema_meta (id INTEGER PRIMARY KEY CHECK (id = 1), "
            f"schema_version INTEGER NOT NULL CHECK (schema_version = {version}), applied_at TEXT NOT NULL)"
        )
        conn.execute("INSERT INTO schema_meta VALUES (?, ?, ?)", (meta[0], version, meta[1]))
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


@pytest.mark.parametrize("command", ["init", "verify", "proxy", "migrate"])
def test_p3_05_version_4_is_refused_and_never_modified(tmp_path: Path, command: str) -> None:
    db = tmp_path / "journal.sqlite"
    _make_unsupported(db, 4)
    before = snapshots.file_sha256(db)
    marker = tmp_path / "upstream-started"
    if command == "proxy":
        args = [
            "proxy", "--db", db, "--contract", CONTRACT, "--upstream",
            sys.executable, "-c", f"open({str(marker)!r}, 'w')",
        ]  # fmt: skip
    else:
        args = ["journal", command, "--db", db]
    line = assert_one_line_error(run_cli(*args))
    assert "unsupported schema version 4" in line
    assert "supports versions 1 to 3" in line
    assert snapshots.file_sha256(db) == before
    assert not marker.exists()
    assert not list(tmp_path.glob("*backup*"))


@pytest.mark.skipif(sys.platform != "linux", reason="P3-06 runs the extracted Phase 2 build on Linux only")
def test_p3_06_phase_2_build_refuses_a_version_3_journal(frozen_phase2_src: Path, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    script = (
        "import sys\n"
        "src = sys.argv[1]\n"
        "sys.path.insert(0, src)\n"
        "import rewind\n"
        "assert rewind.__file__.startswith(src), rewind.__file__\n"
        "from rewind.cli import main\n"
        "raise SystemExit(main(sys.argv[2:]))\n"
    )
    for argv in (["journal", "verify", "--db", str(db)], ["report", "schema", "--db", str(db)]):
        before = snapshots.file_sha256(db)
        completed = run_frozen(frozen_phase2_src, script, *argv)
        assert completed.returncode == 2, (argv, completed.returncode, completed.stderr)
        assert "unsupported schema version 3" in completed.stderr
        assert "Traceback" not in completed.stderr
        assert snapshots.file_sha256(db) == before
    proxy = run_frozen(
        frozen_phase2_src,
        script,
        "proxy",
        "--db",
        str(db),
        "--contract",
        str(CONTRACT),
        "--upstream",
        sys.executable,
        "-c",
        "raise SystemExit(0)",
    )
    assert proxy.returncode == 2, proxy.stderr
    assert "unsupported schema version 3" in proxy.stderr
    assert snapshots.file_sha256(db) == before
