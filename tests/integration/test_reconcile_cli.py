"""Reconciliation commands and reports: P3-03 to P3-05 (CLI), P3-40 to P3-49.

``in-doubt`` and ``report reconciliation`` read; ``resolve`` writes one row and one event. All three take the
lease, so each raises the epoch by exactly one and none contacts an upstream.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.integration.test_schema_version_gate import CONTRACT, _make_unsupported
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.damage import FileState
from tests.support.in_doubt import build_reconciliation_journal
from tests.support.invariants import assert_valid
from tests.support.v1_fixture import V1Fixture

from rewind.journal.store import Journal

RESOLVE_ARGS = ("c-lost", "--tx", "t1", "--decision", "ACCEPTED_UNKNOWN", "--note", "n")
FOOTER = "REWIND has not verified any outcome."


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("reconcile") / "journal.sqlite"
    build_reconciliation_journal(db)
    return db


@pytest.fixture
def db(template: Path, tmp_path: Path) -> Path:
    target = tmp_path / "journal.sqlite"
    shutil.copy2(template, target)
    return target


def _commands(db: Path) -> dict[str, list[str | Path]]:
    return {
        "in-doubt": ["journal", "in-doubt", "--db", db],
        "resolve": ["journal", "resolve", *RESOLVE_ARGS, "--db", db],
        "report-reconciliation": ["report", "reconciliation", "--db", db],
    }


def _proxy_command(db: Path, marker: Path) -> list[str | Path]:
    return [
        "proxy", "--db", db, "--contract", CONTRACT, "--upstream",
        sys.executable, "-c", f"open({str(marker)!r}, 'w')",
    ]  # fmt: skip


def _all_commands(db: Path, tmp_path: Path) -> dict[str, list[str | Path]]:
    return {
        **_commands(db),
        "proxy": _proxy_command(db, tmp_path / "upstream-started"),
        "init": ["journal", "init", "--db", db],
    }


# --- P3-03, P3-04, P3-05: version gate -----------------------------------------------------------------


@pytest.mark.parametrize("name", ["in-doubt", "resolve", "report-reconciliation", "proxy", "init"])
def test_p3_03_v2_journal_is_refused_with_the_migrate_hint(name: str, v2_journal: V1Fixture, tmp_path: Path) -> None:
    before = FileState.of(v2_journal.path)
    completed = run_cli(*_all_commands(v2_journal.path, tmp_path)[name])
    line = assert_one_line_error(completed)
    assert "rewind journal migrate" in line
    assert FileState.of(v2_journal.path) == before
    assert snapshots.lease_row(v2_journal.path)["epoch"] == v2_journal.epoch
    assert not (tmp_path / "upstream-started").exists()


@pytest.mark.parametrize("name", ["in-doubt", "resolve", "report-reconciliation", "proxy", "init"])
def test_p3_04_v1_journal_is_refused_with_the_migrate_hint(name: str, v1_journal: V1Fixture, tmp_path: Path) -> None:
    before = FileState.of(v1_journal.path)
    line = assert_one_line_error(run_cli(*_all_commands(v1_journal.path, tmp_path)[name]))
    assert "rewind journal migrate" in line
    assert FileState.of(v1_journal.path) == before
    assert not (tmp_path / "upstream-started").exists()


@pytest.mark.parametrize("fixture", ["v1_journal", "v2_journal"])
def test_p3_04_verify_and_report_schema_open_an_older_journal(fixture: str, request: pytest.FixtureRequest) -> None:
    journal: V1Fixture = request.getfixturevalue(fixture)
    version = 1 if fixture == "v1_journal" else 2
    epoch = journal.epoch
    for command in (["journal", "verify"], ["report", "schema"]):
        completed = run_cli(*command, "--db", journal.path)
        assert completed.returncode == 0, completed.stderr
        assert f"schema_version: {version}" in completed.stdout
        assert "migration_required: true" in completed.stdout
        epoch += 1
        assert snapshots.lease_row(journal.path)["epoch"] == epoch


@pytest.mark.parametrize("name", ["in-doubt", "resolve", "report-reconciliation"])
def test_p3_05_a_newer_version_is_refused(name: str, tmp_path: Path) -> None:
    db = tmp_path / "journal.sqlite"
    _make_unsupported(db, 5)
    before = snapshots.file_sha256(db)
    line = assert_one_line_error(run_cli(*_commands(db)[name]))
    assert "unsupported schema version 5" in line
    assert snapshots.file_sha256(db) == before


def test_new_commands_need_an_existing_journal(tmp_path: Path) -> None:
    for name, args in _commands(tmp_path / "missing.sqlite").items():
        assert "does not exist" in assert_one_line_error(run_cli(*args)), name
    assert not (tmp_path / "missing.sqlite").exists()


# --- P3-40 to P3-43: in-doubt -------------------------------------------------------------------------


def _json(db: Path, *extra: str) -> dict[str, Any]:
    completed = run_cli("journal", "in-doubt", "--db", db, "--format", "json", *extra)
    assert completed.returncode == 0, completed.stderr
    parsed: dict[str, Any] = json.loads(completed.stdout)
    return parsed


def test_p3_40_default_lists_only_unresolved_in_creation_order(db: Path) -> None:
    report = _json(db)
    assert [c["call_id"] for c in report["calls"]] == ["c-lost", "c-cancel-late"]
    assert report["verified_by_rewind"] is False
    assert report["include_resolved"] is False
    first = report["calls"][0]
    assert set(first) == {
        "call_id", "tx_id", "tool_name", "jsonrpc_id", "business_key", "business_key_trust",
        "arguments_sha256", "created_at", "last_event", "cancel_requested", "resolution_count",
        "resolution_status", "current_resolution",
    }  # fmt: skip
    assert first["tx_id"] == "t1" and first["business_key_trust"] == "CALL_ID_FALLBACK"
    assert first["arguments_sha256"] == "a" * 64
    assert first["last_event"]["event_type"] == "TRANSPORT_LOST" and first["last_event"]["seq"] == 3
    assert first["resolution_count"] == 0 and first["current_resolution"] is None
    assert first["resolution_status"] == "UNRESOLVED"


def test_p3_40_include_resolved_adds_the_current_resolution_and_the_count(db: Path) -> None:
    report = _json(db, "--include-resolved")
    calls = {c["call_id"]: c for c in report["calls"]}
    assert list(calls) == ["c-restart", "c-lost", "c-cancel-late", "c-contract", "c-upstream"]
    restart = calls["c-restart"]
    assert restart["resolution_count"] == 2
    assert restart["current_resolution"]["decision"] == "ACCEPTED_UNKNOWN"
    assert restart["current_resolution"]["evidence"] is None
    assert restart["current_resolution"]["note"] == "checked c-restart"
    assert restart["resolution_status"] == "ACCEPTED_UNKNOWN"
    assert calls["c-contract"]["current_resolution"]["decision"] == "CONFIRMED_NOT_APPLIED"
    assert calls["c-contract"]["current_resolution"]["evidence"] == "RESPONSE_CONFIRMED"
    assert calls["c-lost"]["current_resolution"] is None


def test_p3_40_text_and_markdown_forms(db: Path) -> None:
    text = run_cli("journal", "in-doubt", "--db", db)
    assert text.returncode == 0 and text.stderr == ""
    assert "call_id=c-lost" in text.stdout and "call_id=c-cancel-late" in text.stdout
    assert "c-upstream" not in text.stdout
    assert text.stdout.rstrip("\n").endswith(FOOTER)
    markdown = run_cli("journal", "in-doubt", "--db", db, "--format", "markdown", "--include-resolved")
    assert markdown.returncode == 0
    assert markdown.stdout.startswith("# REWIND in-doubt calls")
    assert "| c-upstream |" in markdown.stdout
    assert FOOTER in markdown.stdout


def test_p3_41_nothing_unresolved_and_no_calls_at_all(db: Path, tmp_path: Path) -> None:
    for call, tx in (("c-lost", "t1"), ("c-cancel-late", "t1")):
        done = run_cli(
            "journal", "resolve", call, "--tx", tx, "--decision", "ACCEPTED_UNKNOWN", "--note", "x", "--db", db
        )
        assert done.returncode == 0, done.stderr
    empty = tmp_path / "empty.sqlite"
    assert run_cli("journal", "init", "--db", empty).returncode == 0
    for journal in (db, empty):
        text = run_cli("journal", "in-doubt", "--db", journal)
        assert text.returncode == 0, text.stderr
        assert "no unresolved IN_DOUBT calls" in text.stdout
        assert text.stdout.rstrip("\n").endswith(FOOTER)
        assert _json(journal)["calls"] == []
    assert _json(empty, "--include-resolved")["calls"] == []
    assert "no IN_DOUBT calls" in run_cli("journal", "in-doubt", "--db", empty, "--include-resolved").stdout


def test_p3_42_trust_is_printed_next_to_the_key_and_the_fallback_is_explained(db: Path) -> None:
    text = run_cli("journal", "in-doubt", "--db", db).stdout
    assert "business_key: k-c-lost (CALL_ID_FALLBACK)" in text
    assert "business_key: key-c-cancel-late (CLIENT_SUPPLIED_KEY)" in text
    assert "identifies the JSON-RPC call only" in text
    assert "says nothing about the business operation" in text
    markdown = run_cli("journal", "in-doubt", "--db", db, "--format", "markdown").stdout
    assert "k-c-lost" in markdown and "CALL_ID_FALLBACK" in markdown
    assert "identifies the JSON-RPC call only" in markdown
    token = snapshots.lease_row(db)["fence_token"]
    for output in (text, markdown, json.dumps(_json(db))):
        assert str(token) not in output
        assert "arguments:" not in output  # only the hash is stored and printed


def test_p3_42_no_fallback_note_when_no_listed_call_uses_the_fallback(db: Path) -> None:
    text = run_cli("journal", "in-doubt", "--db", db, "--include-resolved").stdout
    assert "identifies the JSON-RPC call only" in text
    run_cli("journal", "resolve", "c-lost", "--tx", "t1", "--decision", "ACCEPTED_UNKNOWN", "--note", "x", "--db", db)
    after = run_cli("journal", "in-doubt", "--db", db).stdout
    assert "CALL_ID_FALLBACK" not in after and "identifies the JSON-RPC call only" not in after


def test_p3_43_last_event_and_cancel_flag(db: Path) -> None:
    calls = {c["call_id"]: c for c in _json(db, "--include-resolved")["calls"]}
    assert calls["c-cancel-late"]["cancel_requested"] is True
    assert calls["c-cancel-late"]["last_event"]["event_type"] == "TRANSPORT_LOST"
    assert calls["c-cancel-late"]["last_event"]["seq"] == 4  # INTENT, FORWARDED, CANCEL_REQUESTED, TRANSPORT_LOST
    assert calls["c-lost"]["cancel_requested"] is False
    # The last event of a resolved call is its latest OPERATOR_RESOLVED event.
    assert calls["c-restart"]["last_event"]["event_type"] == "OPERATOR_RESOLVED"
    assert calls["c-restart"]["last_event"]["seq"] == 5
    text = run_cli("journal", "in-doubt", "--db", db).stdout
    assert "cancel_requested: true" in text and "cancel_requested: false" in text


# --- P3-44, P3-45: report reconciliation --------------------------------------------------------------


def _report(db: Path) -> dict[str, Any]:
    completed = run_cli("report", "reconciliation", "--db", db, "--format", "json")
    assert completed.returncode == 0, completed.stderr
    parsed: dict[str, Any] = json.loads(completed.stdout)
    return parsed


def test_p3_44_counts_use_the_current_resolution(db: Path) -> None:
    report = _report(db)
    assert report["in_doubt_total"] == 5 and report["unresolved"] == 2 and report["resolved"] == 3
    assert report["unresolved"] + report["resolved"] == report["in_doubt_total"]
    assert report["resolved_by_decision"] == {
        "CONFIRMED_APPLIED": 1,
        "CONFIRMED_NOT_APPLIED": 1,
        "ACCEPTED_UNKNOWN": 1,
    }  # c-restart counts once, by its current (superseding) decision
    assert report["superseded_resolutions"] == 1
    per_tx = {t["tx_id"]: t for t in report["transactions"]}
    assert per_tx["t0"]["in_doubt_total"] == 1 and per_tx["t0"]["resolved"] == 1
    assert per_tx["t1"]["in_doubt_total"] == 4 and per_tx["t1"]["unresolved"] == 2
    for key in ("in_doubt_total", "unresolved", "resolved"):
        assert sum(t[key] for t in report["transactions"]) == report[key]
    assert report["guarantees"] == {  # Phase 5 (P5-R17): compensation runs only on an explicit operator command
        "exactly_once": False,
        "automatic_retry": False,
        "automatic_compensation": False,
        "compensation_execution": "operator-run",
    }
    assert report["verified_by_rewind"] is False


def test_p3_45_history_is_in_resolution_order_with_the_current_one_marked(db: Path) -> None:
    history = _report(db)["history"]
    assert [h["resolution_id"] for h in history] == sorted(h["resolution_id"] for h in history)
    assert [(h["call_id"], h["decision"], h["current"]) for h in history] == [
        ("c-restart", "CONFIRMED_APPLIED", False),
        ("c-restart", "ACCEPTED_UNKNOWN", True),
        ("c-contract", "CONFIRMED_NOT_APPLIED", True),
        ("c-upstream", "CONFIRMED_APPLIED", True),
    ]
    assert history[0]["note"] == "checked c-restart" and history[0]["tx_id"] == "t0"
    assert [h["outcome_established"] for h in history] == [True, False, True, True]
    text = run_cli("report", "reconciliation", "--db", db).stdout
    assert "no established outcome" in text
    assert "current" in text and "superseded" in text
    assert text.rstrip("\n").endswith(FOOTER)
    for needed in ("in_doubt_total: 5", "unresolved: 2", "resolved: 3", "superseded_resolutions: 1"):
        assert needed in text
    assert "exactly_once: false" in text and "automatic_retry: false" in text
    assert "automatic_compensation: false" in text and "compensation_execution: operator-run" in text
    assert "verified_by_rewind: false" in text
    markdown = run_cli("report", "reconciliation", "--db", db, "--format", "markdown").stdout
    assert markdown.startswith("# REWIND reconciliation report")
    assert "| c-restart |" in markdown and FOOTER in markdown


def test_report_reconciliation_on_a_journal_without_calls(tmp_path: Path) -> None:
    empty = tmp_path / "empty.sqlite"
    assert run_cli("journal", "init", "--db", empty).returncode == 0
    report = _report(empty)
    assert (report["in_doubt_total"], report["unresolved"], report["resolved"]) == (0, 0, 0)
    assert report["history"] == [] and report["transactions"] == []


# --- P3-46: output safety ------------------------------------------------------------------------------

CORPUS = [
    "plain",
    "esc\x1b[31mred\x1b[0m",
    "line1\nline2\rline3",
    "pipe | and `tick` and ``double``",
    "nul\x00byte",
    "bell\x07 del\x7f c1\x9b",
    "sep" + chr(0x2028) + "para" + chr(0x2029),
    "x" * 500,
]


def _hostile(tmp_path: Path) -> Path:
    db = tmp_path / "hostile.sqlite"
    journal = Journal.open(db)
    journal.record_proxy_session(session_id="s", tx_id="t")
    for index, value in enumerate(CORPUS):
        call = f"h{index}"
        journal.record_tool_intent(
            call_id=call,
            tx_id="t",
            jsonrpc_id=value,
            tool_name=value,
            business_key=value,
            business_key_trust="CLIENT_SUPPLIED_KEY",
            arguments_sha256="b" * 64,
        )
        journal.mark_tool_state(
            call_id=call, tx_id="t", state="FORWARDED", event_type="FORWARDED", only_from="INTENT_RECORDED"
        )
        journal.mark_tool_state(
            call_id=call,
            tx_id="t",
            state="IN_DOUBT",
            event_type="TRANSPORT_LOST",
            evidence_kind="TRANSPORT_LOST",
            only_from="FORWARDED",
        )
    journal.close()
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        for index, value in enumerate(CORPUS):
            # Direct SQL: the write path refuses control characters in a note, a damaged or older journal may not.
            raw.execute(
                "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, "
                "created_at) VALUES (?, 't', NULL, 'ACCEPTED_UNKNOWN', NULL, ?, '2026-01-01T00:00:00Z')",
                (f"h{index}", value),
            )
            raw.execute(
                "INSERT INTO journal_events (call_id, tx_id, seq, event_type, created_at) "
                "VALUES (?, 't', 4, 'OPERATOR_RESOLVED', '2026-01-01T00:00:00Z')",
                (f"h{index}",),
            )
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.close()
    return db


def _unsafe(output: str) -> list[str]:
    bad = []
    for char in output:
        code = ord(char)
        if char != "\n" and (code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F or code in (0x2028, 0x2029)):
            bad.append(repr(char))
    return bad


@pytest.mark.parametrize("fmt", ["text", "markdown"])
@pytest.mark.parametrize("command", [["journal", "in-doubt", "--include-resolved"], ["report", "reconciliation"]])
def test_p3_46_text_and_markdown_never_carry_a_raw_control_character(
    fmt: str, command: list[str], tmp_path: Path
) -> None:
    db = _hostile(tmp_path)
    completed = run_cli(*command, "--db", db, "--format", fmt)
    assert completed.returncode == 0, completed.stderr
    assert _unsafe(completed.stdout) == []
    assert "\\x1b[31mred" in completed.stdout and "\\x00" in completed.stdout and "\\x9b" in completed.stdout
    if fmt == "markdown":
        for line in completed.stdout.splitlines():
            if line.startswith("| h"):
                cells = line.replace("\\|", "").split("|")
                assert all(cell.count("`") % 2 == 0 or "\\`" in cell for cell in cells)
        assert "pipe \\| and \\`tick\\`" in completed.stdout


def test_p3_46_json_round_trips_the_exact_strings(tmp_path: Path) -> None:
    db = _hostile(tmp_path)
    calls = _json(db, "--include-resolved")["calls"]
    assert [c["tool_name"] for c in calls] == CORPUS
    assert [c["business_key"] for c in calls] == CORPUS
    assert [c["jsonrpc_id"] for c in calls] == CORPUS
    assert [c["current_resolution"]["note"] for c in calls] == CORPUS
    history = _report(db)["history"]
    assert [h["note"] for h in history] == CORPUS


# --- P3-47: lease and epoch -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["in-doubt", "resolve", "report-reconciliation"])
def test_p3_47_each_command_raises_the_epoch_by_one_and_writes_nothing_else(name: str, db: Path) -> None:
    epoch = snapshots.lease_row(db)["epoch"]
    before = snapshots.preserved_digests(db)
    completed = run_cli(*_commands(db)[name])
    assert completed.returncode == 0, completed.stderr
    assert snapshots.lease_row(db)["epoch"] == epoch + 1
    after = snapshots.preserved_digests(db)
    changed = {table for table in before if before[table] != after[table]}
    assert changed == ({"operator_resolutions", "journal_events"} if name == "resolve" else set())
    assert_valid(db, previous_epoch=epoch, expect_epoch=epoch + 1)


@pytest.mark.parametrize("name", ["in-doubt", "resolve", "report-reconciliation"])
def test_p3_47_a_running_holder_makes_each_command_fail_at_once(name: str, db: Path) -> None:
    holder = Journal.open(db)
    try:
        before = snapshots.preserved_digests(db)
        line = assert_one_line_error(run_cli(*_commands(db)[name]))
    finally:
        holder.close()
    assert "lease" in line or "lock" in line or "busy" in line
    assert snapshots.preserved_digests(db) == before


# --- P3-48: report schema is unchanged -------------------------------------------------------------------


# Fields that differ because schema version 4 has four more objects (P5-R4). The guarantees block also changes
# (P5-R17); it is compared separately below. Nothing else in the report changes.
_V4_JSON_KEYS = {"schema_version", "counts", "total_explicit_objects", "tables", "triggers", "indexes"}
_GUARANTEE_TEXT = ("automatic_compensation:", "compensation_execution:")
_GUARANTEE_MARKDOWN = ("| Automatic compensation |", "| Compensation execution |")
_V4_TEXT_KEYS = ("schema_version:", "tables:", "triggers:", "indexes:", "explicit_objects:")
_V4_MARKDOWN_KEYS = ("| Schema version |", "| Tables |", "| Triggers |", "| Indexes |", "| Explicit objects |")


@pytest.mark.parametrize("fmt", ["text", "json", "markdown"])
def test_p3_48_report_schema_differs_from_phase_4_only_in_the_schema_fields(
    fmt: str, frozen_phase4_src: Path, tmp_path: Path
) -> None:
    from tests.support.v1_fixture import run_frozen

    old_db, new_db = tmp_path / "old" / "journal.sqlite", tmp_path / "new" / "journal.sqlite"
    old_db.parent.mkdir()
    new_db.parent.mkdir()
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); from rewind.cli import main; "
        "raise SystemExit(main(['journal', 'init', '--db', sys.argv[2]]))"
    )
    assert run_frozen(frozen_phase4_src, script, str(old_db)).returncode == 0
    assert run_cli("journal", "init", "--db", new_db).returncode == 0
    report = script.replace(
        "['journal', 'init', '--db', sys.argv[2]]", f"['report', 'schema', '--db', sys.argv[2], '--format', '{fmt}']"
    )
    old = run_frozen(frozen_phase4_src, report, str(old_db))
    new = run_cli("report", "schema", "--db", new_db, "--format", fmt)
    assert old.returncode == 0 and new.returncode == 0, (old.stderr, new.stderr)

    def normal(output: str, directory: Path) -> str:
        return output.replace(str(directory), "<dir>")

    if fmt == "json":
        left, right = json.loads(old.stdout), json.loads(new.stdout)
        assert left["schema_version"] == 3 and right["schema_version"] == 4
        assert left.pop("guarantees") == {
            "exactly_once": False,
            "automatic_retry": False,
            "compensation_execution": False,
        }
        assert right.pop("guarantees") == {
            "exactly_once": False,
            "automatic_retry": False,
            "automatic_compensation": False,
            "compensation_execution": "operator-run",
        }
        for key in _V4_JSON_KEYS:
            left.pop(key)
            right.pop(key)
        assert normal(json.dumps(left, sort_keys=True), old_db.parent) == normal(
            json.dumps(right, sort_keys=True), new_db.parent
        )
    else:
        keys = _V4_TEXT_KEYS if fmt == "text" else _V4_MARKDOWN_KEYS
        guarantees = _GUARANTEE_TEXT if fmt == "text" else _GUARANTEE_MARKDOWN
        old_guarantee = [x for x in old.stdout.splitlines() if x.startswith(guarantees)]
        new_guarantee = [x for x in new.stdout.splitlines() if x.startswith(guarantees)]
        assert len(old_guarantee) == 1 and len(new_guarantee) == 2  # Phase 5 adds automatic_compensation
        assert any("operator-run" in x for x in new_guarantee) and any("false" in x for x in old_guarantee)
        lines_old = [x for x in old.stdout.splitlines() if not x.startswith((*keys, *guarantees))]
        lines_new = [x for x in new.stdout.splitlines() if not x.startswith((*keys, *guarantees))]
        assert len(lines_old) == len(old.stdout.splitlines()) - len(keys) - 1
        assert len(lines_new) == len(new.stdout.splitlines()) - len(keys) - 2
        assert [normal(x, old_db.parent) for x in lines_old] == [normal(x, new_db.parent) for x in lines_new]


# --- P3-49: the guarantees are denied everywhere ----------------------------------------------------------


@pytest.mark.parametrize("fmt", ["text", "json", "markdown"])
def test_p3_49_reports_deny_exactly_once_retry_and_compensation(fmt: str, db: Path) -> None:
    for command in (["report", "reconciliation"], ["report", "schema"], ["journal", "in-doubt"]):
        completed = run_cli(*command, "--db", db, "--format", fmt)
        assert completed.returncode == 0, completed.stderr
        out = completed.stdout
        if fmt == "json":
            parsed = json.loads(out)
            if "guarantees" in parsed:
                assert parsed["guarantees"] == {
                    "exactly_once": False,
                    "automatic_retry": False,
                    "automatic_compensation": False,
                    "compensation_execution": "operator-run",
                }
            assert parsed.get("verified_by_rewind", False) is False
        elif command != ["journal", "in-doubt"]:
            lowered = out.lower().replace("-", "_").replace(" ", "_")
            assert "exactly_once:_false" in lowered or "exactly_once_|_false" in lowered
