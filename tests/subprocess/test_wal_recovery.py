"""P2-33, P2-34 (torn or truncated WAL tail) and P2-35 with a real killed session.

A real proxy runs 10 completed calls and is killed with SIGKILL, so the journal
keeps a hot ``-wal``. Copies of that WAL are then cut or damaged. SQLite recovery
must keep exactly the longest valid prefix of committed transactions.
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.proc import ECHO_CONTRACT, handshake, start_proxy

WAL_HEADER = 32
FRAME_HEADER = 24
CALLS = 10


@dataclass(frozen=True)
class KilledSession:
    db: Path  # main file as it was left (checkpointed by ``journal init``)
    wal: bytes
    page_size: int
    full_events: list[dict[str, Any]]  # every committed event, in order

    @property
    def frame_size(self) -> int:
        return FRAME_HEADER + self.page_size

    @property
    def frames(self) -> int:
        return (len(self.wal) - WAL_HEADER) // self.frame_size


def _events(db: Path) -> list[dict[str, Any]]:
    conn = snapshots.ro_connect(db)
    try:
        return snapshots.table_rows(conn, "journal_events")
    finally:
        conn.close()


@pytest.fixture(scope="module")
def killed(tmp_path_factory: pytest.TempPathFactory) -> KilledSession:
    folder = tmp_path_factory.mktemp("killed")
    db = folder / "journal.sqlite"
    created = run_cli("journal", "init", "--db", db)
    assert created.returncode == 0, created.stderr
    proxy = start_proxy(db)
    try:
        handshake(proxy)
        for index in range(CALLS):
            proxy.send_json(
                {
                    "jsonrpc": "2.0",
                    "id": 100 + index,
                    "method": "tools/call",
                    "params": {"name": "echo", "arguments": {"text": str(index)}},
                }
            )
            assert proxy.read_json()["id"] == 100 + index
        os.kill(proxy.proc.pid, 9)
        proxy.proc.wait(timeout=5)
    finally:
        proxy.stop()
    wal_path = Path(str(db) + "-wal")
    wal = wal_path.read_bytes()
    assert len(wal) > WAL_HEADER, "the killed session must leave a hot WAL"
    page_size = struct.unpack(">I", wal[8:12])[0]
    # The pristine event set: let SQLite recover the untouched WAL once, in a copy.
    reference = folder / "reference"
    reference.mkdir()
    shutil.copy2(db, reference / "journal.sqlite")
    (reference / "journal.sqlite-wal").write_bytes(wal)
    verified = run_cli("journal", "verify", "--db", reference / "journal.sqlite")
    assert verified.returncode == 0, verified.stderr
    events = _events(reference / "journal.sqlite")
    assert len(events) >= 3 * CALLS  # intent, forward and response for every call
    return KilledSession(db, wal, page_size, events)


def _copy(killed: KilledSession, tmp_path: Path, wal: bytes) -> Path:
    db = tmp_path / "journal.sqlite"
    shutil.copy2(killed.db, db)
    Path(str(db) + "-wal").write_bytes(wal)
    return db


def _verify_and_read(db: Path) -> list[dict[str, Any]]:
    completed = run_cli("journal", "verify", "--db", db)
    assert completed.returncode == 0, completed.stderr
    # verify adopts: the epoch moves by exactly one from whatever recovery left.
    assert_valid(db)
    return _events(db)


def _assert_prefix(events: list[dict[str, Any]], killed: KilledSession) -> None:
    assert events == killed.full_events[: len(events)]  # all ids up to some N, none above


def test_p2_33_the_killed_session_leaves_a_whole_number_of_frames(killed: KilledSession) -> None:
    assert (len(killed.wal) - WAL_HEADER) % killed.frame_size == 0
    assert killed.frames >= 2 * CALLS


def test_p2_33_wal_cut_in_the_middle_of_the_last_frame(killed: KilledSession, tmp_path: Path) -> None:
    cut = WAL_HEADER + (killed.frames - 1) * killed.frame_size + killed.frame_size // 2
    events = _verify_and_read(_copy(killed, tmp_path, killed.wal[:cut]))
    _assert_prefix(events, killed)
    assert len(events) < len(killed.full_events)  # the last transaction is gone


def test_p2_33_wal_cut_at_the_end_of_its_header(killed: KilledSession, tmp_path: Path) -> None:
    events = _verify_and_read(_copy(killed, tmp_path, killed.wal[:WAL_HEADER]))
    _assert_prefix(events, killed)
    assert events == []  # nothing committed after the checkpointed init


def test_p2_33_wal_one_byte_short_of_the_last_commit_frame(killed: KilledSession, tmp_path: Path) -> None:
    events = _verify_and_read(_copy(killed, tmp_path, killed.wal[:-1]))
    _assert_prefix(events, killed)
    assert len(events) < len(killed.full_events)


def test_p2_33_every_whole_frame_boundary_is_a_prefix(killed: KilledSession, tmp_path: Path) -> None:
    """Every cut at a frame boundary keeps a committed prefix and never a partial transaction."""

    seen: set[int] = set()
    for frames in range(1, killed.frames, max(1, killed.frames // 12)):
        folder = tmp_path / f"cut-{frames}"
        folder.mkdir()
        events = _verify_and_read(_copy(killed, folder, killed.wal[: WAL_HEADER + frames * killed.frame_size]))
        _assert_prefix(events, killed)
        seen.add(len(events))
    assert len(seen) > 1  # the cuts really did land in different places


def test_p2_33_the_untouched_wal_keeps_every_event(killed: KilledSession, tmp_path: Path) -> None:
    events = _verify_and_read(_copy(killed, tmp_path, killed.wal))
    assert events == killed.full_events


def test_p2_34_one_flipped_byte_in_the_last_commit_frame_drops_that_transaction(
    killed: KilledSession, tmp_path: Path
) -> None:
    wal = bytearray(killed.wal)
    wal[WAL_HEADER + (killed.frames - 1) * killed.frame_size + FRAME_HEADER + 100] ^= 0xFF
    events = _verify_and_read(_copy(killed, tmp_path, bytes(wal)))
    _assert_prefix(events, killed)
    assert len(events) < len(killed.full_events)  # the last transaction is absent


def test_p2_34_a_flipped_byte_in_the_middle_keeps_only_the_frames_before_it(
    killed: KilledSession, tmp_path: Path
) -> None:
    wal = bytearray(killed.wal)
    middle = killed.frames // 2
    wal[WAL_HEADER + middle * killed.frame_size + FRAME_HEADER + 50] ^= 0xFF
    events = _verify_and_read(_copy(killed, tmp_path, bytes(wal)))
    _assert_prefix(events, killed)
    assert len(events) < len(killed.full_events)


def test_p2_35_a_real_orphan_wal_blocks_init_and_proxy(killed: KilledSession, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    wal = Path(str(db) + "-wal")
    wal.write_bytes(killed.wal)  # the database file is missing; the WAL holds the evidence
    before = (wal.read_bytes(), wal.stat().st_mtime_ns)
    marker = tmp_path / "upstream-started"
    proxy_args = [
        "proxy", "--db", db, "--contract", ECHO_CONTRACT, "--upstream",
        sys.executable, "-c", f"open({str(marker)!r}, 'w')",
    ]  # fmt: skip
    for args in (["journal", "init", "--db", db], proxy_args):
        line = assert_one_line_error(run_cli(*args))
        assert "orphan write-ahead log" in line
        assert not db.exists()
        assert (wal.read_bytes(), wal.stat().st_mtime_ns) == before
    assert not marker.exists()


def test_p2_35_restoring_the_database_file_recovers_the_evidence(killed: KilledSession, tmp_path: Path) -> None:
    """The refusal is not destructive: the WAL is still good once the main file is back."""

    db = _copy(killed, tmp_path, killed.wal)
    assert _verify_and_read(db) == killed.full_events
