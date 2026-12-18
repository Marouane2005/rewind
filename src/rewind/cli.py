"""Command line interface for REWIND."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sqlite3
import sys
from pathlib import Path
from typing import Any

from rewind import MCP_PROTOCOL_VERSION, __version__
from rewind.cli_common import HELP_FLAGS, parse, parse_environment, safe_stdout, stderr
from rewind.cli_compensation import compensation, print_compensations
from rewind.constants import (
    DEFAULT_DISCOVERY_TIMEOUT_MS,
    DEFAULT_MAX_DISCOVERY_PAGES,
    DEFAULT_MAX_FRAME_BYTES,
    DEFAULT_SHUTDOWN_GRACE_MS,
)
from rewind.contracts.loader import load_contract
from rewind.contracts.models import Contract
from rewind.errors import RewindError
from rewind.journal.resolutions import DECISIONS, EVIDENCE_VALUES
from rewind.journal.sqlerrors import classify_sqlite_error
from rewind.journal.store import Journal
from rewind.platform.filesystem import validate_database_directory
from rewind.proxy.framing import write_frame_unlocked
from rewind.proxy.session import ProxyConfig, ProxySession, SessionIO
from rewind.proxy.stdio import ByteReader, ByteWriter, open_reader, open_writer
from rewind.reporting import escape_text, render_in_doubt, render_reconciliation, render_report

_HELP_FLAGS = HELP_FLAGS
_parse = parse
_stderr = stderr
_safe_stdout = safe_stdout


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in _HELP_FLAGS:
        _print_help()
        return 0
    if args[0] in {"-V", "--version"}:
        print(f"rewind {__version__} mcp/{MCP_PROTOCOL_VERSION}")
        return 0
    commands = {
        "proxy": _proxy,
        "journal": _journal,
        "report": _report,
        "compensation": compensation,
        "contract": _contract,
        "fs": _fs,
    }
    command, rest = args[0], args[1:]
    handler = commands.get(command)
    if handler is None:
        _stderr(f"unknown command {command}; run 'rewind --help'")
        return 2
    try:
        return handler(rest)
    except RewindError as exc:
        _stderr(str(exc))
        return 2
    except sqlite3.Error as exc:
        # A SQLite error that escaped the journal layer (for example while reading a report) is still
        # reported as one classified line, never as a traceback (spec P2-R25).
        _stderr(str(classify_sqlite_error(exc)))
        return 2
    except KeyboardInterrupt:
        return 1


def _proxy_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rewind proxy",
        usage="rewind proxy --db PATH --contract PATH [options] --upstream COMMAND...",
        description="Run the stdio proxy in front of one MCP server. --upstream must be the last option.",
    )
    parser.add_argument("--db", required=True, type=Path, help="SQLite journal path")
    parser.add_argument("--contract", required=True, type=Path, help="contract YAML file")
    parser.add_argument("--allow-tmpfs", action="store_true", help="allow a tmpfs database directory")
    parser.add_argument(
        "--replace-env",
        action="store_true",
        help="start the upstream with only the --env variables instead of inheriting the environment",
    )
    parser.add_argument(
        "--env",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="upstream environment variable; requires --replace-env",
    )
    parser.add_argument("--max-frame-bytes", type=int, default=DEFAULT_MAX_FRAME_BYTES, metavar="N")
    parser.add_argument("--shutdown-grace-ms", type=int, default=DEFAULT_SHUTDOWN_GRACE_MS, metavar="N")
    parser.add_argument("--discovery-timeout-ms", type=int, default=DEFAULT_DISCOVERY_TIMEOUT_MS, metavar="N")
    parser.add_argument("--max-discovery-pages", type=int, default=DEFAULT_MAX_DISCOVERY_PAGES, metavar="N")
    return parser


def _proxy(argv: list[str]) -> int:
    parser = _proxy_parser()
    index = argv.index("--upstream") if "--upstream" in argv else len(argv)
    if _HELP_FLAGS.intersection(argv[:index]):
        parser.print_help()
        return 0
    if index == len(argv):
        _stderr("proxy requires --upstream COMMAND...")
        return 2
    upstream = argv[index + 1 :]
    if not upstream:
        _stderr("--upstream requires a command")
        return 2
    options = _parse(parser, argv[:index])
    if isinstance(options, int):
        return options
    if options.max_frame_bytes < 1 or options.shutdown_grace_ms < 0:
        _stderr("invalid frame or grace limit")
        return 2
    if options.discovery_timeout_ms < 1 or options.max_discovery_pages < 1:
        _stderr("invalid discovery limit")
        return 2
    environment = parse_environment(options.replace_env, options.env)
    if isinstance(environment, int):
        return environment
    contract = load_contract(options.contract)
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=True, quick_check=True)
    try:
        # Spec S3 (UD-3 a): a separate fenced write after adoption, before the upstream starts and before
        # this session records its own transaction. A failure here exits 2 without starting the upstream.
        classified = journal.classify_orphans()
    except BaseException:
        journal.close()
        raise
    _stderr(f"restart classification: {classified} row(s) set to IN_DOUBT")
    if journal.compensations_classified:
        _stderr(
            f"restart classification: {journal.compensations_classified} compensation(s) set to COMPENSATION_IN_DOUBT"
        )
    config = ProxyConfig(
        max_frame_bytes=options.max_frame_bytes,
        shutdown_grace_ms=options.shutdown_grace_ms,
        discovery_timeout_ms=options.discovery_timeout_ms,
        max_discovery_pages=options.max_discovery_pages,
    )
    try:
        return asyncio.run(
            _serve(
                config=config,
                journal=journal,
                contract=contract,
                upstream=upstream,
                environment=environment,
            )
        )
    finally:
        journal.close()


async def _serve(
    *,
    config: ProxyConfig,
    journal: Journal,
    contract: Contract,
    upstream: list[str],
    environment: dict[str, str] | None,
) -> int:
    down_reader = await open_reader(sys.stdin.buffer)
    down_writer = await open_writer(sys.stdout.buffer)
    try:
        try:
            process = await asyncio.create_subprocess_exec(
                *upstream,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=environment,
            )
        except OSError as exc:
            detail = exc.strerror or str(exc)
            _stderr(f"failed to start upstream: {detail}")
            return 1
        try:
            return await _run_session(config, journal, contract, process, down_reader, down_writer)
        finally:
            await _terminate(process)
    finally:
        down_writer.close()
        with contextlib.suppress(BrokenPipeError, ConnectionResetError, RuntimeError):
            await down_writer.wait_closed()


async def _run_session(
    config: ProxyConfig,
    journal: Journal,
    contract: Contract,
    process: asyncio.subprocess.Process,
    down_reader: ByteReader,
    down_writer: ByteWriter,
) -> int:
    upstream_stdin = process.stdin
    assert upstream_stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None

    async def send_down(message: dict[str, Any]) -> bool:
        return await write_frame_unlocked(down_writer, message, config.max_frame_bytes)

    async def send_up(message: dict[str, Any]) -> bool:
        return await write_frame_unlocked(upstream_stdin, message, config.max_frame_bytes)

    async def close_upstream() -> None:
        if not upstream_stdin.is_closing():
            upstream_stdin.close()
            try:
                await upstream_stdin.wait_closed()
            except (BrokenPipeError, ConnectionResetError, RuntimeError):
                return

    session = ProxySession(
        config=config,
        journal=journal,
        contract=contract,
        io=SessionIO(send_down, send_up, close_upstream),
        log=_stderr,
    )
    return await session.run(down_reader, process.stdout, process.stderr)


async def _terminate(process: asyncio.subprocess.Process) -> None:
    if process.returncode is not None:
        return
    process.terminate()
    try:
        await asyncio.wait_for(process.wait(), timeout=1)
    except TimeoutError:
        process.kill()
        await process.wait()


def _journal(argv: list[str]) -> int:
    if argv[:1] == ["in-doubt"]:
        return _in_doubt(argv[1:])
    if argv[:1] == ["resolve"]:
        return _resolve(argv[1:])
    parser = argparse.ArgumentParser(
        prog="rewind journal",
        description=(
            "Create or adopt (init), verify, or migrate (migrate) a journal. Each takes the single-writer lease; "
            "opening an existing journal increments the fencing epoch. migrate upgrades a schema version 1 "
            "to 3 journal to the latest version (4) after writing a backup next to it; it never downgrades. "
            "'rewind journal in-doubt' and 'rewind journal resolve' list and record operator decisions about "
            "IN_DOUBT calls; run 'rewind journal in-doubt --help' or 'rewind journal resolve --help'."
        ),
    )
    parser.add_argument("action", choices=("init", "verify", "migrate", "in-doubt", "resolve"))
    parser.add_argument("--db", required=True, type=Path, help="SQLite journal path")
    parser.add_argument("--allow-tmpfs", action="store_true", help="allow a tmpfs database directory")
    options = _parse(parser, argv)
    if isinstance(options, int):
        return options
    journal = Journal.open(
        options.db,
        allow_tmpfs=options.allow_tmpfs,
        create=options.action == "init",
        allow_older=options.action == "verify",
        migrate=options.action == "migrate",
        quick_check=options.action == "verify",
    )
    try:
        if options.action == "migrate":
            _print_migration(journal)
        else:
            # Report-only (UD-12): violations are listed and never change the exit status.
            report = journal.status(include_invariants=options.action == "verify")
            print(render_report(report, "text"), end="")
    finally:
        journal.close()
    return 0


def _print_migration(journal: Journal) -> None:
    result = journal.migration
    assert result is not None
    for warning in result.warnings:
        _stderr(f"warning: {warning}")
    if result.already_current:
        print(f"journal is already at schema version {result.to_version}; nothing to migrate")
    else:
        _stderr(
            f"migrated journal schema version {result.from_version} -> {result.to_version} "
            f"(lease epoch {result.epoch_before} -> {result.epoch_after}, applied_at {result.applied_at})"
        )
        print(f"migrated journal from schema version {result.from_version} to {result.to_version}")
    print(f"schema_version: {result.to_version}")
    print(f"lease_epoch: {result.epoch_after}")
    if result.backup_path is not None:
        print(f"backup: {result.backup_path}")


def _report(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind report",
        description=(
            "Print a schema report (schema), the reconciliation of IN_DOUBT calls (reconciliation) or the "
            "compensations (compensation) for an existing journal. Opening it takes the single-writer lease and "
            "increments the epoch."
        ),
    )
    parser.add_argument("action", choices=("schema", "reconciliation", "compensation"))
    parser.add_argument("--db", required=True, type=Path, help="SQLite journal path")
    parser.add_argument("--allow-tmpfs", action="store_true", help="allow a tmpfs database directory")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    parser.add_argument("--call", default=None, metavar="CALL_ID", help="compensation report: one call (needs --tx)")
    parser.add_argument("--tx", default=None, metavar="TX_ID", help="compensation report: its transaction")
    options = _parse(parser, argv)
    if isinstance(options, int):
        return options
    if options.action != "compensation" and (options.call is not None or options.tx is not None):
        _stderr("--call and --tx apply only to 'report compensation'")
        return 2
    if options.action == "compensation":
        return print_compensations(options)
    if options.action == "reconciliation":
        return _reconciliation(options)
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False, allow_older=True)
    try:
        print(render_report(journal.status(), options.format), end="")
    finally:
        journal.close()
    return 0


def _reconciliation(options: argparse.Namespace) -> int:
    _safe_stdout()
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False)
    try:
        assert journal.epoch is not None
        rendered = render_reconciliation(
            journal.reconciliation_summary(),
            options.format,
            schema_version=journal.schema_version,
            lease_epoch=journal.epoch,
        )
    finally:
        journal.close()
    print(rendered, end="")
    return 0


def _in_doubt(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind journal in-doubt",
        description=(
            "List calls in state IN_DOUBT: those REWIND cannot show reached or did not reach the upstream. "
            "By default only unresolved ones. Takes the single-writer lease and increments the epoch. "
            "REWIND has not verified any outcome."
        ),
    )
    parser.add_argument("--db", required=True, type=Path, help="SQLite journal path")
    parser.add_argument("--allow-tmpfs", action="store_true", help="allow a tmpfs database directory")
    parser.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    parser.add_argument("--include-resolved", action="store_true", help="also list calls with an operator resolution")
    options = _parse(parser, argv)
    if isinstance(options, int):
        return options
    _safe_stdout()
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False)
    try:
        rendered = render_in_doubt(
            journal.in_doubt_calls(include_resolved=options.include_resolved),
            options.format,
            include_resolved=options.include_resolved,
        )
    finally:
        journal.close()
    print(rendered, end="")
    return 0


def _resolve(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind journal resolve",
        usage=(
            "rewind journal resolve CALL_ID --db PATH --tx TX_ID --decision DECISION [--evidence EVIDENCE] "
            "--note TEXT [--supersede] [--allow-tmpfs]"
        ),
        description=(
            "Record what an operator established about one IN_DOUBT call. This writes one resolution row and one "
            "event; it never contacts an upstream, never retries and never changes the call's own state. "
            "CONFIRMED_APPLIED and CONFIRMED_NOT_APPLIED need --evidence; ACCEPTED_UNKNOWN takes none and records "
            "that no outcome was established. A call that already has a resolution needs --supersede."
        ),
    )
    parser.add_argument("call_id", help="the call to resolve")
    parser.add_argument("--db", required=True, type=Path, help="SQLite journal path")
    parser.add_argument("--tx", required=True, metavar="TX_ID", help="transaction of the call (call ids are per tx)")
    parser.add_argument("--decision", required=True, choices=DECISIONS)
    parser.add_argument("--evidence", choices=EVIDENCE_VALUES, default=None)
    parser.add_argument("--note", required=True, help="why; 1 to 2000 characters, no control characters")
    parser.add_argument("--supersede", action="store_true", help="record a later resolution for a resolved call")
    parser.add_argument("--allow-tmpfs", action="store_true", help="allow a tmpfs database directory")
    options = _parse(parser, argv)
    if isinstance(options, int):
        return options
    _safe_stdout()
    # UD-26: this write runs quick_check, so damage that schema verification does not read is refused first.
    journal = Journal.open(options.db, allow_tmpfs=options.allow_tmpfs, create=False, quick_check=True)
    try:
        resolution_id = journal.resolve_in_doubt(
            call_id=options.call_id,
            tx_id=options.tx,
            decision=options.decision,
            evidence=options.evidence,
            note=options.note,
            supersede=options.supersede,
        )
    finally:
        journal.close()
    print(
        f"resolved call_id={escape_text(options.call_id)} tx_id={escape_text(options.tx)} "
        f"decision={options.decision} evidence={options.evidence or 'none'} resolution_id={resolution_id}"
    )
    return 0


def _contract(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="rewind contract", description="Validate a contract YAML file.")
    parser.add_argument("action", choices=("validate",))
    parser.add_argument("path", type=Path, help="contract YAML file")
    options = _parse(parser, argv)
    if isinstance(options, int):
        return options
    contract = load_contract(options.path)
    print(f"contract ok server={contract.server_name} tools={len(contract.tools)} version={contract.contract_version}")
    return 0


def _fs(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="rewind fs",
        description="Check that the filesystem holding a database path is on the allowlist.",
    )
    parser.add_argument("action", choices=("check",))
    parser.add_argument("path", type=Path, help="database path; its directory need not exist yet")
    parser.add_argument("--allow-tmpfs", action="store_true", help="allow a tmpfs database directory")
    options = _parse(parser, argv)
    if isinstance(options, int):
        return options
    report = validate_database_directory(options.path, allow_tmpfs=options.allow_tmpfs)
    print(f"filesystem ok type={report.fs_type} system={report.system} machine={report.machine} bits={report.bits}")
    return 0


def _print_help() -> None:
    text = f"""\
rewind {__version__} — transactional recovery proxy for MCP (stdio proxy, durable journal, reconciliation)

usage:
  rewind proxy --db PATH --contract PATH [options] --upstream COMMAND...
  rewind journal init|verify|migrate --db PATH [--allow-tmpfs]
  rewind journal in-doubt --db PATH [--include-resolved] [--format text|json|markdown] [--allow-tmpfs]
  rewind journal resolve CALL_ID --db PATH --tx TX_ID --decision DECISION [--evidence EVIDENCE]
                         --note TEXT [--supersede] [--allow-tmpfs]
  rewind compensation plan CALL_ID --db PATH --tx TX_ID --contract PATH --source FILE [--attest-output]
                         [--format text|json] [--allow-tmpfs]
  rewind compensation run COMPENSATION_ID --db PATH --contract PATH --source FILE [--attest-output]
                         [--timeout-ms N] [proxy environment and limit options] --upstream COMMAND...
  rewind compensation resolve COMPENSATION_ID --db PATH --decision DECISION [--reversed-minor N]
                         [--evidence EVIDENCE] --note TEXT [--supersede] [--contract PATH] [--allow-tmpfs]
  rewind compensation supplement COMPENSATION_ID --db PATH --amount-minor N --evidence EVIDENCE --note TEXT
  rewind compensation list --db PATH [--format text|json|markdown] [--call CALL_ID --tx TX_ID] [--allow-tmpfs]
  rewind report schema|reconciliation|compensation --db PATH [--format text|json|markdown] [--allow-tmpfs]
  rewind contract validate PATH
  rewind fs check PATH [--allow-tmpfs]
  rewind --version

Options for proxy, before --upstream:
  --allow-tmpfs             allow a tmpfs database directory
  --replace-env             replace the upstream environment instead of inheriting it
  --env KEY=VALUE           only valid with --replace-env; not merged with the parent
  --max-frame-bytes N       default {DEFAULT_MAX_FRAME_BYTES}
  --shutdown-grace-ms N     default {DEFAULT_SHUTDOWN_GRACE_MS}
  --discovery-timeout-ms N  default {DEFAULT_DISCOVERY_TIMEOUT_MS}
  --max-discovery-pages N   default {DEFAULT_MAX_DISCOVERY_PAGES}

Run 'rewind COMMAND --help' for details on one command.
REWIND does not retry ambiguous calls. It runs a compensation only on an explicit 'rewind compensation run',
sends exactly one compensating call, and never repeats it; an unobserved reply stays IN_DOUBT.
'rewind journal resolve' and 'rewind compensation resolve' record an operator's evidence; REWIND verifies nothing.
'rewind journal migrate' upgrades a version 1, 2 or 3 journal to version 4 (backup first, forward-only);
'rewind proxy' and the compensation commands refuse an older journal until it is migrated.
"""
    print(text, end="")
