"""Restart classification through the Journal API (spec S3, P2-R15 to P2-R21).

P2-04 (clean journal, count 0), P2-17 (rollback inside the transaction, no duplicates),
P2-18 (idempotent over repeated opens), P2-43 (fencing), P2-44 (lock identity), plus the
semantics that the spec fixes: only the three pending states move, exactly one append-only
event per moved row, nothing else changes.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.invariants import assert_valid

from rewind.errors import FencingError, LeaseError
from rewind.journal.store import Journal

SHA = "a" * 64


def _intent(journal: Journal, call: str, tx: str = "t1") -> None:
    journal.record_tool_intent(
        call_id=call,
        tx_id=tx,
        jsonrpc_id=call,
        tool_name="echo",
        business_key=None,
        business_key_trust=None,
        arguments_sha256=SHA,
    )


def _mark(
    journal: Journal, call: str, state: str, event: str, evidence: str | None = None, sha: str | None = None
) -> None:
    journal.mark_tool_state(
        call_id=call, tx_id="t1", state=state, event_type=event, evidence_kind=evidence, payload_sha256=sha
    )


def make_orphans(db: Path) -> None:
    """One row per state: o-intent, o-fwd, o-cancel are orphans; done and doubt are terminal."""

    with Journal.open(db, create=True) as journal:
        journal.record_proxy_session(session_id="s1", tx_id="t1")
        _intent(journal, "o-intent")
        _intent(journal, "o-fwd")
        _mark(journal, "o-fwd", "FORWARDED", "FORWARDED")
        _intent(journal, "o-cancel")
        _mark(journal, "o-cancel", "FORWARDED", "FORWARDED")
        _mark(journal, "o-cancel", "CANCEL_REQUESTED", "CANCEL_REQUESTED")
        _intent(journal, "done")
        _mark(journal, "done", "FORWARDED", "FORWARDED")
        _mark(journal, "done", "RESPONSE_OBSERVED", "RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA)
        _intent(journal, "doubt")
        _mark(journal, "doubt", "IN_DOUBT", "TRANSPORT_LOST", "TRANSPORT_LOST")


def states(db: Path) -> dict[str, str]:
    conn = snapshots.ro_connect(db)
    try:
        return {str(r["call_id"]): str(r["state"]) for r in snapshots.table_rows(conn, "tool_calls")}
    finally:
        conn.close()


def history(db: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for event in snapshots.events(db):
        out.setdefault(str(event["call_id"]), []).append(str(event["event_type"]))
    return out


@pytest.fixture
def orphaned(tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    make_orphans(db)
    return db


def test_p2_16_classifies_exactly_the_pending_states(orphaned: Path) -> None:
    """P2-R16, P2-R17: three pending rows move; RESPONSE_OBSERVED and IN_DOUBT are untouched."""

    before = snapshots.events(orphaned)
    with Journal.open(orphaned) as journal:
        assert journal.classify_orphans() == 3
    assert states(orphaned) == {
        "o-intent": "IN_DOUBT",
        "o-fwd": "IN_DOUBT",
        "o-cancel": "IN_DOUBT",
        "done": "RESPONSE_OBSERVED",
        "doubt": "IN_DOUBT",
    }
    after = history(orphaned)
    assert after["o-intent"] == ["INTENT_RECORDED", "RESTART_IN_DOUBT"]
    assert after["o-fwd"] == ["INTENT_RECORDED", "FORWARDED", "RESTART_IN_DOUBT"]
    assert after["o-cancel"] == ["INTENT_RECORDED", "FORWARDED", "CANCEL_REQUESTED", "RESTART_IN_DOUBT"]
    assert after["done"] == ["INTENT_RECORDED", "FORWARDED", "RESPONSE_OBSERVED"]
    assert after["doubt"] == ["INTENT_RECORDED", "TRANSPORT_LOST"]
    for event in snapshots.events(orphaned):
        if event["event_type"] == "RESTART_IN_DOUBT":
            assert event["evidence_kind"] is None and event["payload_sha256"] is None
    # I6: every earlier event is identical afterwards.
    assert_valid(orphaned, prior_events=before)


def test_p2_r18_touches_nothing_else(orphaned: Path) -> None:
    """P2-R18: no resolution, compensation or evidence rows; other tables are unchanged."""

    digests = snapshots.preserved_digests(orphaned)
    with Journal.open(orphaned) as journal:
        journal.classify_orphans()
    changed = {t for t, d in snapshots.preserved_digests(orphaned).items() if d != digests[t]}
    assert changed == {"tool_calls", "journal_events"}
    conn = snapshots.ro_connect(orphaned)
    try:
        for table in ("operator_resolutions", "compensation_calls", "compensation_adjustments"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        kinds = {r[0] for r in conn.execute("SELECT evidence_kind FROM journal_events")}
    finally:
        conn.close()
    assert kinds <= {None, "RESPONSE_CONFIRMED", "TRANSPORT_LOST"}


def test_p2_04_clean_journal_classifies_nothing(tmp_path: Path) -> None:
    """P2-04: a journal with no pending rows logs count 0 and appends no event."""

    db = tmp_path / "journal.sqlite"
    with Journal.open(db, create=True) as journal:
        journal.record_proxy_session(session_id="s1", tx_id="t1")
        _intent(journal, "c1")
        _mark(journal, "c1", "FORWARDED", "FORWARDED")
        _mark(journal, "c1", "RESPONSE_OBSERVED", "RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA)
    before = snapshots.events(db)
    with Journal.open(db) as journal:
        assert journal.classify_orphans() == 0
    assert snapshots.events(db) == before
    assert_valid(db)


def test_p2_18_idempotent_across_repeated_opens(orphaned: Path) -> None:
    """P2-18: first start classifies, later starts count 0; one event per row; epoch +1 per open."""

    start_epoch = snapshots.lease_row(orphaned)["epoch"]
    counts = []
    for _ in range(5):
        with Journal.open(orphaned) as journal:
            counts.append(journal.classify_orphans())
    assert counts == [3, 0, 0, 0, 0]
    assert snapshots.lease_row(orphaned)["epoch"] == start_epoch + 5
    restarts = [e for e in snapshots.events(orphaned) if e["event_type"] == "RESTART_IN_DOUBT"]
    assert len(restarts) == 3
    assert_valid(orphaned, previous_epoch=start_epoch, expect_epoch=start_epoch + 5)


def test_p2_17_rollback_leaves_rows_and_next_start_classifies(orphaned: Path) -> None:
    """P2-17 (in-process): a failure after the first moved row rolls everything back."""

    before = snapshots.events(orphaned)
    rows_before = states(orphaned)
    with Journal.open(orphaned) as journal:
        # after_fence runs inside the classification transaction, before any change.
        def boom() -> None:
            raise sqlite3.OperationalError("disk I/O error")

        journal.after_fence = boom
        with pytest.raises(sqlite3.OperationalError):
            journal.classify_orphans()
    assert states(orphaned) == rows_before
    assert snapshots.events(orphaned) == before
    with Journal.open(orphaned) as journal:
        assert journal.classify_orphans() == 3
    assert len([e for e in snapshots.events(orphaned) if e["event_type"] == "RESTART_IN_DOUBT"]) == 3
    assert_valid(orphaned)


def test_classification_is_atomic_when_a_later_event_insert_fails(orphaned: Path) -> None:
    """A failure on the second moved row rolls back the first: no half-classified journal."""

    rows_before = states(orphaned)
    events_before = snapshots.events(orphaned)
    with Journal.open(orphaned) as journal:
        # Planted after adoption so the schema check at open is not affected; dropped below.
        planter = sqlite3.connect(orphaned, isolation_level=None)
        try:
            planter.execute(
                "CREATE TRIGGER planted BEFORE INSERT ON journal_events WHEN NEW.event_type = 'RESTART_IN_DOUBT' "
                "AND NEW.call_id = 'o-fwd' BEGIN SELECT RAISE(ABORT, 'injected'); END"
            )
        finally:
            planter.close()
        with pytest.raises(sqlite3.IntegrityError):
            journal.classify_orphans()
    cleanup = sqlite3.connect(orphaned, isolation_level=None)
    try:
        cleanup.execute("DROP TRIGGER planted")
    finally:
        cleanup.close()
    assert states(orphaned) == rows_before
    assert snapshots.events(orphaned) == events_before


def test_p2_43_fencing_error_when_a_newer_holder_took_the_token(orphaned: Path) -> None:
    """P2-43: a changed fence token makes classification raise FencingError and change nothing."""

    with Journal.open(orphaned) as journal:
        raw = sqlite3.connect(orphaned, isolation_level=None)
        try:
            raw.execute("UPDATE proxy_leases SET fence_token = '" + "f" * 64 + "' WHERE id = 1")
        finally:
            raw.close()
        tampered_lease = snapshots.lease_row(orphaned)
        before_states, before_events = states(orphaned), snapshots.events(orphaned)
        with pytest.raises(FencingError):
            journal.classify_orphans()
    assert states(orphaned) == before_states
    assert snapshots.events(orphaned) == before_events
    assert snapshots.lease_row(orphaned) == tampered_lease


def test_p2_44_lease_error_when_the_lock_file_is_replaced(orphaned: Path) -> None:
    """P2-44: unlink and recreate <db>.lock after adoption; classification raises LeaseError."""

    with Journal.open(orphaned) as journal:
        lock = Path(str(orphaned) + ".lock")
        lock.unlink()
        lock.write_text("")
        before_states, before_events = states(orphaned), snapshots.events(orphaned)
        with pytest.raises(LeaseError):
            journal.classify_orphans()
    assert states(orphaned) == before_states
    assert snapshots.events(orphaned) == before_events


def test_classification_never_runs_on_open(orphaned: Path) -> None:
    """UD-3 (a): opening for verify, report or init does not classify."""

    before = states(orphaned)
    with Journal.open(orphaned, allow_older=True, quick_check=True):
        pass
    with Journal.open(orphaned):
        pass
    assert states(orphaned) == before
