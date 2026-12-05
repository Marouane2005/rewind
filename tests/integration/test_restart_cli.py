"""Restart classification through the real CLI (P2-04, P2-20 order, P2-46, P2-81 Case C, UD-3 a).

Classification runs only in ``rewind proxy``, after adoption and before any upstream is started.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest
from tests.integration.test_restart_classification import history, make_orphans, states
from tests.support import snapshots
from tests.support.cli import assert_one_line_error, run_cli
from tests.support.invariants import assert_valid
from tests.support.launcher import Fault, run_launched

CONTRACT = Path(__file__).resolve().parents[2] / "examples" / "contracts" / "echo.yaml"
CLASSIFY = "rewind.journal.store:Journal.classify_orphans"
APPEND = "rewind.journal.store:_append_event"
SPAWN = "asyncio:create_subprocess_exec"
LINE = re.compile(r"^rewind: restart classification: (\d+) row\(s\) set to IN_DOUBT$", re.MULTILINE)


@pytest.fixture
def orphaned(tmp_path: Path) -> Path:
    db = tmp_path / "journal.sqlite"
    make_orphans(db)
    return db


def _proxy(db: Path) -> list[str | Path]:
    # Reads EOF immediately: the session starts and ends without any tool call.
    return [
        "proxy",
        "--db",
        db,
        "--contract",
        CONTRACT,
        "--upstream",
        sys.executable,
        "-c",
        "import sys; sys.stdin.read()",
    ]


def _spawn_fault(path: Path) -> Fault:
    return Fault(SPAWN, "spawn_log", params={"path": str(path)})


def test_p2_04_logs_the_count_once_and_second_start_logs_zero(orphaned: Path, tmp_path: Path) -> None:
    first = run_launched(_proxy(orphaned), [_spawn_fault(tmp_path / "spawn1")])
    assert first.returncode == 0, first.stderr
    assert LINE.findall(first.stderr) == ["3"]
    assert len([x for x in first.stderr.splitlines() if "classification" in x]) == 1
    before = snapshots.events(orphaned)
    second = run_launched(_proxy(orphaned), [_spawn_fault(tmp_path / "spawn2")])
    assert second.returncode == 0, second.stderr
    assert LINE.findall(second.stderr) == ["0"]
    assert snapshots.events(orphaned) == before
    assert_valid(orphaned)


def test_p2_21_rows_are_only_relabelled_and_log_has_no_payload(orphaned: Path) -> None:
    done = run_launched(_proxy(orphaned))
    assert done.returncode == 0, done.stderr
    assert set(states(orphaned).values()) == {"IN_DOUBT", "RESPONSE_OBSERVED"}
    assert "o-fwd" not in done.stderr and "echo" not in done.stderr


@pytest.mark.parametrize("command", [["journal", "verify"], ["report", "schema"], ["journal", "init"]])
def test_ud3_other_commands_never_classify(command: list[str], orphaned: Path) -> None:
    before_states, before_events = states(orphaned), snapshots.events(orphaned)
    completed = run_cli(*command, "--db", orphaned)
    assert completed.returncode == 0, completed.stderr
    assert "classification" not in completed.stderr
    assert states(orphaned) == before_states
    assert snapshots.events(orphaned) == before_events


def test_p2_46_fencing_failure_between_adoption_and_classification(orphaned: Path, tmp_path: Path) -> None:
    spawn = tmp_path / "spawn"
    token = "f" * 64
    tamper = Fault(
        CLASSIFY,
        "tamper",
        params={"db": str(orphaned), "sql": f"UPDATE proxy_leases SET fence_token = '{token}' WHERE id = 1"},
    )
    before_states, before_events = states(orphaned), snapshots.events(orphaned)
    completed = run_launched(_proxy(orphaned), [_spawn_fault(spawn), tamper])
    line = assert_one_line_error(completed)
    assert "fencing" in line
    assert spawn.read_text() == ""  # the upstream was never started
    assert states(orphaned) == before_states
    assert snapshots.events(orphaned) == before_events
    assert snapshots.lease_row(orphaned)["fence_token"] == token


def test_p2_81_case_c_operational_failure_inside_classification(orphaned: Path, tmp_path: Path) -> None:
    spawn = tmp_path / "spawn"
    epoch = snapshots.lease_row(orphaned)["epoch"]
    fault = Fault(
        APPEND,
        "raise",
        arg_index=3,
        arg_equals="RESTART_IN_DOUBT",
        params={
            "class": "sqlite3.OperationalError",
            "message": "disk I/O error",
            "sqlite_errorcode": 778,
            "sqlite_errorname": "SQLITE_IOERR_WRITE",
        },
    )
    before_states, before_events = states(orphaned), snapshots.events(orphaned)
    line = assert_one_line_error(run_launched(_proxy(orphaned), [_spawn_fault(spawn), fault]))
    assert "operational failure" in line and "SQLITE_IOERR_WRITE" in line and "corruption" not in line
    assert spawn.read_text() == ""
    assert states(orphaned) == before_states
    assert snapshots.events(orphaned) == before_events
    assert snapshots.lease_row(orphaned)["epoch"] == epoch + 1  # adoption committed, classification rolled back
    assert_valid(orphaned, expect_epoch=epoch + 1)
    assert history(orphaned)["o-fwd"] == ["INTENT_RECORDED", "FORWARDED"]
