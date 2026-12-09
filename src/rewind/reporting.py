"""Text, JSON, and Markdown reports. These reports do not include fence tokens."""

from __future__ import annotations

import json
import unicodedata
from typing import Any


def render_report(report: dict[str, Any], fmt: str) -> str:
    if fmt == "json":
        return json.dumps(report, indent=2, sort_keys=True) + "\n"
    if fmt == "markdown":
        return _markdown(report)
    if fmt == "text":
        return _text(report)
    raise ValueError(f"unsupported report format: {fmt}")


def _flag(value: object) -> str:
    """Render a tri-state: ``None`` means REWIND cannot know."""

    return "unknown" if value is None else str(bool(value)).lower()


def _durability_rows(report: dict[str, Any]) -> list[tuple[str, str, str]]:
    """``(text key, markdown label, value)`` rows of the durability section, or none for old reports."""

    durability = report.get("durability")
    if not durability:
        return []
    return [
        ("journal_mode", "Journal mode", str(durability["journal_mode"])),
        ("synchronous", "Synchronous", f"{durability['synchronous_name']} ({durability['synchronous']})"),
        ("foreign_keys", "Foreign keys", str(durability["foreign_keys"])),
        ("busy_timeout", "Busy timeout (ms)", str(durability["busy_timeout"])),
        ("fullfsync", "Full fsync", str(durability["fullfsync"])),
        ("fullfsync_required", "Full fsync required", _flag(durability["fullfsync_required"])),
        ("sqlite_version", "SQLite version", str(durability["sqlite_version"])),
        ("allow_tmpfs", "Allow tmpfs", _flag(durability["allow_tmpfs"])),
        ("tmpfs", "On tmpfs", _flag(durability["tmpfs"])),
        ("power_loss_durable", "Power-loss durable", _flag(durability["power_loss_durable"])),
    ]


def _invariant_lines(report: dict[str, Any]) -> list[str]:
    section = report.get("invariants")
    if section is None:
        return []
    found = section["violations"]
    if not found:
        return ["invariants: ok"]
    lines = [f"invariants: {len(found)} violation(s)"]
    for v in found:
        line = f"invariant_violation: {v['invariant']} call_id={v['call_id']} tx_id={v['tx_id']}"
        if v.get("compensation_id"):
            line += f" compensation_id={v['compensation_id']}"
        lines.append(line)
    return lines


def _text(report: dict[str, Any]) -> str:
    counts = report["counts"]
    filesystem = report.get("filesystem") or {}
    lines = [
        "REWIND schema report",
        f"phase: {report['phase']}",
        f"mcp_protocol: {report['mcp_protocol']}",
        f"schema_version: {report['schema_version']}",
        f"migration_required: {str(bool(report.get('migration_required'))).lower()}",
        f"lease_epoch: {report['lease_epoch']}",
        f"integrity: {report['integrity']}",
        f"tables: {counts['tables']}",
        f"triggers: {counts['triggers']}",
        f"indexes: {counts['indexes']}",
        f"explicit_objects: {report['total_explicit_objects']}",
        f"filesystem: {filesystem.get('fs_type', 'unknown')}",
        f"platform: {filesystem.get('system', 'unknown')} {filesystem.get('machine', '')}".rstrip(),
        "exactly_once: false",
        "automatic_retry: false",
        "compensation_execution: false",
    ]
    lines.extend(f"durability.{key}: {value}" for key, _label, value in _durability_rows(report))
    lines.extend(_invariant_lines(report))
    if report.get("migration_required"):
        lines.append("migration required: run 'rewind journal migrate --db PATH' (a backup is written first)")
    return "\n".join(lines) + "\n"


def _markdown(report: dict[str, Any]) -> str:
    counts = report["counts"]
    filesystem = report.get("filesystem") or {}
    rows = [
        ("Phase", str(report["phase"])),
        ("MCP revision", str(report["mcp_protocol"])),
        ("Schema version", str(report["schema_version"])),
        ("Migration required", str(bool(report.get("migration_required"))).lower()),
        ("Lease epoch", str(report["lease_epoch"])),
        ("Integrity", str(report["integrity"])),
        ("Tables", str(counts["tables"])),
        ("Triggers", str(counts["triggers"])),
        ("Indexes", str(counts["indexes"])),
        ("Explicit objects", str(report["total_explicit_objects"])),
        ("Filesystem", str(filesystem.get("fs_type", "unknown"))),
        ("Platform", f"{filesystem.get('system', 'unknown')} {filesystem.get('machine', '')}".rstrip()),
        ("Exactly-once", "false"),
        ("Automatic retry", "false"),
        ("Compensation execution", "false"),
        *((label, value) for _key, label, value in _durability_rows(report)),
    ]
    body = "\n".join(f"| {name} | {value} |" for name, value in rows)
    return (
        "# REWIND schema report\n\n"
        "| Field | Value |\n| --- | --- |\n"
        f"{body}\n\n"
        "Opening this report acquired the single-writer lease and incremented the epoch "
        "when the database already existed.\n"
    )


# --- Phase 3: in-doubt listing and reconciliation report (spec P3-R9, P3-R11, P3-R13) ----------------------

FOOTER = "REWIND has not verified any outcome."
_FALLBACK_NOTE = (
    "A key with trust CALL_ID_FALLBACK identifies the JSON-RPC call only and says nothing about the business operation."
)
_UNKNOWN_NOTE = (
    "ACCEPTED_UNKNOWN is counted as resolved without an established outcome; it is never counted as reconciled."
)
_GUARANTEES = {"exactly_once": False, "automatic_retry": False, "compensation_execution": False}
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})


def escape_text(value: object) -> str:
    """Make a stored string safe to print: control, format and separator characters become ``\\xNN`` escapes.

    Applied to everything an operator or an upstream can influence, so a value never reaches a terminal raw.
    """

    out: list[str] = []
    for char in str(value):
        code = ord(char)
        if unicodedata.category(char) not in _HIDDEN_CATEGORIES:
            out.append(char)
        elif code < 0x100:
            out.append(f"\\x{code:02x}")
        elif code < 0x10000:
            out.append(f"\\u{code:04x}")
        else:
            out.append(f"\\U{code:08x}")
    return "".join(out)


def _cell(value: object) -> str:
    """A markdown table cell: escaped, with ``|`` and the backtick backslash-escaped."""

    return escape_text(value).replace("|", "\\|").replace("`", "\\`")


def _none(value: object) -> str:
    return "none" if value is None else escape_text(value)


def render_in_doubt(calls: list[dict[str, Any]], fmt: str, *, include_resolved: bool) -> str:
    if fmt == "json":
        document = {
            "report": "in-doubt",
            "include_resolved": include_resolved,
            "count": len(calls),
            "calls": calls,
            "verified_by_rewind": False,
        }
        return json.dumps(document, indent=2, sort_keys=True) + "\n"
    if fmt == "markdown":
        return _in_doubt_markdown(calls, include_resolved)
    if fmt == "text":
        return _in_doubt_text(calls, include_resolved)
    raise ValueError(f"unsupported report format: {fmt}")


def _scope(include_resolved: bool) -> str:
    return "including resolved" if include_resolved else "unresolved only"


def _empty_line(include_resolved: bool) -> str:
    return "no IN_DOUBT calls" if include_resolved else "no unresolved IN_DOUBT calls"


def _uses_fallback(calls: list[dict[str, Any]]) -> bool:
    return any(call["business_key_trust"] == "CALL_ID_FALLBACK" for call in calls)


def _resolution_text(resolution: dict[str, Any] | None) -> str:
    if resolution is None:
        return "none"
    return (
        f"decision={escape_text(resolution['decision'])} evidence={_none(resolution['evidence'])} "
        f"resolution_id={resolution['resolution_id']} created_at={escape_text(resolution['created_at'])} "
        f"note={escape_text(resolution['note'] or '')}"
    )


def _in_doubt_text(calls: list[dict[str, Any]], include_resolved: bool) -> str:
    lines = [f"REWIND in-doubt calls ({_scope(include_resolved)})", f"count: {len(calls)}"]
    if not calls:
        lines.append(_empty_line(include_resolved))
    for call in calls:
        last = call["last_event"]
        key = _none(call["business_key"])
        trust = call["business_key_trust"]
        lines += [
            "",
            f"call_id={escape_text(call['call_id'])} tx_id={escape_text(call['tx_id'])}",
            f"  tool_name: {escape_text(call['tool_name'])}",
            f"  jsonrpc_id: {escape_text(call['jsonrpc_id'])}",
            f"  business_key: {key} ({_none(trust) if trust else 'no trust level'})",
            f"  arguments_sha256: {_none(call['arguments_sha256'])}",
            f"  created_at: {escape_text(call['created_at'])}",
            "  last_event: "
            + (
                "none"
                if last is None
                else f"seq={last['seq']} {escape_text(last['event_type'])} at {escape_text(last['created_at'])}"
            ),
            f"  cancel_requested: {_flag(call['cancel_requested'])}",
            f"  resolutions: {call['resolution_count']}",
            f"  current_resolution: {_resolution_text(call['current_resolution'])}",
        ]
    lines.append("")
    if _uses_fallback(calls):
        lines.append(_FALLBACK_NOTE)
    lines += ["verified_by_rewind: false", FOOTER]
    return "\n".join(lines) + "\n"


def _in_doubt_markdown(calls: list[dict[str, Any]], include_resolved: bool) -> str:
    lines = [f"# REWIND in-doubt calls ({_scope(include_resolved)})", "", f"Count: {len(calls)}", ""]
    if not calls:
        lines += [_empty_line(include_resolved) + ".", ""]
    else:
        lines += [
            "| Call | Tx | Tool | JSON-RPC id | Business key | Key trust | Arguments SHA-256 | Created | "
            "Last event | Cancel requested | Resolutions | Current resolution |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for call in calls:
            last = call["last_event"]
            last_text = "none" if last is None else f"{last['seq']} {last['event_type']} {last['created_at']}"
            resolution = call["current_resolution"]
            lines.append(
                "| "
                + " | ".join(
                    _cell(value)
                    for value in (
                        call["call_id"],
                        call["tx_id"],
                        call["tool_name"],
                        call["jsonrpc_id"],
                        "none" if call["business_key"] is None else call["business_key"],
                        "none" if call["business_key_trust"] is None else call["business_key_trust"],
                        "none" if call["arguments_sha256"] is None else call["arguments_sha256"],
                        call["created_at"],
                        last_text,
                        _flag(call["cancel_requested"]),
                        call["resolution_count"],
                        _resolution_text(resolution),
                    )
                )
                + " |"
            )
        lines.append("")
    if _uses_fallback(calls):
        lines += [_FALLBACK_NOTE, ""]
    lines += ["verified_by_rewind: false", "", FOOTER]
    return "\n".join(lines) + "\n"


def render_reconciliation(summary: dict[str, Any], fmt: str, *, schema_version: int | None, lease_epoch: int) -> str:
    document = {
        "report": "reconciliation",
        "schema_version": schema_version,
        "lease_epoch": lease_epoch,
        **summary,
        "guarantees": dict(_GUARANTEES),
        "verified_by_rewind": False,
    }
    if fmt == "json":
        return json.dumps(document, indent=2, sort_keys=True) + "\n"
    if fmt == "markdown":
        return _reconciliation_markdown(document)
    if fmt == "text":
        return _reconciliation_text(document)
    raise ValueError(f"unsupported report format: {fmt}")


def _state(entry: dict[str, Any]) -> str:
    state = "current" if entry["current"] else "superseded"
    return state if entry["outcome_established"] else f"{state}, no established outcome"


def _reconciliation_text(doc: dict[str, Any]) -> str:
    lines = [
        "REWIND reconciliation report",
        f"schema_version: {doc['schema_version']}",
        f"lease_epoch: {doc['lease_epoch']}",
        f"in_doubt_total: {doc['in_doubt_total']}",
        f"unresolved: {doc['unresolved']}",
        f"resolved: {doc['resolved']}",
    ]
    lines += [f"resolved.{name}: {count}" for name, count in doc["resolved_by_decision"].items()]
    lines.append(f"superseded_resolutions: {doc['superseded_resolutions']}")
    lines.append("transactions:" if doc["transactions"] else "transactions: none")
    for tx in doc["transactions"]:
        by_decision = " ".join(f"{name}={count}" for name, count in tx["resolved_by_decision"].items())
        lines.append(
            f"  tx_id={escape_text(tx['tx_id'])} in_doubt_total={tx['in_doubt_total']} "
            f"unresolved={tx['unresolved']} resolved={tx['resolved']} {by_decision}"
        )
    lines.append("history (resolution_id order):" if doc["history"] else "history: none")
    for entry in doc["history"]:
        lines.append(
            f"  resolution_id={entry['resolution_id']} call_id={escape_text(entry['call_id'])} "
            f"tx_id={escape_text(entry['tx_id'])} decision={escape_text(entry['decision'])} "
            f"evidence={_none(entry['evidence'])} created_at={escape_text(entry['created_at'])} [{_state(entry)}]"
        )
        lines.append(f"    note: {escape_text(entry['note'] or '')}")
    lines += [
        "exactly_once: false",
        "automatic_retry: false",
        "compensation_execution: false",
        "verified_by_rewind: false",
        _UNKNOWN_NOTE,
        FOOTER,
    ]
    return "\n".join(lines) + "\n"


def _reconciliation_markdown(doc: dict[str, Any]) -> str:
    rows = [
        ("Schema version", doc["schema_version"]),
        ("Lease epoch", doc["lease_epoch"]),
        ("IN_DOUBT total", doc["in_doubt_total"]),
        ("Unresolved", doc["unresolved"]),
        ("Resolved", doc["resolved"]),
        *((f"Resolved: {name}", count) for name, count in doc["resolved_by_decision"].items()),
        ("Superseded resolutions", doc["superseded_resolutions"]),
        ("Exactly-once", "false"),
        ("Automatic retry", "false"),
        ("Compensation execution", "false"),
        ("Verified by REWIND", "false"),
    ]
    lines = ["# REWIND reconciliation report", "", "| Field | Value |", "| --- | --- |"]
    lines += [f"| {name} | {_cell(value)} |" for name, value in rows]
    lines += ["", "## Per transaction", ""]
    if doc["transactions"]:
        lines += [
            "| Tx | IN_DOUBT | Unresolved | Resolved | CONFIRMED_APPLIED | CONFIRMED_NOT_APPLIED | ACCEPTED_UNKNOWN |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for tx in doc["transactions"]:
            decisions = tx["resolved_by_decision"]
            cells = (
                tx["tx_id"], tx["in_doubt_total"], tx["unresolved"], tx["resolved"],
                decisions["CONFIRMED_APPLIED"], decisions["CONFIRMED_NOT_APPLIED"], decisions["ACCEPTED_UNKNOWN"],
            )  # fmt: skip
            lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")
    else:
        lines.append("none")
    lines += ["", "## Resolution history", ""]
    if doc["history"]:
        lines += [
            "| Call | Tx | Resolution | Decision | Evidence | State | Note | Created |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for entry in doc["history"]:
            history_cells = (
                entry["call_id"], entry["tx_id"], entry["resolution_id"], entry["decision"],
                "none" if entry["evidence"] is None else entry["evidence"], _state(entry),
                entry["note"] or "", entry["created_at"],
            )  # fmt: skip
            lines.append("| " + " | ".join(_cell(cell) for cell in history_cells) + " |")
    else:
        lines.append("none")
    lines += ["", _UNKNOWN_NOTE, "", FOOTER]
    return "\n".join(lines) + "\n"
