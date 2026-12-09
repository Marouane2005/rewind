"""In-process tests for the ``rewind`` command line."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rewind import MCP_PROTOCOL_VERSION, __version__
from rewind.cli import main

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "contracts"


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _err = _run(capsys, "--version")
    assert code == 0
    assert out.strip() == f"rewind {__version__} mcp/{MCP_PROTOCOL_VERSION}"


@pytest.mark.parametrize("argv", [[], ["-h"], ["--help"]])
def test_top_level_help(capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    code, out, _err = _run(capsys, *argv)
    assert code == 0
    assert "rewind proxy --db PATH --contract PATH" in out


@pytest.mark.parametrize("command", ["proxy", "journal", "report", "contract", "fs"])
def test_subcommand_help_exits_zero(capsys: pytest.CaptureFixture[str], command: str) -> None:
    code, out, _err = _run(capsys, command, "--help")
    assert code == 0
    assert out.startswith(f"usage: rewind {command}")


def test_unknown_command(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _run(capsys, "bogus")
    assert code == 2
    assert out == ""
    assert "unknown command bogus" in err


def test_usage_error_exits_two(capsys: pytest.CaptureFixture[str]) -> None:
    code, _out, err = _run(capsys, "journal", "init")
    assert code == 2
    assert "--db" in err


def test_journal_init_verify_and_reports(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    db = tmp_path / "rewind.sqlite"
    code, out, _err = _run(capsys, "journal", "init", "--db", str(db))
    assert code == 0
    assert "lease_epoch: 1" in out
    assert "explicit_objects: 25" in out

    code, out, _err = _run(capsys, "journal", "verify", "--db", str(db))
    assert code == 0
    assert "lease_epoch: 2" in out

    code, out, _err = _run(capsys, "report", "schema", "--db", str(db), "--format", "json")
    assert code == 0
    report = json.loads(out)
    assert report["lease_epoch"] == 3
    assert report["counts"] == {"tables": 10, "triggers": 10, "indexes": 5}
    assert report["guarantees"]["exactly_once"] is False

    code, out, _err = _run(capsys, "report", "schema", "--db", str(db), "--format", "markdown")
    assert code == 0
    assert out.startswith("# REWIND schema report")
    assert "| Lease epoch | 4 |" in out


def test_verify_and_report_do_not_create(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    db = tmp_path / "absent.sqlite"
    for argv in (["journal", "verify", "--db", str(db)], ["report", "schema", "--db", str(db)]):
        code, out, err = _run(capsys, *argv)
        assert code == 2
        assert out == ""
        assert "database does not exist" in err
    assert not db.exists()


def test_contract_validate(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, out, _err = _run(capsys, "contract", "validate", str(EXAMPLES / "create_order.yaml"))
    assert code == 0
    assert out.strip() == "contract ok server=example-orders tools=1 version=1"

    broken = tmp_path / "broken.yaml"
    broken.write_text("contract_version: 2\nserver_name: x\ntools: []\n", encoding="utf-8")
    code, out, err = _run(capsys, "contract", "validate", str(broken))
    assert code == 2
    assert out == ""
    assert err.startswith("rewind: contract shape is invalid")

    code, _out, err = _run(capsys, "contract", "validate", str(tmp_path / "missing.yaml"))
    assert code == 2
    assert "cannot read contract" in err


def test_fs_check(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    code, out, _err = _run(capsys, "fs", "check", str(tmp_path / "not-yet" / "rewind.sqlite"))
    assert code == 0
    assert out.startswith("filesystem ok type=")


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--env", "A=1"], "--env requires --replace-env"),
        (["--replace-env", "--env", "NOEQUALS"], "KEY=VALUE"),
        (["--replace-env", "--env", "=1"], "key is empty"),
        (["--max-frame-bytes", "0"], "invalid frame or grace limit"),
        (["--shutdown-grace-ms", "-1"], "invalid frame or grace limit"),
        (["--discovery-timeout-ms", "0"], "invalid discovery limit"),
        (["--max-discovery-pages", "0"], "invalid discovery limit"),
    ],
)
def test_proxy_rejects_bad_options_before_opening_anything(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, extra: list[str], message: str
) -> None:
    db = tmp_path / "rewind.sqlite"
    argv = ["proxy", "--db", str(db), "--contract", str(EXAMPLES / "echo.yaml"), *extra, "--upstream", "true"]
    code, out, err = _run(capsys, *argv)
    assert code == 2
    assert out == ""
    assert message in err
    assert not db.exists()


def test_proxy_requires_an_upstream_command(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    base = ["proxy", "--db", str(tmp_path / "x.sqlite"), "--contract", str(EXAMPLES / "echo.yaml")]
    code, _out, err = _run(capsys, *base)
    assert code == 2
    assert "requires --upstream" in err
    code, _out, err = _run(capsys, *base, "--upstream")
    assert code == 2
    assert "--upstream requires a command" in err


def test_proxy_help_after_upstream_belongs_to_the_server(capsys: pytest.CaptureFixture[str]) -> None:
    # "--help" after --upstream is an argument for the server, not for rewind.
    code, _out, err = _run(capsys, "proxy", "--upstream", "server", "--help")
    assert code == 2
    assert "--db" in err


def test_proxy_bad_contract_exits_two(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    contract = tmp_path / "c.yaml"
    contract.write_text("a: &x 1\nb: *x\n", encoding="utf-8")
    db = tmp_path / "rewind.sqlite"
    code, out, err = _run(capsys, "proxy", "--db", str(db), "--contract", str(contract), "--upstream", "true")
    assert code == 2
    assert out == ""
    assert "rewind: YAML" in err
    assert not db.exists()
