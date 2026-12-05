"""H4: snapshot utilities. Everything here reads through a ``mode=ro`` connection."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from rewind.journal.integrity import build_reference_connection, verify_connection

PRESERVED_TABLES = (
    "transactions",
    "proxy_sessions",
    "tool_calls",
    "journal_events",
    "compensation_calls",
    "compensation_adjustments",
    "operator_resolutions",
)
LEASE_PERMITTED_CHANGES = ("epoch", "fence_token", "lock_dev", "lock_ino", "holder_pid", "acquired_at")


def ro_connect(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{quote(str(db))}?mode=ro", uri=True, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def table_rows(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]


def table_digest(conn: sqlite3.Connection, table: str) -> str:
    digest = hashlib.sha256()
    for row in table_rows(conn, table):
        digest.update(repr(sorted(row.items())).encode())
    return digest.hexdigest()


def preserved_digests(db: Path) -> dict[str, str]:
    conn = ro_connect(db)
    try:
        return {table: table_digest(conn, table) for table in PRESERVED_TABLES}
    finally:
        conn.close()


def row(db: Path, table: str) -> dict[str, Any]:
    conn = ro_connect(db)
    try:
        rows = table_rows(conn, table)
    finally:
        conn.close()
    assert len(rows) == 1, f"{table} must have exactly one row"
    return rows[0]


def lease_row(db: Path) -> dict[str, Any]:
    return row(db, "proxy_leases")


def meta_row(db: Path) -> dict[str, Any]:
    return row(db, "schema_meta")


def events(db: Path) -> list[dict[str, Any]]:
    conn = ro_connect(db)
    try:
        return table_rows(conn, "journal_events")
    finally:
        conn.close()


def verify_version(db: Path, version: int) -> None:
    """H4(d): verify against the reference of ``version`` without adopting. Raises on mismatch."""

    conn = ro_connect(db)
    reference = build_reference_connection(version)
    try:
        verify_connection(conn, reference, version)
    finally:
        reference.close()
        conn.close()


def declared_version(db: Path) -> int:
    conn = ro_connect(db)
    try:
        return int(conn.execute("SELECT schema_version FROM schema_meta WHERE id = 1").fetchone()[0])
    finally:
        conn.close()


def object_names(db: Path) -> set[str]:
    conn = ro_connect(db)
    try:
        return {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
    finally:
        conn.close()
