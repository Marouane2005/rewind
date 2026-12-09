"""P5-06 for the Phase 5 commands: they refuse schema versions 1 to 3 with one line and write nothing (P5-R5)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from tests.support import comp_contracts as h13
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.v1_fixture import V1Fixture


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("fixture", ["v1_journal", "v2_journal", "v3_journal"])
@pytest.mark.parametrize("command", ["plan", "run", "resolve", "supplement", "list", "report"])
def test_p5_06_phase_5_commands_refuse_an_older_journal(
    command: str, fixture: str, request: pytest.FixtureRequest, tmp_path: Path
) -> None:
    journal: V1Fixture = request.getfixturevalue(fixture)
    db = journal.path
    contract = tmp_path / "contract.yaml"
    contract.write_text(h13.contract_text(h13.NON_MONETARY_BLOCK))
    source = tmp_path / "source.json"
    source.write_text('{"input": {}, "result": {}}')
    commands = {
        "plan": ["compensation", "plan", "c-1", "--db", db, "--tx", "t", "--contract", contract, "--source", source],
        "run": ["compensation", "run", "x", "--db", db, "--contract", contract, "--source", source,
                "--upstream", "python", "-c", "raise SystemExit(7)"],
        "resolve": ["compensation", "resolve", "x", "--db", db, "--decision", "COMP_ACCEPTED_UNKNOWN", "--note", "n"],
        "supplement": ["compensation", "supplement", "x", "--db", db, "--amount-minor", "1",
                       "--evidence", "EXTERNALLY_RECONCILED", "--note", "n"],
        "list": ["compensation", "list", "--db", db],
        "report": ["report", "compensation", "--db", db],
    }  # fmt: skip
    before = _digest(db)
    line = assert_one_line_error(run_cli(*commands[command]))
    assert "rewind journal migrate" in line
    assert _digest(db) == before, "a refused open writes nothing"
