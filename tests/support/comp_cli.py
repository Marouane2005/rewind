"""Helpers for the compensation commands: a v4 journal with one eligible call, files on disk, CLI runners."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rewind.journal.store import Journal
from tests.support import comp_calls as h12
from tests.support import comp_contracts as h13
from tests.support.cli import run_cli
from tests.support.crash import Receipts
from tests.support.launcher import Fault, launched_command, launched_env
from tests.support.proc import FAKE_UPSTREAM


@dataclass
class CompEnv:
    """A journal holding call ``c-1`` of ``kind`` plus the contract and source files that match it."""

    tmp: Path
    db: Path
    contract: Path
    source: Path
    call_id: str
    tx_id: str
    receipts: Path
    block: dict[str, Any] | None
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def log(self) -> Receipts:
        return Receipts(self.receipts)


def make_env(
    tmp: Path,
    block: dict[str, Any] | None = None,
    *,
    kind: str = "observed",
    result: dict[str, Any] | None = None,
    input_value: dict[str, Any] | None = None,
) -> CompEnv:
    block = h13.NON_MONETARY_BLOCK if block is None else block
    db = tmp / "journal.sqlite"
    contract = tmp / "contract.yaml"
    contract.write_text(h13.contract_text(block))
    with Journal.open(db) as journal:
        h12.open_session(journal)
        fixture = h12.make_call(journal, "c-1", kind, result=result, input_value=input_value)
    source = tmp / "source.json"
    source.write_text(json.dumps(fixture.source))
    return CompEnv(tmp, db, contract, source, fixture.call_id, fixture.tx_id, tmp / "receipts.jsonl", block)


def plan_args(env: CompEnv, *extra: str) -> list[str | Path]:
    return [
        "compensation", "plan", env.call_id, "--db", env.db, "--tx", env.tx_id,
        "--contract", env.contract, "--source", env.source, *extra,
    ]  # fmt: skip


def plan(env: CompEnv, *extra: str) -> subprocess.CompletedProcess[str]:
    return run_cli(*plan_args(env, *extra))


def plan_id(env: CompEnv) -> str:
    completed = plan(env)
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.split("compensation_id=")[1].split()[0]


def run_command(env: CompEnv, comp_id: str, *extra: str, upstream: list[str] | None = None) -> list[str | Path]:
    return [
        "compensation", "run", comp_id, "--db", env.db, "--contract", env.contract, "--source", env.source,
        *extra, "--upstream", *(upstream or [sys.executable, str(FAKE_UPSTREAM)]),
    ]  # fmt: skip


def fake_env(env: CompEnv, mode: str | None = "reply", **more: str) -> dict[str, str]:
    values = {"REWIND_FAKE_RECEIPTS": str(env.receipts), "REWIND_FAKE_EXTRA_TOOLS": "cancel_order"}
    if mode is not None:
        values["REWIND_FAKE_COMP_MODE"] = mode
    values.update(more)
    return values


def run(
    env: CompEnv,
    comp_id: str,
    mode: str | None = "reply",
    *extra: str,
    result: dict[str, Any] | None = None,
    **more: str,
) -> subprocess.CompletedProcess[str]:
    values = fake_env(env, mode, **more)
    if result is not None:
        values["REWIND_FAKE_COMP_RESULT"] = json.dumps(result)
    return run_cli(*run_command(env, comp_id, *extra), env=values)


def run_faulted(
    env: CompEnv, comp_id: str, faults: list[Fault], mode: str | None = "reply", *extra: str, **more: str
) -> subprocess.CompletedProcess[str]:
    child = launched_env(faults)
    child.update(fake_env(env, mode, **more))
    command = launched_command(run_command(env, comp_id, *extra))
    return subprocess.run(
        command, env=child, capture_output=True, text=True, check=False, timeout=60, stdin=subprocess.DEVNULL
    )


def rows(db: Path, sql: str, *params: object) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def comp_row(db: Path, comp_id: str) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return dict(conn.execute("SELECT * FROM compensation_calls WHERE compensation_id = ?", (comp_id,)).fetchone())
    finally:
        conn.close()


def event_types(db: Path, comp_id: str) -> list[str]:
    return [
        str(r[0])
        for r in rows(db, "SELECT event_type FROM compensation_events WHERE compensation_id = ? ORDER BY seq", comp_id)
    ]


def counts(db: Path) -> tuple[int, int, int, int]:
    """(compensation rows, events, resolutions, adjustments): what a refusal must leave unchanged."""

    return (
        rows(db, "SELECT COUNT(*) FROM compensation_calls")[0][0],
        rows(db, "SELECT COUNT(*) FROM compensation_events")[0][0],
        rows(db, "SELECT COUNT(*) FROM operator_resolutions")[0][0],
        rows(db, "SELECT COUNT(*) FROM compensation_adjustments")[0][0],
    )


# --- rows in a chosen state, built through the Journal API (no upstream) --------------------------------------


def _planned(journal: Journal, env: CompEnv, contract_block: dict[str, Any] | None = None) -> str:
    contract = h13.load(env.block if contract_block is None else contract_block)
    source = json.loads(env.source.read_text())
    return journal.plan_compensation(contract, call_id=env.call_id, tx_id=env.tx_id, source=source).compensation_id


def make_in_doubt(env: CompEnv) -> str:
    """Plan, record the intent and the forward, then lose the transport: ``COMPENSATION_IN_DOUBT``."""

    with Journal.open(env.db) as journal:
        comp_id = _planned(journal, env)
        request = rows(env.db, "SELECT payload_sha256 FROM compensation_events WHERE compensation_id = ?", comp_id)[0][
            0
        ]
        journal.record_compensation_intent(comp_id, request)
        journal.record_compensation_forwarded(comp_id)
        journal.record_compensation_transport_lost(comp_id)
    return comp_id


def make_outcome(env: CompEnv, reversed_minor: int | None, state: str) -> str:
    """Plan and dispatch, then record an observed outcome (``reversed_minor`` is None for a non-monetary row)."""

    from rewind.compensation.classify import Classification

    with Journal.open(env.db) as journal:
        comp_id = _planned(journal, env)
        request = rows(env.db, "SELECT payload_sha256 FROM compensation_events WHERE compensation_id = ?", comp_id)[0][
            0
        ]
        journal.record_compensation_intent(comp_id, request)
        journal.record_compensation_forwarded(comp_id)
        target = rows(env.db, "SELECT amount_minor FROM compensation_events WHERE compensation_id = ?", comp_id)[0][0]
        remaining = None if reversed_minor is None else target - reversed_minor
        journal.record_compensation_outcome(comp_id, Classification(state, reversed_minor, remaining), "c" * 64)
    return comp_id


def build_every_status(tmp: Path) -> tuple[Path, dict[str, str]]:
    """A v4 journal holding one compensation in each effective status, and two currencies. Returns ids by name."""

    from rewind.compensation.classify import COMPLETE, FAILED, PARTIAL, Classification

    db = tmp / "journal.sqlite"
    usd_block = {**h13.MONETARY_BLOCK, "monetary": {**h13.MONETARY_BLOCK["monetary"], "currency_code": "USD"}}
    contracts = {
        "eur": h13.load(h13.MONETARY_BLOCK),
        "usd": h13.load(usd_block),
        "plain": h13.load(h13.NON_MONETARY_BLOCK),
    }
    ids: dict[str, str] = {}
    with Journal.open(db) as journal:
        h12.open_session(journal)

        def plan(name: str, contract: str, amount: int = 1000) -> str:
            call = h12.make_call(
                journal, f"c-{name}", "observed", input_value={"sku": "widget", "amount_minor": amount}
            )
            planned = journal.plan_compensation(
                contracts[contract], call_id=call.call_id, tx_id=call.tx_id, source=call.source
            )
            ids[name] = planned.compensation_id
            return planned.request_sha256

        def dispatch(name: str, request: str) -> None:
            journal.record_compensation_intent(ids[name], request)
            journal.record_compensation_forwarded(ids[name])

        plan("planned", "plain")
        dispatch("unobserved", plan("unobserved", "plain"))
        request = plan("in_doubt", "plain")
        dispatch("in_doubt", request)
        journal.record_compensation_transport_lost(ids["in_doubt"])
        for name, state, reversed_minor, contract, amount in (
            ("complete", COMPLETE, 1000, "eur", 1000),
            ("partial", PARTIAL, 400, "eur", 1000),
            ("effective", PARTIAL, 400, "eur", 1000),
            ("failed", FAILED, 0, "eur", 1000),
            ("usd", COMPLETE, 500, "usd", 500),
        ):
            dispatch(name, plan(name, contract, amount))
            journal.record_compensation_outcome(
                ids[name], Classification(state, reversed_minor, amount - reversed_minor), "d" * 64
            )
        journal.supplement_compensation(ids["effective"], amount_minor=600, evidence="EXTERNALLY_RECONCILED", note="n")
        dispatch("non_monetary", plan("non_monetary", "plain"))
        journal.record_compensation_transport_lost(ids["non_monetary"])
        journal.resolve_compensation(
            ids["non_monetary"],
            decision="COMP_CONFIRMED_PARTIAL",
            evidence="EXTERNALLY_RECONCILED",
            note="half of it, per the ledger",
            partial_rule_declared=True,
        )
    return db, ids
