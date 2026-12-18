"""``rewind compensation plan|run|resolve|supplement|list`` (Phase 5 spec P5-R9 to P5-R18).

Only ``run`` starts an upstream. ``plan``, ``resolve``, ``supplement`` and ``list`` never contact one. No command
here retries, replays or re-sends anything, and every outcome printed is "reported by the upstream", not verified.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from pathlib import Path
from typing import Any

from rewind.cli_common import HELP_FLAGS, parse, parse_environment, safe_stdout, stderr
from rewind.compensation.runner import (
    DEFAULT_CALL_TIMEOUT_MS,
    MAX_CALL_TIMEOUT_MS,
    RunnerConfig,
    RunResult,
    run_compensation,
)
from rewind.compensation.source import load_source_file
from rewind.constants import (
    DEFAULT_DISCOVERY_TIMEOUT_MS,
    DEFAULT_MAX_DISCOVERY_PAGES,
    DEFAULT_MAX_FRAME_BYTES,
    DEFAULT_SHUTDOWN_GRACE_MS,
)
from rewind.contracts.loader import load_contract
from rewind.errors import CompensationRefusedError
from rewind.journal.compensations import COMP_DECISIONS
from rewind.journal.resolutions import EVIDENCE_VALUES
from rewind.journal.store import Journal
from rewind.reporting import escape_text, render_compensations

UPSTREAM_NOTE = "reported by the upstream; REWIND has not verified that the compensation changed anything"
_FORMATS = ("text", "json", "markdown")
_INTEGER = re.compile(r"[0-9]+")


def compensation(argv: list[str]) -> int:
    handlers = {
        "plan": _plan,
        "run": _run,
        "resolve": _resolve,
        "supplement": _supplement,
        "list": _list,
    }
    if not argv or argv[0] in HELP_FLAGS:
        print(
            "usage: rewind compensation {plan,run,resolve,supplement,list} ...\n"
            "Plan, run (the only command that contacts an upstream, once), record operator evidence for,\n"
            "supplement or list compensations. Nothing is retried or re-sent; no outcome is verified by REWIND.\n"
            "Run 'rewind compensation COMMAND --help' for one command."
        )
        return 0
    handler = handlers.get(argv[0])
    if handler is None:
        stderr(f"unknown compensation command {argv[0]}; expected one of {', '.join(handlers)}")
        return 2
    return handler(argv[1:])


def _minor(text: str | None, what: str) -> int | None:
    """A minor-unit amount from the command line. Floats, signs and words are refusals, not usage errors."""

    if text is None:
        return None
    if not _INTEGER.fullmatch(text):
        raise CompensationRefusedError(f"{what} must be a non-negative integer in minor units")
    return int(text)


def _plan(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind compensation plan",
        description=(
            "Plan the compensation of one eligible call: one row and one event. Sends nothing and contacts no "
            "upstream. The source file holds the call's input and result (REWIND stores neither); it is checked "
            "against the journal's hashes, used once and never stored."
        ),
    )
    parser.add_argument("call_id")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--tx", required=True, metavar="TX_ID")
    parser.add_argument("--contract", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path, help='JSON {"input": ..., "result": ...}')
    parser.add_argument(
        "--attest-output", action="store_true", help="the operator attests the result of an IN_DOUBT call"
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--allow-tmpfs", action="store_true")
    options = parse(parser, argv)
    if isinstance(options, int):
        return options
    safe_stdout()
    contract = load_contract(options.contract)
    source = load_source_file(options.source)
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False, quick_check=True)
    try:
        planned = journal.plan_compensation(
            contract,
            call_id=options.call_id,
            tx_id=options.tx,
            source=source,
            attest_output=options.attest_output,
        )
    finally:
        journal.close()
    if options.format == "json":
        document = {
            "compensation_id": planned.compensation_id,
            "call_id": planned.call_id,
            "tx_id": planned.tx_id,
            "tool": planned.tool,
            "request_sha256": planned.request_sha256,
            "target_amount_minor": planned.target_amount_minor,
            "currency_code": planned.currency_code,
            "minor_unit_exponent": planned.minor_unit_exponent,
            "output_attested": planned.output_attested,
        }
        print(json.dumps(document, sort_keys=True, ensure_ascii=False))
        return 0
    print(
        f"planned compensation_id={planned.compensation_id} call_id={escape_text(planned.call_id)} "
        f"tool={escape_text(planned.tool)} request_sha256={planned.request_sha256}"
    )
    if planned.target_amount_minor is not None:
        print(f"target={planned.target_amount_minor} {planned.currency_code}")
    return 0


def _run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rewind compensation run",
        usage=(
            "rewind compensation run COMPENSATION_ID --db PATH --contract PATH --source FILE [options] "
            "--upstream COMMAND..."
        ),
        description=(
            "Send exactly one compensating tools/call for a planned compensation, after the intent is durable. "
            "A reply that was not observed and recorded leaves the compensation COMPENSATION_IN_DOUBT; nothing is "
            "ever sent twice. --upstream must be the last option. Exit 0: complete; 1: partial, failed, in doubt or "
            "not recorded; 2: refused before the intent was recorded."
        ),
    )
    parser.add_argument("compensation_id")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--contract", required=True, type=Path)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--attest-output", action="store_true")
    parser.add_argument("--timeout-ms", default=str(DEFAULT_CALL_TIMEOUT_MS), metavar="N", help="1 to 600000")
    parser.add_argument("--allow-tmpfs", action="store_true")
    parser.add_argument("--replace-env", action="store_true")
    parser.add_argument("--env", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--max-frame-bytes", type=int, default=DEFAULT_MAX_FRAME_BYTES, metavar="N")
    parser.add_argument("--shutdown-grace-ms", type=int, default=DEFAULT_SHUTDOWN_GRACE_MS, metavar="N")
    parser.add_argument("--discovery-timeout-ms", type=int, default=DEFAULT_DISCOVERY_TIMEOUT_MS, metavar="N")
    parser.add_argument("--max-discovery-pages", type=int, default=DEFAULT_MAX_DISCOVERY_PAGES, metavar="N")
    return parser


def _run(argv: list[str]) -> int:
    parser = _run_parser()
    index = argv.index("--upstream") if "--upstream" in argv else len(argv)
    if HELP_FLAGS.intersection(argv[:index]):
        parser.print_help()
        return 0
    if index == len(argv) or index + 1 == len(argv):
        stderr("run requires --upstream COMMAND...")
        return 2
    upstream = argv[index + 1 :]
    options = parse(parser, argv[:index])
    if isinstance(options, int):
        return options
    if not _INTEGER.fullmatch(options.timeout_ms) or not 1 <= int(options.timeout_ms) <= MAX_CALL_TIMEOUT_MS:
        stderr(f"--timeout-ms must be an integer from 1 to {MAX_CALL_TIMEOUT_MS}")
        return 2
    if options.max_frame_bytes < 1 or options.shutdown_grace_ms < 0:
        stderr("invalid frame or grace limit")
        return 2
    if options.discovery_timeout_ms < 1 or options.max_discovery_pages < 1:
        stderr("invalid discovery limit")
        return 2
    environment = parse_environment(options.replace_env, options.env)
    if isinstance(environment, int):
        return environment
    safe_stdout()
    contract = load_contract(options.contract)
    source = load_source_file(options.source)
    config = RunnerConfig(
        max_frame_bytes=options.max_frame_bytes,
        shutdown_grace_ms=options.shutdown_grace_ms,
        discovery_timeout_ms=options.discovery_timeout_ms,
        max_discovery_pages=options.max_discovery_pages,
        call_timeout_ms=int(options.timeout_ms),
    )
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False, quick_check=True)
    try:
        classified = journal.classify_compensation_orphans()
        if classified:
            stderr(f"restart classification: {classified} compensation(s) set to COMPENSATION_IN_DOUBT")
        prepared = journal.prepare_compensation_run(
            contract, options.compensation_id, source, attest_output=options.attest_output
        )
        result = asyncio.run(run_compensation(journal, prepared, upstream, environment, config, stderr))
    finally:
        journal.close()
    return _report_run(options.compensation_id, result)


def _report_run(compensation_id: str, result: RunResult) -> int:
    if result.kind == "observed":
        assert result.classification is not None
        outcome = result.classification
        parts = [f"compensation outcome: {outcome.state} compensation_id={compensation_id}"]
        if outcome.state != "COMPENSATION_IN_DOUBT":
            parts.append("evidence=RESPONSE_CONFIRMED")
        if outcome.reversed_minor is not None:
            parts.append(f"reversed_minor={outcome.reversed_minor} remaining_minor={outcome.remaining_minor}")
        print(" ".join(parts))
        if outcome.reason:
            print(f"reason: {outcome.reason}")
        if outcome.partial_non_monetary:
            print("partial (non-monetary), derived from the contract's partial_rule; stored as COMPENSATION_FAILED")
        print(UPSTREAM_NOTE)
        return 0 if outcome.state == "COMPENSATION_COMPLETE" else 1
    if result.kind == "lost":
        stderr(
            f"compensation outcome unknown: {result.reason}; compensation_id={compensation_id} is "
            "COMPENSATION_IN_DOUBT and was not re-sent; record what you establish with 'rewind compensation resolve'"
        )
    else:
        stderr(
            f"compensation outcome unknown and not recorded: {result.reason}; compensation_id={compensation_id} "
            "will be COMPENSATION_IN_DOUBT at the next command; it was not re-sent"
        )
    return 1


def _resolve(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind compensation resolve",
        description=(
            "Record what an operator established about one COMPENSATION_IN_DOUBT compensation. Writes one "
            "resolution row and one event; never contacts an upstream. COMP_ACCEPTED_UNKNOWN takes no evidence "
            "and leaves the compensation in doubt. --contract is needed only to allow COMP_CONFIRMED_PARTIAL for a "
            "non-monetary compensation whose contract declares partial_rule."
        ),
    )
    parser.add_argument("compensation_id")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--decision", required=True, choices=COMP_DECISIONS)
    parser.add_argument("--reversed-minor", default=None, metavar="N")
    parser.add_argument("--evidence", choices=EVIDENCE_VALUES, default=None)
    parser.add_argument("--note", required=True, help="why; 1 to 2000 characters, no control characters")
    parser.add_argument("--supersede", action="store_true")
    parser.add_argument("--contract", type=Path, default=None)
    parser.add_argument("--allow-tmpfs", action="store_true")
    options = parse(parser, argv)
    if isinstance(options, int):
        return options
    safe_stdout()
    reversed_minor = _minor(options.reversed_minor, "--reversed-minor")
    contract = None if options.contract is None else load_contract(options.contract)
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False, quick_check=True)
    try:
        classified = journal.classify_compensation_orphans()
        if classified:
            stderr(f"restart classification: {classified} compensation(s) set to COMPENSATION_IN_DOUBT")
        partial_rule = contract is not None and journal.compensation_partial_rule_declared(
            contract, options.compensation_id
        )
        resolution_id = journal.resolve_compensation(
            options.compensation_id,
            decision=options.decision,
            evidence=options.evidence,
            note=options.note,
            reversed_minor=reversed_minor,
            partial_rule_declared=partial_rule,
            supersede=options.supersede,
        )
        state = journal.compensation_state(options.compensation_id)
    finally:
        journal.close()
    print(
        f"resolved compensation_id={options.compensation_id} decision={options.decision} "
        f"evidence={options.evidence or 'none'} resolution_id={resolution_id} state={state}"
    )
    if options.decision == "COMP_ACCEPTED_UNKNOWN":
        print("no outcome was established; the compensation remains COMPENSATION_IN_DOUBT")
    return 0


def _supplement(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind compensation supplement",
        description=(
            "Record money an operator established was reversed after a COMPENSATION_PARTIAL outcome. One adjustment "
            "and one event; the parent row and its snapshot are never rewritten. Moves no money and contacts no "
            "upstream."
        ),
    )
    parser.add_argument("compensation_id")
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--amount-minor", required=True, metavar="N")
    parser.add_argument("--evidence", required=True, choices=EVIDENCE_VALUES)
    parser.add_argument("--note", required=True)
    parser.add_argument("--allow-tmpfs", action="store_true")
    options = parse(parser, argv)
    if isinstance(options, int):
        return options
    safe_stdout()
    amount = _minor(options.amount_minor, "--amount-minor")
    assert amount is not None
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False, quick_check=True)
    try:
        adjustment_id = journal.supplement_compensation(
            options.compensation_id, amount_minor=amount, evidence=options.evidence, note=options.note
        )
    finally:
        journal.close()
    print(
        f"supplemented compensation_id={options.compensation_id} adjustment_id={adjustment_id} "
        f"amount_minor={amount} evidence={options.evidence}"
    )
    return 0


def list_options(prog: str, description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description=description)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--format", choices=_FORMATS, default="text")
    parser.add_argument("--call", default=None, metavar="CALL_ID")
    parser.add_argument("--tx", default=None, metavar="TX_ID")
    parser.add_argument("--allow-tmpfs", action="store_true")
    return parser


def print_compensations(options: argparse.Namespace) -> int:
    safe_stdout()
    if (options.call is None) != (options.tx is None):
        stderr("--call and --tx must be given together (call ids are per transaction)")
        return 2
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False)
    try:
        assert journal.epoch is not None
        document: dict[str, Any] = journal.compensation_report(call_id=options.call, tx_id=options.tx)
        rendered = render_compensations(
            document, options.format, schema_version=journal.schema_version, lease_epoch=journal.epoch
        )
    finally:
        journal.close()
    print(rendered, end="")
    return 0


def _list(argv: list[str]) -> int:
    parser = list_options(
        "rewind compensation list",
        "List compensations with their effective status, history and operator resolutions. Opening the journal "
        "takes the single-writer lease and increments the epoch. Every outcome is reported by the upstream or an "
        "operator; REWIND verifies none.",
    )
    options = parse(parser, argv)
    if isinstance(options, int):
        return options
    return print_compensations(options)
