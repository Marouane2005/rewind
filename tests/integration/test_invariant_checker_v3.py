"""H3+ self-test (the checker half of P3-58): I13 to I16 and the amended I3, I4, I5.

Each case plants one call named ``bad`` in an otherwise valid journal by direct SQL and asserts that the set
the checker reports **equals** the expected one. The production ``rewind journal verify`` learns the same
invariants in step 3 and is tested against the same cases there (P3-50 to P3-57).

Two plan rows cannot be built with exactly the single violation they name, and the cases below record the
real sets instead: a resolution row on a call that is not ``IN_DOUBT`` (P3-53) also has no legitimate
``OPERATOR_RESOLVED`` event, so it is ``{I13, I16}``; and an ``OPERATOR_RESOLVED`` event after a state other
than ``IN_DOUBT`` (P3-51) breaks I4 as well as I3 unless the history before it is an ``IN_DOUBT`` one.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support import snapshots
from tests.support.in_doubt import CALLS, build_in_doubt_journal
from tests.support.invariants import InvariantViolation, assert_valid, violations

BAD = ("bad", "t1")
Plant = Callable[[sqlite3.Connection], None]


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("h3plus") / "journal.sqlite"
    journal = build_in_doubt_journal(db)
    # A healthy history: a resolution and a superseding one on the TRANSPORT_LOST call, one on the restart call.
    for call, supersede, decision, evidence in (
        (CALLS["lost"], False, "CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED"),
        (CALLS["lost"], True, "ACCEPTED_UNKNOWN", None),
        (CALLS["restart"], False, "CONFIRMED_NOT_APPLIED", "RESPONSE_CONFIRMED"),
    ):
        journal.resolve_in_doubt(
            call_id=call[0], tx_id=call[1], decision=decision, evidence=evidence, note="n", supersede=supersede
        )
    journal.close()
    return db


def _call(conn: sqlite3.Connection, state: str) -> None:
    conn.execute(
        "INSERT INTO tool_calls (call_id, tx_id, jsonrpc_id, tool_name, state, created_at) "
        "VALUES ('bad', 't1', 'bad', 'echo', ?, 'now')",
        (state,),
    )


def _events(conn: sqlite3.Connection, *events: tuple[str, str | None, str | None]) -> None:
    for seq, (event_type, evidence, sha) in enumerate(events, start=1):
        conn.execute(
            "INSERT INTO journal_events (call_id, tx_id, seq, event_type, evidence_kind, payload_sha256, created_at) "
            "VALUES ('bad', 't1', ?, ?, ?, ?, 'now')",
            (seq, event_type, evidence, sha),
        )


def _resolution(
    conn: sqlite3.Connection, decision: str, evidence: str | None, compensation_id: str | None = None
) -> None:
    conn.execute(
        "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, created_at) "
        "VALUES ('bad', 't1', ?, ?, ?, 'planted', 'now')",
        (compensation_id, decision, evidence),
    )


HISTORY_DOUBT = [("INTENT_RECORDED", None, None), ("FORWARDED", None, None), ("TRANSPORT_LOST", "TRANSPORT_LOST", None)]
RESOLVED = ("OPERATOR_RESOLVED", "EXTERNALLY_RECONCILED", None)
SHA = "d" * 64


def _plant(state: str, events: list[tuple[str, str | None, str | None]], *resolutions: tuple[str, str | None]) -> Plant:
    def plant(conn: sqlite3.Connection) -> None:
        _call(conn, state)
        _events(conn, *events)
        for decision, evidence in resolutions:
            _resolution(conn, decision, evidence)

    return plant


GOOD = ("CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED")


def _plant_compensation_row(conn: sqlite3.Connection) -> None:
    """A row that names a compensation belongs to Phase 5 and is not judged, whatever its decision."""

    _call(conn, "RESPONSE_OBSERVED")
    _events(
        conn,
        ("INTENT_RECORDED", None, None),
        ("FORWARDED", None, None),
        ("RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA),
    )
    conn.execute(
        "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, created_at) "
        "VALUES ('comp-bad', 'bad', 't1', 'COMPENSATION_IN_DOUBT', 'now')"
    )
    _resolution(conn, "note", None, "comp-bad")


CASES: dict[str, tuple[Plant, set[str]]] = {
    "valid-resolved": (_plant("IN_DOUBT", [*HISTORY_DOUBT, RESOLVED], GOOD), set()),
    "I3-I13-resolved-history-but-row-is-response-observed": (
        _plant("RESPONSE_OBSERVED", [*HISTORY_DOUBT, RESOLVED], GOOD),
        {"I3", "I13"},
    ),
    "I4-resolved-after-forwarded": (
        _plant("IN_DOUBT", [HISTORY_DOUBT[0], HISTORY_DOUBT[1], RESOLVED], GOOD),
        {"I4"},
    ),
    "I4-forwarded-twice": (_plant("FORWARDED", [HISTORY_DOUBT[0], HISTORY_DOUBT[1], HISTORY_DOUBT[1]]), {"I4"}),
    "I4-in-doubt-twice-without-a-resolution": (
        _plant("IN_DOUBT", [*HISTORY_DOUBT, ("RESTART_IN_DOUBT", None, None)]),
        {"I4"},
    ),
    "I5-event-with-a-payload-hash": (
        _plant("IN_DOUBT", [*HISTORY_DOUBT, ("OPERATOR_RESOLVED", "EXTERNALLY_RECONCILED", SHA)], GOOD),
        {"I5", "I16"},
    ),
    "I13-row-on-a-response-observed-call": (
        _plant(
            "RESPONSE_OBSERVED",
            [
                ("INTENT_RECORDED", None, None),
                ("FORWARDED", None, None),
                ("RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA),
            ],
            GOOD,
        ),
        {"I13", "I16"},
    ),
    "I13-row-on-a-pending-call": (
        _plant("INTENT_RECORDED", [("INTENT_RECORDED", None, None)], GOOD),
        {"I13", "I16"},
    ),
    "I14-decision-outside-the-vocabulary": (
        _plant("IN_DOUBT", [*HISTORY_DOUBT, ("OPERATOR_RESOLVED", None, None)], ("MAYBE", None)),
        {"I14"},
    ),
    "I15-unknown-with-evidence": (
        _plant(
            "IN_DOUBT",
            [*HISTORY_DOUBT, ("OPERATOR_RESOLVED", "RESPONSE_CONFIRMED", None)],
            ("ACCEPTED_UNKNOWN", "RESPONSE_CONFIRMED"),
        ),
        {"I15"},
    ),
    "I15-confirmed-without-evidence": (
        _plant("IN_DOUBT", [*HISTORY_DOUBT, ("OPERATOR_RESOLVED", None, None)], ("CONFIRMED_NOT_APPLIED", None)),
        {"I15"},
    ),
    "I16-row-without-an-event": (_plant("IN_DOUBT", HISTORY_DOUBT, GOOD), {"I16"}),
    "I16-event-without-a-row": (_plant("IN_DOUBT", [*HISTORY_DOUBT, RESOLVED]), {"I16"}),
    "I16-evidence-differs-between-row-and-event": (
        _plant("IN_DOUBT", [*HISTORY_DOUBT, ("OPERATOR_RESOLVED", "RESPONSE_CONFIRMED", None)], GOOD),
        {"I16"},
    ),
    "compensation-rows-are-not-judged-in-phase-3": (_plant_compensation_row, set()),
}


def test_the_template_is_valid(template: Path) -> None:
    assert violations(template) == set()
    assert len([e for e in snapshots.events(template) if e["event_type"] == "OPERATOR_RESOLVED"]) == 3


@pytest.mark.parametrize("name", list(CASES))
def test_p3_58_checker_reports_exactly_the_expected_invariants(name: str, template: Path, tmp_path: Path) -> None:
    plant, expected = CASES[name]
    db = tmp_path / "journal.sqlite"
    shutil.copy2(template, db)
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        plant(conn)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    found = violations(db)
    assert found == {(inv, BAD) for inv in expected}
    if expected:
        with pytest.raises(InvariantViolation):
            assert_valid(db)
    else:
        assert_valid(db)
