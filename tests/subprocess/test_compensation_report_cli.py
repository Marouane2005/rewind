"""``compensation list`` and ``report compensation`` as real subprocesses (P5-44 to P5-49, P5-47)."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from tests.support import comp_cli as cc
from tests.support import comp_contracts as h13
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid

from rewind.journal.store import Journal

STATUSES = {
    "planned": "PLANNED",
    "unobserved": "DISPATCHED_UNOBSERVED",
    "in_doubt": "IN_DOUBT",
    "complete": "COMPLETE",
    "partial": "PARTIAL",
    "effective": "EFFECTIVELY_COMPLETE",
    "failed": "FAILED",
    "usd": "COMPLETE",
    "non_monetary": "PARTIAL_NON_MONETARY",
}


@pytest.fixture(scope="module")
def every_status(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    return cc.build_every_status(tmp_path_factory.mktemp("every-status"))


def _json(db: Path, *extra: str, command: str = "list") -> dict[str, Any]:
    args = ["compensation", "list"] if command == "list" else ["report", "compensation"]
    completed = run_cli(*args, "--db", db, "--format", "json", *extra)
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_p5_44_every_status_and_the_totals(every_status: tuple[Path, dict[str, str]], tmp_path: Path) -> None:
    db, ids = every_status
    report = _json(db)
    status = {c["compensation_id"]: c["effective_status"] for c in report["compensations"]}
    assert status == {ids[name]: expected for name, expected in STATUSES.items()}
    assert report["total"] == len(STATUSES) and sum(report["by_status"].values()) == len(STATUSES)
    assert report["by_status"]["COMPLETE"] == 2 and report["by_status"]["PLANNED"] == 1
    # PLANNED, DISPATCHED_UNOBSERVED and in-doubt come first.
    assert [c["effective_status"] for c in report["compensations"][:3]] == [
        "PLANNED",
        "DISPATCHED_UNOBSERVED",
        "IN_DOUBT",
    ]
    # Money per currency in minor units, never mixed: EUR rows with an amount are complete, partial, effective, failed.
    # In this fixture the planned, dispatched and in-doubt rows are non-monetary: nothing is unresolved.
    assert report["monetary_totals"] == {
        "EUR": {
            "compensations": 4, "remaining_minor": 1600, "reversed_minor": 2400, "target_minor": 4000,
            "unresolved_compensations": 0, "unresolved_target_minor": 0,
        },
        "USD": {
            "compensations": 1, "remaining_minor": 0, "reversed_minor": 500, "target_minor": 500,
            "unresolved_compensations": 0, "unresolved_target_minor": 0,
        },
    }  # fmt: skip
    by_id = {c["compensation_id"]: c for c in report["compensations"]}
    effective = by_id[ids["effective"]]
    assert (effective["stored_state"], effective["reversed_minor"], effective["remaining_minor"]) == (
        "COMPENSATION_PARTIAL", 1000, 0,
    )  # fmt: skip
    seqs = [e["seq"] for e in effective["events"]]
    assert seqs == list(range(1, len(seqs) + 1))
    assert [e["event_type"] for e in effective["events"]][-1] == "COMPENSATION_ADJUSTED"
    resolved = by_id[ids["non_monetary"]]
    assert [r["decision"] for r in resolved["resolutions"]] == ["COMP_CONFIRMED_PARTIAL"]
    assert report["verified_by_rewind"] is False


def test_p5_44_the_three_forms_and_both_commands_carry_the_same_data(
    every_status: tuple[Path, dict[str, str]],
) -> None:
    db, ids = every_status
    from_list = _json(db)["compensations"]
    from_report = _json(db, command="report")["compensations"]
    assert from_list == from_report
    for command in (["compensation", "list"], ["report", "compensation"]):
        for fmt in ("text", "markdown"):
            out = run_cli(*command, "--db", db, "--format", fmt).stdout
            for name, expected in STATUSES.items():
                assert ids[name] in out
                assert expected in out
            assert "4500" not in out  # EUR 4000 + USD 500: currencies are never summed together
    text = run_cli("compensation", "list", "--db", db).stdout
    assert "total.EUR: target_minor=4000 reversed_minor=2400 remaining_minor=1600" in text
    assert "total.USD: target_minor=500 reversed_minor=500 remaining_minor=0" in text
    assert (
        text.index(ids["planned"])
        < text.index(ids["unobserved"])
        < text.index(ids["in_doubt"])
        < text.index(ids["complete"])
    )


def test_p5_44_call_and_tx_filters(every_status: tuple[Path, dict[str, str]]) -> None:
    db, ids = every_status
    one = _json(db, "--call", "c-partial", "--tx", "t-comp")
    assert [c["compensation_id"] for c in one["compensations"]] == [ids["partial"]]
    assert _json(db, "--call", "c-none", "--tx", "t-comp")["compensations"] == []
    assert_one_line_error(run_cli("compensation", "list", "--db", db, "--call", "c-partial"))
    assert_one_line_error(run_cli("report", "compensation", "--db", db, "--tx", "t-comp"))


def test_p5_45_a_dead_runs_leftover_is_shown_unclassified_until_the_next_command(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    comp_id = cc.plan_id(env)
    with Journal.open(env.db) as journal:
        request = cc.rows(env.db, "SELECT payload_sha256 FROM compensation_events WHERE compensation_id = ?", comp_id)[
            0
        ][0]
        journal.record_compensation_intent(comp_id, request)  # a dead run: dispatched, no outcome
    before = snapshots.preserved_digests(env.db)
    shown = _json(env.db)["compensations"][0]
    assert (shown["effective_status"], shown["stored_state"]) == ("DISPATCHED_UNOBSERVED", "COMPENSATION_PLANNED")
    assert snapshots.preserved_digests(env.db) == before  # a report writes nothing but the epoch
    assert cc.event_types(env.db, comp_id) == ["COMPENSATION_PLANNED", "COMPENSATION_INTENT_RECORDED"]
    completed = run_cli(
        "compensation", "resolve", comp_id, "--db", env.db, "--decision", "COMP_ACCEPTED_UNKNOWN", "--note", "n"
    )
    assert completed.returncode == 0, completed.stderr
    assert "restart classification: 1 compensation(s)" in completed.stderr
    after = _json(env.db)["compensations"][0]
    assert after["effective_status"] == "IN_DOUBT"
    assert "COMPENSATION_RESTART_IN_DOUBT" in [e["event_type"] for e in after["events"]]
    assert_valid(env.db)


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


def _unsafe(output: str) -> list[str]:
    return [
        repr(c)
        for c in output
        if c != "\n" and (ord(c) < 0x20 or ord(c) == 0x7F or 0x80 <= ord(c) <= 0x9F or ord(c) in (0x2028, 0x2029))
    ]


def _hostile(tmp_path: Path) -> Path:
    """Hostile call ids, tx ids and notes (the notes by direct SQL: the write path refuses control characters)."""

    db = tmp_path / "hostile.sqlite"
    contract = h13.load(h13.NON_MONETARY_BLOCK)
    with Journal.open(db) as journal:
        journal.record_proxy_session(session_id="s", tx_id="t-comp")
        from tests.support import comp_calls as h12

        for value in CORPUS:
            call = h12.make_call(journal, value, "observed")
            planned = journal.plan_compensation(contract, call_id=call.call_id, tx_id=call.tx_id, source=call.source)
            journal.record_compensation_intent(planned.compensation_id, planned.request_sha256)
            journal.record_compensation_forwarded(planned.compensation_id)
            journal.record_compensation_transport_lost(planned.compensation_id)
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        for index, value in enumerate(CORPUS):
            comp = raw.execute(
                "SELECT compensation_id FROM compensation_calls ORDER BY rowid LIMIT 1 OFFSET ?", (index,)
            ).fetchone()[0]
            raw.execute(
                "INSERT INTO operator_resolutions "
                "(call_id, tx_id, compensation_id, decision, evidence, note, created_at) "
                "SELECT call_id, tx_id, compensation_id, 'COMP_ACCEPTED_UNKNOWN', NULL, ?, '2026-01-01T00:00:00Z' "
                "FROM compensation_calls WHERE compensation_id = ?",
                (value, comp),
            )
        raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        raw.close()
    return db


@pytest.mark.parametrize("fmt", ["text", "markdown"])
@pytest.mark.parametrize("command", [["compensation", "list"], ["report", "compensation"]])
def test_p5_46_text_and_markdown_never_carry_a_raw_control_character(
    fmt: str, command: list[str], tmp_path: Path
) -> None:
    db = _hostile(tmp_path)
    completed = run_cli(*command, "--db", db, "--format", fmt)
    assert completed.returncode == 0, completed.stderr
    assert _unsafe(completed.stdout) == []
    assert "\\x1b[31mred" in completed.stdout and "\\x00" in completed.stdout and "\\x9b" in completed.stdout
    if fmt == "markdown":
        assert "pipe \\| and \\`tick\\`" in completed.stdout


def test_p5_46_json_round_trips_the_exact_strings_and_prints_no_payload(tmp_path: Path) -> None:
    db = _hostile(tmp_path)
    report = _json(db)
    assert [c["call_id"] for c in report["compensations"]] == CORPUS
    notes = [r["note"] for c in report["compensations"] for r in c["resolutions"]]
    assert notes == CORPUS
    everything = json.dumps(report)
    for secret in ("widget", "o-1", "operator compensation"):  # input, result and a const argument of the request
        assert secret not in everything
    token = snapshots.lease_row(db).get("fence_token") or snapshots.lease_row(db).get("token")
    if token:
        assert str(token) not in everything and str(token) not in run_cli("compensation", "list", "--db", db).stdout


def test_p5_47_a_running_holder_makes_each_command_fail_at_once(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    in_doubt = cc.make_in_doubt(env)
    commands = {
        "plan": cc.plan_args(env),
        "run": cc.run_command(env, in_doubt),
        "resolve": ["compensation", "resolve", in_doubt, "--db", env.db, "--decision", "COMP_ACCEPTED_UNKNOWN",
                    "--note", "n"],
        "supplement": ["compensation", "supplement", in_doubt, "--db", env.db, "--amount-minor", "1", "--evidence",
                       "EXTERNALLY_RECONCILED", "--note", "n"],
        "list": ["compensation", "list", "--db", env.db],
        "report": ["report", "compensation", "--db", env.db],
    }  # fmt: skip
    holder = Journal.open(env.db)
    try:
        before = snapshots.preserved_digests(env.db)
        for name, args in commands.items():
            line = assert_one_line_error(run_cli(*args))
            assert "lease" in line or "lock" in line or "busy" in line, name
    finally:
        holder.close()
    assert snapshots.preserved_digests(env.db) == before
    epoch = snapshots.lease_row(env.db)["epoch"]
    for name in ("list", "report", "resolve"):  # each success raises the epoch by exactly one
        assert run_cli(*commands[name]).returncode == 0, name
        epoch += 1
        assert snapshots.lease_row(env.db)["epoch"] == epoch, name
    assert cc.run(env, in_doubt, "reply").returncode == 2  # in doubt now: refused, but it did open the journal once
    assert_valid(env.db)


def test_p5_48_phase_3_views_leave_compensation_resolutions_out(every_status: tuple[Path, dict[str, str]]) -> None:
    db, _ids = every_status
    reconciliation = json.loads(run_cli("report", "reconciliation", "--db", db, "--format", "json").stdout)
    assert reconciliation["history"] == [] and reconciliation["superseded_resolutions"] == 0
    in_doubt = json.loads(run_cli("journal", "in-doubt", "--db", db, "--include-resolved", "--format", "json").stdout)
    assert in_doubt["calls"] == []  # no call is IN_DOUBT; the compensation resolution row is not a call resolution


def test_p5_48_help_no_longer_says_compensation_is_never_executed() -> None:
    text = run_cli("--help").stdout
    assert "does not execute compensation" not in text
    assert "explicit 'rewind compensation run'" in text and "exactly one compensating call" in text
    assert "rewind compensation plan" in text and "rewind report schema|reconciliation|compensation" in text


_DENIAL = re.compile(r"(?i)verified")
_ALLOWED = re.compile(
    r"(?i)(not verified|has not verified|verified_by_rewind\"?: false|verified by rewind \| false|unverified)"
)


def _assert_no_verified_claim(output: str) -> None:
    for line in output.splitlines():
        if _DENIAL.search(line):
            assert _ALLOWED.search(line), f"line claims verification: {line!r}"


@pytest.mark.parametrize("fmt", ["text", "json", "markdown"])
def test_p5_49_every_output_denies_the_guarantees(fmt: str, every_status: tuple[Path, dict[str, str]]) -> None:
    db, _ids = every_status
    for command in (["compensation", "list"], ["report", "compensation"], ["report", "reconciliation"]):
        out = run_cli(*command, "--db", db, "--format", fmt).stdout
        if fmt == "json":
            parsed = json.loads(out)
            assert parsed["guarantees"] == {
                "exactly_once": False,
                "automatic_retry": False,
                "automatic_compensation": False,
                "compensation_execution": "operator-run",
            }
            assert parsed["verified_by_rewind"] is False
        else:
            lowered = out.lower()
            assert re.search(r"exactly.once[:| ]+false", lowered) and re.search(r"automatic.retry[:| ]+false", lowered)
            assert re.search(r"automatic.compensation[:| ]+false", lowered)
            assert "operator-run" in lowered
            assert re.search(r"verified.by.rewind[:| ]+false", lowered)
        _assert_no_verified_claim(out)


def test_p5_49_the_run_output_reports_what_the_upstream_said_and_verifies_nothing(tmp_path: Path) -> None:
    env = cc.make_env(tmp_path)
    completed = cc.run(env, cc.plan_id(env), "reply")
    assert completed.returncode == 0
    assert "reported by the upstream" in completed.stdout
    _assert_no_verified_claim(completed.stdout)
    report = run_cli("compensation", "list", "--db", env.db).stdout
    assert "(reported by the upstream)" in report


def test_p5_44_an_in_doubt_monetary_target_is_shown_apart_in_the_totals(tmp_path: Path) -> None:
    """Review fix: money at stake in an unresolved compensation is never hidden by the per-currency totals."""

    env = cc.make_env(tmp_path, h13.MONETARY_BLOCK)
    cc.make_in_doubt(env)
    report = json.loads(run_cli("report", "compensation", "--db", env.db, "--format", "json").stdout)
    assert report["monetary_totals"] == {
        "EUR": {
            "compensations": 0, "remaining_minor": 0, "reversed_minor": 0, "target_minor": 0,
            "unresolved_compensations": 1, "unresolved_target_minor": 1000,
        }
    }  # fmt: skip
    text = run_cli("compensation", "list", "--db", env.db).stdout
    assert "total.EUR: target_minor=0 reversed_minor=0 remaining_minor=0 compensations=0 " in text
    assert "unresolved_compensations=1 unresolved_target_minor=1000" in text
    markdown = run_cli("report", "compensation", "--db", env.db, "--format", "markdown").stdout
    assert "| EUR | 0 | 0 | 0 | 0 | 1 | 1000 |" in markdown
