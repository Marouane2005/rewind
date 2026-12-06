"""H8: ``IN_DOUBT`` fixture builder (Journal API part).

Builds one journal with a call in every state a resolution can meet. The ``IN_DOUBT`` origins reachable
without a live proxy are ``TRANSPORT_LOST`` and ``RESTART_IN_DOUBT``; the origins that need a killed
proxy (CP2 to CP5, CP8) are built from real killed sessions in ``tests/subprocess/test_resolve_sessions.py``.
"""

from __future__ import annotations

from pathlib import Path

from rewind.journal.store import Journal

SHA = "a" * 64
TX = "t1"
RESTART_TX = "t0"
# name -> (call_id, tx_id)
CALLS = {
    "restart": ("c-restart", RESTART_TX),
    "lost": ("c-lost", TX),
    "intent": ("c-intent", TX),
    "forwarded": ("c-forwarded", TX),
    "cancel": ("c-cancel", TX),
    "response": ("c-response", TX),
}


def _intent(journal: Journal, call_id: str, tx_id: str) -> None:
    journal.record_tool_intent(
        call_id=call_id,
        tx_id=tx_id,
        jsonrpc_id=call_id,
        tool_name="echo",
        business_key=f"k-{call_id}",
        business_key_trust="CALL_ID_FALLBACK",
        arguments_sha256=SHA,
    )


def _forward(journal: Journal, call_id: str, tx_id: str) -> None:
    journal.mark_tool_state(
        call_id=call_id, tx_id=tx_id, state="FORWARDED", event_type="FORWARDED", only_from="INTENT_RECORDED"
    )


def build_in_doubt_journal(db: Path) -> Journal:
    """Create the journal at ``db`` and return it open, holding the lease."""

    first = Journal.open(db)
    first.record_proxy_session(session_id="s0", tx_id=RESTART_TX)
    _intent(first, "c-restart", RESTART_TX)
    _forward(first, "c-restart", RESTART_TX)
    first.close()
    journal = Journal.open(db)
    assert journal.classify_orphans() == 1  # the previous holder's FORWARDED call: RESTART_IN_DOUBT
    journal.record_proxy_session(session_id="s1", tx_id=TX)
    _intent(journal, "c-lost", TX)
    _forward(journal, "c-lost", TX)
    journal.mark_tool_state(
        call_id="c-lost",
        tx_id=TX,
        state="IN_DOUBT",
        event_type="TRANSPORT_LOST",
        evidence_kind="TRANSPORT_LOST",
        only_from="FORWARDED",
    )
    _intent(journal, "c-intent", TX)
    _intent(journal, "c-forwarded", TX)
    _forward(journal, "c-forwarded", TX)
    _intent(journal, "c-cancel", TX)
    journal.mark_tool_state(
        call_id="c-cancel",
        tx_id=TX,
        state="CANCEL_REQUESTED",
        event_type="CANCEL_REQUESTED",
        only_from="INTENT_RECORDED",
    )
    _intent(journal, "c-response", TX)
    _forward(journal, "c-response", TX)
    journal.mark_tool_state(
        call_id="c-response",
        tx_id=TX,
        state="RESPONSE_OBSERVED",
        event_type="RESPONSE_OBSERVED",
        evidence_kind="RESPONSE_CONFIRMED",
        payload_sha256=SHA,
        only_from="FORWARDED",
    )
    return journal


def build_resolved_journal(db: Path) -> None:
    """The H8 journal plus a healthy resolution history: a resolution and a superseding one on the
    ``TRANSPORT_LOST`` call, one resolution on the restart call. The journal is closed on return."""

    journal = build_in_doubt_journal(db)
    for call, supersede, decision, evidence in (
        (CALLS["lost"], False, "CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED"),
        (CALLS["lost"], True, "ACCEPTED_UNKNOWN", None),
        (CALLS["restart"], False, "CONFIRMED_NOT_APPLIED", "RESPONSE_CONFIRMED"),
    ):
        journal.resolve_in_doubt(
            call_id=call[0], tx_id=call[1], decision=decision, evidence=evidence, note="n", supersede=supersede
        )
    journal.close()


def _lost(journal: Journal, call_id: str, tx_id: str, *, trust: str, cancel: bool = False) -> None:
    journal.record_tool_intent(
        call_id=call_id,
        tx_id=tx_id,
        jsonrpc_id=f"rpc-{call_id}",
        tool_name=f"tool-{call_id}",
        business_key=f"key-{call_id}",
        business_key_trust=trust,
        arguments_sha256=SHA,
    )
    _forward(journal, call_id, tx_id)
    if cancel:
        journal.mark_tool_state(
            call_id=call_id,
            tx_id=tx_id,
            state="CANCEL_REQUESTED",
            event_type="CANCEL_REQUESTED",
            only_from="FORWARDED",
        )
    journal.mark_tool_state(
        call_id=call_id,
        tx_id=tx_id,
        state="IN_DOUBT",
        event_type="TRANSPORT_LOST",
        evidence_kind="TRANSPORT_LOST",
        only_from="CANCEL_REQUESTED" if cancel else "FORWARDED",
    )


# call_id -> (tx_id, business_key_trust) of the extra calls of the reconciliation journal
EXTRA = {
    "c-cancel-late": (TX, "CLIENT_SUPPLIED_KEY"),
    "c-contract": (TX, "CONTRACT_DERIVED_KEY"),
    "c-upstream": (TX, "UPSTREAM_ISSUED_ID"),
}


def build_reconciliation_journal(db: Path) -> None:
    """H8 plus extra origins and a mixed resolution history. The journal is closed on return.

    ``IN_DOUBT`` calls (oldest first): ``c-restart`` (resolved twice, current ``ACCEPTED_UNKNOWN``),
    ``c-lost`` (unresolved, ``CALL_ID_FALLBACK``), ``c-cancel-late`` (unresolved, cancel requested before the
    transport was lost), ``c-contract`` (``CONFIRMED_NOT_APPLIED``), ``c-upstream`` (``CONFIRMED_APPLIED``).
    Totals: 5 calls, 2 unresolved, 3 resolved, 1 superseded resolution, 4 history rows.
    """

    journal = build_in_doubt_journal(db)
    for call_id, (tx_id, trust) in EXTRA.items():
        _lost(journal, call_id, tx_id, trust=trust, cancel=call_id == "c-cancel-late")
    resolutions = (
        ("c-restart", RESTART_TX, "CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED", False),
        ("c-restart", RESTART_TX, "ACCEPTED_UNKNOWN", None, True),
        ("c-contract", TX, "CONFIRMED_NOT_APPLIED", "RESPONSE_CONFIRMED", False),
        ("c-upstream", TX, "CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED", False),
    )
    for call_id, tx_id, decision, evidence, supersede in resolutions:
        journal.resolve_in_doubt(
            call_id=call_id,
            tx_id=tx_id,
            decision=decision,
            evidence=evidence,
            note=f"checked {call_id}",
            supersede=supersede,
        )
    journal.close()
