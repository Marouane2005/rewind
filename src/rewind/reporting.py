"""Text, JSON, and Markdown reports. These reports do not include fence tokens."""

from __future__ import annotations

import json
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
    lines.extend(f"invariant_violation: {v['invariant']} call_id={v['call_id']} tx_id={v['tx_id']}" for v in found)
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
