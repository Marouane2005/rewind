"""The proxy accepts regular files on stdin and stdout, and the example runs."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.support.proc import ECHO_CONTRACT

ROOT = Path(__file__).resolve().parents[2]
ECHO_SERVER = ROOT / "examples" / "echo_server.py"
PING = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"


def _command(db: Path, *upstream: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "rewind",
        "proxy",
        "--db",
        str(db),
        "--contract",
        str(ECHO_CONTRACT),
        "--shutdown-grace-ms",
        "5000",
        "--upstream",
        *(upstream or (sys.executable, str(ECHO_SERVER))),
    ]


def test_stdin_and_stdout_can_be_regular_files(tmp_path: Path) -> None:
    requests = tmp_path / "requests.jsonl"
    replies = tmp_path / "replies.jsonl"
    requests.write_text(PING, encoding="utf-8")
    with requests.open("rb") as stdin, replies.open("wb") as stdout:
        result = subprocess.run(
            _command(tmp_path / "journal.sqlite"),
            stdin=stdin,
            stdout=stdout,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
    assert result.returncode == 0, result.stderr.decode()
    assert [json.loads(line) for line in replies.read_text(encoding="utf-8").splitlines()] == [
        {"jsonrpc": "2.0", "id": 1, "result": {}}
    ]


def test_stdout_regular_file_with_piped_stdin(tmp_path: Path) -> None:
    replies = tmp_path / "replies.jsonl"
    with replies.open("wb") as stdout:
        result = subprocess.run(
            _command(tmp_path / "journal.sqlite"),
            input=PING.encode(),
            stdout=stdout,
            stderr=subprocess.PIPE,
            timeout=20,
            check=False,
        )
    assert result.returncode == 0, result.stderr.decode()
    assert json.loads(replies.read_text(encoding="utf-8")) == {"jsonrpc": "2.0", "id": 1, "result": {}}


def test_missing_upstream_binary_exits_1_without_frames(tmp_path: Path) -> None:
    result = subprocess.run(
        _command(tmp_path / "journal.sqlite", str(tmp_path / "no-such-server")),
        input=b"",
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == b""
    assert b"rewind: failed to start upstream" in result.stderr
    assert b"Traceback" not in result.stderr
