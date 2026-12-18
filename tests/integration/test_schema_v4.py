"""Schema version 4 (P5-01 to P5-05, P5-08, P5-09): compensation_events and the set-once snapshot trigger."""

from __future__ import annotations

import difflib
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.cli import run_cli
from tests.support.invariants import assert_valid

from rewind.errors import JournalCorruptionError
from rewind.journal.canonical import fingerprint_sql
from rewind.journal.integrity import LATEST_SCHEMA_VERSION, build_reference_connection, load_schema_sql
from rewind.journal.store import Journal

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "docs" / "PHASE_5_SPEC.md"
T = "2026-12-09T00:00:00Z"


def _objects(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    return {
        (str(r[0]), str(r[1])): str(r[2])
        for r in conn.execute("SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL")
    }


def _spec_events_table() -> str:
    text = SPEC.read_text(encoding="utf-8")
    match = re.search(r"```sql\n(CREATE TABLE compensation_events \(.*?\n\);)\n", text, re.DOTALL)
    assert match is not None
    return match.group(1).rstrip(";")


def test_p5_01_init_creates_version_4_directly(tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    completed = run_cli("journal", "init", "--db", db)
    assert completed.returncode == 0, completed.stderr
    assert "schema_version: 4" in completed.stdout
    assert LATEST_SCHEMA_VERSION == 4
    assert snapshots.declared_version(db) == 4
    snapshots.verify_version(db, 4)
    assert snapshots.lease_row(db)["epoch"] == 1
    conn = snapshots.ro_connect(db)
    try:
        kinds = [r[0] for r in conn.execute("SELECT type FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")]
        live = _objects(conn)
    finally:
        conn.close()
    assert (kinds.count("table"), kinds.count("trigger"), kinds.count("index"), len(kinds)) == (10, 10, 5, 25)
    assert fingerprint_sql(live[("table", "compensation_events")]) == fingerprint_sql(_spec_events_table())
    assert_valid(db, expect_epoch=1)


def test_p5_02_v4_differs_from_v3_only_where_the_spec_says() -> None:
    v3 = load_schema_sql(3).splitlines()
    v4 = load_schema_sql(4).splitlines()
    removed = [
        line[1:]
        for line in difflib.unified_diff(v3, v4, lineterm="", n=0)
        if line.startswith("-") and not line.startswith("---")
    ]
    assert removed == ["    schema_version INTEGER NOT NULL CHECK (schema_version = 3),"]
    added_text = "\n".join(
        line[1:]
        for line in difflib.unified_diff(v3, v4, lineterm="", n=0)
        if line.startswith("+") and not line.startswith("+++")
    )
    for needed in (
        "CHECK (schema_version = 4)",
        "CREATE TABLE compensation_events",
        "CREATE INDEX idx_compensation_events_parent",
        "CREATE TRIGGER prevent_compensation_events_update",
        "CREATE TRIGGER prevent_compensation_events_delete",
        "WHEN OLD.target_amount_minor IS NOT NULL",
    ):
        assert needed in added_text, needed
    # Every v3 object other than schema_meta and the snapshot trigger has the same text in v4.
    a, b = build_reference_connection(3), build_reference_connection(4)
    try:
        old, new = _objects(a), _objects(b)
    finally:
        a.close()
        b.close()
    changed = {key for key in old if fingerprint_sql(old[key]) != fingerprint_sql(new[key])}
    assert changed == {("table", "schema_meta"), ("trigger", "prevent_compensation_snapshot_update")}
    assert set(new) - set(old) == {
        ("table", "compensation_events"),
        ("index", "idx_compensation_events_parent"),
        ("trigger", "prevent_compensation_events_update"),
        ("trigger", "prevent_compensation_events_delete"),
    }


def test_p5_02_frozen_v3_text_is_the_phase_4_schema() -> None:
    """``schema_v3.sql`` equals ``schema.sql`` as of the Phase 4 merge (6395c2c)."""

    completed = subprocess.run(
        ["git", "-C", str(REPO), "show", "6395c2c:src/rewind/journal/schema.sql"],
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        pytest.skip("git history for 6395c2c is not available")
    assert load_schema_sql(3).encode("utf-8") == completed.stdout
    conn = build_reference_connection(3)
    try:
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE sql IS NOT NULL").fetchone()[0] == 21
    finally:
        conn.close()


def _fresh(version: int = 4) -> sqlite3.Connection:
    conn = build_reference_connection(version)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("INSERT INTO transactions (tx_id, session_id, state, created_at) VALUES ('t', 's', 'OPEN', ?)", (T,))
    conn.execute("INSERT INTO proxy_sessions (session_id, tx_id, started_at, pid) VALUES ('s', 't', ?, 1)", (T,))
    conn.execute(
        "INSERT INTO tool_calls (call_id, tx_id, jsonrpc_id, tool_name, state, business_key, "
        "business_key_trust, created_at) VALUES ('c', 't', 'c', 'x', 'RESPONSE_OBSERVED', 'k', "
        "'CALL_ID_FALLBACK', ?)",
        (T,),
    )
    return conn


def _planned(conn: sqlite3.Connection, comp: str = "p1") -> None:
    conn.execute(
        "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, created_at) "
        "VALUES (?, 'c', 't', 'COMPENSATION_PLANNED', ?)",
        (comp, T),
    )


def _event(conn: sqlite3.Connection, **overrides: object) -> None:
    row: dict[str, object] = {
        "compensation_id": "p1",
        "seq": 1,
        "event_type": "COMPENSATION_PLANNED",
        "evidence_kind": None,
        "payload_sha256": "a" * 64,
        "currency_code": "EUR",
        "created_at": T,
    }
    row.update(overrides)
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO compensation_events ({columns}) VALUES ({marks})", tuple(row.values()))


def test_p5_03_compensation_events_are_append_only_and_checked() -> None:
    conn = _fresh()
    try:
        _planned(conn)
        _event(conn)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("UPDATE compensation_events SET outcome = 'x'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            conn.execute("DELETE FROM compensation_events")
        bad: list[dict[str, object]] = [
            {"seq": 2, "event_type": "NOT_AN_EVENT"},
            {"seq": 2, "evidence_kind": "GUESS"},
            {"seq": 2, "payload_sha256": "abc"},
            {"seq": 2, "currency_code": "eur"},
            {"seq": 2, "amount_minor": -1},
            {"seq": 0},
            {"seq": 1},  # duplicate (compensation_id, seq)
        ]
        for overrides in bad:
            with pytest.raises(sqlite3.IntegrityError):
                _event(conn, **overrides)
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            _event(conn, compensation_id="missing", seq=1)
        _event(conn, seq=2, event_type="COMPENSATION_TRANSPORT_LOST", evidence_kind="TRANSPORT_LOST")
    finally:
        conn.close()


def _monetary_planned(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, created_at) "
        "VALUES ('m1', 'c', 't', 'COMPENSATION_PLANNED', ?)",
        (T,),
    )


_SET_PARTIAL = (
    "UPDATE compensation_calls SET state = 'COMPENSATION_PARTIAL', target_amount_minor = 1000, "
    "reversed_amount_minor = 400, remaining_amount_minor = 600, currency_code = 'USD', minor_unit_exponent = 2, "
    "dispatch_recorded = 1, resolution_recorded = 1, terminal_evidence = 'RESPONSE_CONFIRMED', resolved_at = ? "
    "WHERE compensation_id = 'm1'"
)


def test_p5_04_section_1_4_probe_on_v3_then_v4() -> None:
    """The five refusals and one acceptance of spec 1.4 on v3; set-once behaviour on v4."""

    v3 = _fresh(3)
    try:
        _planned(v3, "n1")
        with pytest.raises(sqlite3.IntegrityError, match="snapshot columns are immutable"):
            v3.execute(_SET_PARTIAL.replace("'m1'", "'n1'"), (T,))
        # Complete insert-time snapshot, then try to complete it with a reversed amount.
        v3.execute(
            "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, target_amount_minor, "
            "reversed_amount_minor, remaining_amount_minor, currency_code, minor_unit_exponent, created_at) "
            "VALUES ('m2', 'c', 't', 'COMPENSATION_PLANNED', 1000, 0, 1000, 'USD', 2, ?)",
            (T,),
        )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            v3.execute(
                "UPDATE compensation_calls SET state = 'COMPENSATION_COMPLETE', reversed_amount_minor = 1000, "
                "remaining_amount_minor = 0, dispatch_recorded = 1, resolution_recorded = 1, "
                "terminal_evidence = 'RESPONSE_CONFIRMED', resolved_at = ? WHERE compensation_id = 'm2'",
                (T,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            v3.execute(
                "UPDATE compensation_calls SET state = 'COMPENSATION_COMPLETE', dispatch_recorded = 1, "
                "resolution_recorded = 1, terminal_evidence = 'RESPONSE_CONFIRMED', resolved_at = ? "
                "WHERE compensation_id = 'm2'",
                (T,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            v3.execute(
                "UPDATE compensation_calls SET state = 'COMPENSATION_PARTIAL', dispatch_recorded = 1, "
                "resolution_recorded = 1, terminal_evidence = 'RESPONSE_CONFIRMED', resolved_at = ? "
                "WHERE compensation_id = 'm2'",
                (T,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            v3.execute(
                "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, dispatch_recorded, "
                "resolution_recorded, terminal_evidence, resolved_at, created_at) VALUES ('n2', 'c', 't', "
                "'COMPENSATION_PARTIAL', 1, 1, 'RESPONSE_CONFIRMED', ?, ?)",
                (T, T),
            )
        v3.execute(
            "UPDATE compensation_calls SET state = 'COMPENSATION_COMPLETE', dispatch_recorded = 1, "
            "resolution_recorded = 1, terminal_evidence = 'EXTERNALLY_RECONCILED', resolved_at = ? "
            "WHERE compensation_id = 'n1'",
            (T,),
        )
    finally:
        v3.close()

    v4 = _fresh(4)
    try:
        _monetary_planned(v4)
        v4.execute(_SET_PARTIAL, (T,))
        row = v4.execute(
            "SELECT state, reversed_amount_minor, target_amount_minor FROM compensation_calls WHERE "
            "compensation_id = 'm1'"
        ).fetchone()
        assert tuple(row) == ("COMPENSATION_PARTIAL", 400, 1000)
        for column, value in (
            ("target_amount_minor", 2000),
            ("reversed_amount_minor", 500),
            ("remaining_amount_minor", 500),
            ("currency_code", "EUR"),
            ("minor_unit_exponent", 3),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                v4.execute(f"UPDATE compensation_calls SET {column} = {value!r} WHERE compensation_id = 'm1'")
        v4.execute(
            "INSERT INTO compensation_adjustments (compensation_id, currency_code, adjustment_amount_minor, "
            "cumulative_reversed_minor, remaining_after_minor, created_at) VALUES ('m1', 'USD', 600, 1000, 0, ?)",
            (T,),
        )
    finally:
        v4.close()


def test_p5_05_set_once_edge_cases() -> None:
    conn = _fresh()
    try:
        _planned(conn, "a")
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):  # partial snapshot
            conn.execute("UPDATE compensation_calls SET target_amount_minor = 5 WHERE compensation_id = 'a'")
        conn.execute(
            "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, target_amount_minor, "
            "reversed_amount_minor, remaining_amount_minor, currency_code, minor_unit_exponent, created_at) "
            "VALUES ('b', 'c', 't', 'COMPENSATION_PLANNED', 10, 0, 10, 'USD', 2, ?)",
            (T,),
        )
        conn.execute("UPDATE compensation_calls SET dispatch_recorded = 1 WHERE compensation_id = 'b'")
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE compensation_calls SET reversed_amount_minor = 0 WHERE compensation_id = 'b'")
        # A set-once update cannot clear the snapshot either.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE compensation_calls SET target_amount_minor = NULL, reversed_amount_minor = NULL, "
                "remaining_amount_minor = NULL, currency_code = NULL, minor_unit_exponent = NULL "
                "WHERE compensation_id = 'b'"
            )
        # The adjustment trigger still guards its own rules.
        conn.execute("UPDATE compensation_calls SET state = 'COMPENSATION_IN_DOUBT' WHERE compensation_id = 'b'")
        with pytest.raises(sqlite3.IntegrityError, match="not COMPENSATION_PARTIAL"):
            conn.execute(
                "INSERT INTO compensation_adjustments (compensation_id, currency_code, adjustment_amount_minor, "
                "cumulative_reversed_minor, remaining_after_minor, created_at) VALUES ('b', 'USD', 1, 1, 9, ?)",
                (T,),
            )
    finally:
        conn.close()


def _tampered(tmp_path: Path, statements: list[str]) -> Path:
    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        for statement in statements:
            conn.execute(statement)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return db


_V3_SNAPSHOT_TRIGGER = next(
    s
    for s in __import__("rewind.journal.integrity", fromlist=["schema_statements"]).schema_statements(3)
    if "CREATE TRIGGER prevent_compensation_snapshot_update" in s
)

_TAMPER_V4 = {
    "drop-table": ["DROP TABLE compensation_events"],
    "change-check": [
        "DROP TABLE compensation_events",
        "CREATE TABLE compensation_events (event_id INTEGER PRIMARY KEY, compensation_id TEXT NOT NULL, "
        "seq INTEGER NOT NULL, event_type TEXT NOT NULL, evidence_kind TEXT, outcome TEXT, payload_sha256 TEXT, "
        "amount_minor INTEGER, currency_code TEXT, detail TEXT, created_at TEXT NOT NULL, "
        "UNIQUE (compensation_id, seq))",
    ],
    "drop-update-trigger": ["DROP TRIGGER prevent_compensation_events_update"],
    "drop-delete-trigger": ["DROP TRIGGER prevent_compensation_events_delete"],
    "restore-v3-snapshot-trigger": [
        "DROP TRIGGER prevent_compensation_snapshot_update",
        _V3_SNAPSHOT_TRIGGER,
    ],
    "rename-index": [
        "DROP INDEX idx_compensation_events_parent",
        "CREATE INDEX idx_compensation_events_by_id ON compensation_events (compensation_id, seq)",
    ],
}


@pytest.mark.parametrize("case", sorted(_TAMPER_V4))
def test_p5_08_tampered_new_objects_are_corruption(case: str, tmp_path: Path) -> None:
    db = _tampered(tmp_path, _TAMPER_V4[case])
    before = snapshots.file_sha256(db)
    with pytest.raises(JournalCorruptionError):
        Journal.open(db)
    completed = run_cli("journal", "verify", "--db", db)
    assert completed.returncode == 2
    assert completed.stderr.startswith("rewind: ")
    assert "Traceback" not in completed.stderr
    assert snapshots.file_sha256(db) == before  # refused, never repaired


def test_p5_09_unchanged_tables_are_byte_identical_to_v3() -> None:
    a, b = build_reference_connection(3), build_reference_connection(4)
    try:
        old, new = _objects(a), _objects(b)
    finally:
        a.close()
        b.close()
    untouched = [
        ("table", "compensation_calls"),
        ("table", "compensation_adjustments"),
        ("table", "operator_resolutions"),
        ("table", "tool_calls"),
        ("table", "journal_events"),
        ("table", "transactions"),
        ("table", "proxy_sessions"),
        ("table", "proxy_leases"),
    ]
    for key in untouched:
        assert old[key] == new[key], key


def test_p5_09_db_file_copy_is_not_needed_for_reference(tmp_path: Path) -> None:
    """A journal created at v4 verifies as v4 and not as v3 (the version is part of the identity)."""

    db = tmp_path / "journal.sqlite"
    with Journal.open(db):
        pass
    copy = tmp_path / "copy.sqlite"
    shutil.copy2(db, copy)
    snapshots.verify_version(copy, 4)
    with pytest.raises(JournalCorruptionError):
        snapshots.verify_version(copy, 3)
