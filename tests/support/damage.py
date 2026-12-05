"""Damage a cleanly closed journal on disk, and prove a refusal left it alone."""

from __future__ import annotations

import hashlib
import random
import sqlite3
from dataclasses import dataclass
from pathlib import Path


def _root_page(db: Path, table: str) -> tuple[int, int]:
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        root = int(conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0])
    finally:
        conn.close()
    return page_size, root


def corrupt_page_type(db: Path, table: str = "tool_calls") -> None:
    """Spec section 2.7: set the b-tree page-type byte of the table's root page to an invalid value."""

    page_size, root = _root_page(db, table)
    with open(db, "r+b") as handle:
        handle.seek((root - 1) * page_size)
        handle.write(b"\xff")


def corrupt_freeblock_pointer(db: Path, table: str = "journal_events") -> None:
    """Point the first-freeblock offset of a leaf page somewhere invalid.

    Reads never follow the freeblock list, so ordinary queries (and schema
    verification) still work; only ``PRAGMA quick_check`` reports it.
    """

    page_size, root = _root_page(db, table)
    with open(db, "r+b") as handle:
        handle.seek((root - 1) * page_size + 1)
        handle.write(b"\x0f\xff")


def replace_with_random_bytes(db: Path, size: int = 64 * 1024, seed: int = 20261205) -> None:
    db.write_bytes(random.Random(seed).randbytes(size))


@dataclass(frozen=True)
class FileState:
    sha256: str
    size: int
    mtime_ns: int
    siblings: tuple[str, ...]

    @classmethod
    def of(cls, path: Path) -> FileState:
        stat = path.stat()
        # The lock file is REWIND's; -shm and an empty -wal are SQLite's scratch files. None is journal content.
        scratch = ("-shm", ".lock")
        siblings = tuple(sorted(item.name for item in path.parent.iterdir() if not item.name.endswith(scratch)))
        wal = Path(str(path) + "-wal")
        if wal.exists() and wal.stat().st_size == 0:
            siblings = tuple(name for name in siblings if name != wal.name)
        return cls(hashlib.sha256(path.read_bytes()).hexdigest(), stat.st_size, stat.st_mtime_ns, siblings)
