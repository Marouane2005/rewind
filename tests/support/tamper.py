"""The Phase 1 D7 schema tamper cases, applicable to a journal of either version."""

from __future__ import annotations

import sqlite3
from pathlib import Path

_STATEMENT_CASES: dict[str, list[str]] = {
    "drop-schema_meta": ["DROP TABLE schema_meta"],
    "drop-proxy_leases": ["DROP TABLE proxy_leases"],
    "drop-operator_resolutions": ["DROP TABLE operator_resolutions"],
    "drop-trigger": ["DROP TRIGGER validate_comp_adjustment_insert"],
    "partial-index-where": [
        "DROP INDEX idx_tool_calls_business_key",
        "CREATE INDEX idx_tool_calls_business_key ON tool_calls (business_key, tx_id) "
        "WHERE business_key IS NOT NULL AND length(business_key) > 0",
    ],
    "trigger-body": [
        "DROP TRIGGER prevent_journal_events_delete",
        "CREATE TRIGGER prevent_journal_events_delete BEFORE DELETE ON journal_events BEGIN SELECT 1; END",
    ],
}
# (table, old text, new text) edited in sqlite_master with writable_schema.
_SCHEMA_EDITS: dict[str, tuple[str, str, str]] = {
    "check-epoch": ("proxy_leases", "CHECK (epoch >= 1)", "CHECK (epoch >= 2)"),
    "default": ("compensation_calls", "DEFAULT 0", "DEFAULT 1"),
    "unique": ("journal_events", "UNIQUE (call_id, tx_id, seq)", "UNIQUE (seq, call_id, tx_id)"),
    "foreign-key": (
        "tool_calls",
        ",\n    FOREIGN KEY (parent_call_id, tx_id) REFERENCES tool_calls (call_id, tx_id)",
        "",
    ),
}
CASES = [*_STATEMENT_CASES, *_SCHEMA_EDITS]


def apply_tamper(db: Path, case: str) -> None:
    """Damage the schema of a cleanly closed journal, leaving no ``-wal`` behind."""

    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        if case in _STATEMENT_CASES:
            for statement in _STATEMENT_CASES[case]:
                conn.execute(statement)
        else:
            table, old, new = _SCHEMA_EDITS[case]
            conn.execute("PRAGMA writable_schema=ON")
            original = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
            assert old in original, (case, table)
            conn.execute("UPDATE sqlite_master SET sql = ? WHERE name = ?", (original.replace(old, new, 1), table))
            conn.execute("PRAGMA writable_schema=RESET")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
