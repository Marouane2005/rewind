"""The test-side checker learns I17 to I24 (Phase 5 spec P5-R20): a valid journal passes and each plant is found."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from tests.support import comp_calls as h12
from tests.support import comp_contracts as h13
from tests.support.invariants import assert_valid, violations

from rewind.compensation.classify import PARTIAL, Classification
from rewind.journal.store import Journal

T = "2026-12-09T00:00:00Z"


@pytest.fixture
def base(tmp_path: Path) -> tuple[Path, str]:
    """A v4 journal with one observed call, its monetary plan and a dispatched, partial, adjusted compensation."""

    db = tmp_path / "journal.sqlite"
    contract = h13.load(h13.MONETARY_BLOCK)
    with Journal.open(db) as journal:
        h12.open_session(journal)
        fixture = h12.make_call(journal, "c-1", "observed")
        planned = journal.plan_compensation(
            contract, call_id=fixture.call_id, tx_id=fixture.tx_id, source=fixture.source
        )
        journal.record_compensation_intent(planned.compensation_id, planned.request_sha256)
        journal.record_compensation_forwarded(planned.compensation_id)
        journal.record_compensation_outcome(
            planned.compensation_id, Classification(PARTIAL, reversed_minor=400, remaining_minor=600), "a" * 64
        )
        journal.supplement_compensation(
            planned.compensation_id, amount_minor=100, evidence="EXTERNALLY_RECONCILED", note="seen"
        )
        h12.make_call(journal, "c-2", "intent")
        h12.make_call(journal, "c-3", "in-doubt")
    return db, planned.compensation_id


def test_p5_58_a_valid_v4_journal_passes_strict_mode(base: tuple[Path, str]) -> None:
    db, _comp = base
    assert violations(db) == set()
    assert_valid(db, expect_epoch=1)


def _sql(*statements: str) -> Callable[[sqlite3.Connection, str], None]:
    def plant(conn: sqlite3.Connection, comp: str) -> None:
        for statement in statements:
            conn.execute(statement.replace("{comp}", comp))

    return plant


_PLAN_EVENT = (
    "INSERT INTO compensation_events (compensation_id, seq, event_type, payload_sha256, created_at) "
    "VALUES ('{id}', 1, 'COMPENSATION_PLANNED', '" + "b" * 64 + "', '" + T + "')"
)


def _extra_row(comp_id: str, call: str, extra_columns: str = "", extra_values: str = "") -> str:
    return (
        "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, created_at"
        f"{extra_columns}) VALUES ('{comp_id}', '{call}', '{h12.TX}', 'COMPENSATION_PLANNED', '{T}'{extra_values})"
    )


PLANTS: dict[str, tuple[str, Callable[[sqlite3.Connection, str], None]]] = {
    "I17": (
        "x17",
        _sql(_extra_row("x17", "c-2"), _PLAN_EVENT.replace("{id}", "x17")),  # the call is INTENT_RECORDED
    ),
    "I18": (
        "x18",
        _sql(
            _extra_row("x18", "c-1"),
            _PLAN_EVENT.replace("{id}", "x18"),
            "INSERT INTO compensation_events (compensation_id, seq, event_type, created_at) "
            f"VALUES ('x18', 2, 'COMPENSATION_FORWARDED', '{T}')",  # forwarded with no intent
        ),
    ),
    "I19": ("{comp}", _sql("UPDATE compensation_calls SET dispatch_recorded = 0 WHERE compensation_id = '{comp}'")),
    "I20": (
        "x20",
        _sql(
            _extra_row("x20", "c-1", ", resolved_at", ", '" + T + "'"),  # PLANNED, yet resolved_at is set
            _PLAN_EVENT.replace("{id}", "x20"),
        ),
    ),
    "I21": (
        "x21",
        _sql(
            _extra_row(
                "x21",
                "c-1",
                ", target_amount_minor, reversed_amount_minor, remaining_amount_minor, currency_code, "
                "minor_unit_exponent",
                ", 50, 0, 50, 'EUR', 2",  # a snapshot with no monetary plan amount
            ),
            _PLAN_EVENT.replace("{id}", "x21"),
        ),
    ),
    "I22": (
        "{comp}",
        _sql(
            "INSERT INTO compensation_adjustments (compensation_id, currency_code, adjustment_amount_minor, "
            "cumulative_reversed_minor, remaining_after_minor, created_at) "
            f"VALUES ('{{comp}}', 'EUR', 100, 600, 400, '{T}')"  # no matching ADJUSTED event
        ),
    ),
    "I23": (
        "{comp}",
        _sql(
            "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, created_at) "
            f"VALUES ('c-1', '{h12.TX}', '{{comp}}', 'COMP_ACCEPTED_UNKNOWN', NULL, 'n', '{T}')"
        ),
    ),
}


# Review fix: what P5-R20 says I22 and I23 check beyond pairing. Each entry is (invariant, key, plant).
EXTRA_PLANTS: dict[str, tuple[str, str, Callable[[sqlite3.Connection, str], None]]] = {
    "i22-adjusted-event-without-evidence": (
        "I22",
        "{comp}",
        _sql(
            "INSERT INTO compensation_adjustments (compensation_id, currency_code, adjustment_amount_minor, "
            "cumulative_reversed_minor, remaining_after_minor, created_at) "
            f"VALUES ('{{comp}}', 'EUR', 100, 600, 400, '{T}')",
            "INSERT INTO compensation_events (compensation_id, seq, event_type, outcome, amount_minor, currency_code, "
            f"created_at) VALUES ('{{comp}}', 6, 'COMPENSATION_ADJUSTED', 'COMPENSATION_PARTIAL', 100, 'EUR', '{T}')",
        ),
    ),
    "i23-resolution-after-a-terminal-outcome": (
        "I23",
        "{comp}",
        _sql(
            "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, created_at) "
            f"VALUES ('c-1', '{h12.TX}', '{{comp}}', 'COMP_CONFIRMED_COMPLETE', 'EXTERNALLY_RECONCILED', 'n', '{T}')",
            "INSERT INTO compensation_events (compensation_id, seq, event_type, evidence_kind, outcome, created_at) "
            f"VALUES ('{{comp}}', 6, 'COMPENSATION_RESOLVED', 'EXTERNALLY_RECONCILED', 'COMPENSATION_COMPLETE', '{T}')",
        ),
    ),
}


@pytest.mark.parametrize("name", sorted(EXTRA_PLANTS))
def test_p5_58_i22_evidence_and_i23_position_are_detected(name: str, base: tuple[Path, str]) -> None:
    db, comp = base
    invariant, key, plant = EXTRA_PLANTS[name]
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        plant(conn, comp)
    finally:
        conn.close()
    assert (invariant, (key.replace("{comp}", comp),)) in violations(db)


@pytest.mark.parametrize("invariant", sorted(PLANTS))
def test_p5_58_each_plant_is_detected(invariant: str, base: tuple[Path, str]) -> None:
    db, comp = base
    key, plant = PLANTS[invariant]
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        plant(conn, comp)
    finally:
        conn.close()
    found = violations(db)
    assert (invariant, (key.replace("{comp}", comp),)) in found, found


def test_p5_58_i24_two_live_compensations_of_one_call(base: tuple[Path, str]) -> None:
    db, _comp = base
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        conn.execute(
            _extra_row("x24", "c-1", ", dispatch_recorded", ", 1").replace(
                "'COMPENSATION_PLANNED'", "'COMPENSATION_IN_DOUBT'"
            )
        )
        conn.execute(_PLAN_EVENT.replace("{id}", "x24"))
    finally:
        conn.close()
    assert ("I24", ("c-1", h12.TX)) in violations(db)
