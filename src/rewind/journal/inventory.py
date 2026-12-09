"""Canonical phase 1 schema inventory.

``transactions`` and ``proxy_sessions`` are proposed names. The written
baseline requires nine tables but names seven of them. The four index names
are also proposed. See docs/schema.md.
"""

from __future__ import annotations

EXPECTED_TABLES = frozenset(
    {
        "schema_meta",
        "proxy_leases",
        "transactions",
        "proxy_sessions",
        "tool_calls",
        "journal_events",
        "compensation_calls",
        "compensation_adjustments",
        "operator_resolutions",
    }
)

EXPECTED_TRIGGERS = frozenset(
    {
        "validate_comp_adjustment_insert",
        "prevent_compensation_snapshot_update",
        "prevent_journal_events_update",
        "prevent_journal_events_delete",
        "prevent_comp_adjustments_update",
        "prevent_comp_adjustments_delete",
        "prevent_operator_resolutions_update",
        "prevent_operator_resolutions_delete",
    }
)

EXPECTED_INDEXES = frozenset(
    {
        "idx_journal_events_call",
        "idx_compensation_adjustments_parent",
        "idx_operator_resolutions_call",
        "idx_tool_calls_business_key",
    }
)

# Objects added by schema version 4 (Phase 5 spec P5-R4). Versions 1 to 3 keep the 21-object inventory above.
V4_TABLES = frozenset({"compensation_events"})
V4_TRIGGERS = frozenset({"prevent_compensation_events_update", "prevent_compensation_events_delete"})
V4_INDEXES = frozenset({"idx_compensation_events_parent"})


def expected_tables(version: int) -> frozenset[str]:
    return EXPECTED_TABLES | V4_TABLES if version >= 4 else EXPECTED_TABLES


def expected_triggers(version: int) -> frozenset[str]:
    return EXPECTED_TRIGGERS | V4_TRIGGERS if version >= 4 else EXPECTED_TRIGGERS


def expected_indexes(version: int) -> frozenset[str]:
    return EXPECTED_INDEXES | V4_INDEXES if version >= 4 else EXPECTED_INDEXES


def expected_object_count(version: int) -> int:
    return len(expected_tables(version)) + len(expected_triggers(version)) + len(expected_indexes(version))


PROPOSED_TABLES = frozenset({"transactions", "proxy_sessions"})
PROPOSED_INDEXES = EXPECTED_INDEXES

TERMINAL_COMPENSATION_STATES = frozenset({"COMPENSATION_FAILED", "COMPENSATION_COMPLETE"})
NONTERMINAL_COMPENSATION_STATES = frozenset({"COMPENSATION_PLANNED", "COMPENSATION_PARTIAL", "COMPENSATION_IN_DOUBT"})


def is_terminal_compensation(state: str) -> bool:
    """COMPENSATION_IN_DOUBT is unresolved and is not a terminal state."""

    return state in TERMINAL_COMPENSATION_STATES
