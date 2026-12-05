"""The shipped examples run against the installed package."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from rewind.contracts.loader import load_contract

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"


def test_example_contracts_validate_from_the_cli() -> None:
    for path in sorted((EXAMPLES / "contracts").glob("*.yaml")):
        result = subprocess.run(
            [sys.executable, "-m", "rewind", "contract", "validate", str(path)],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith("contract ok ")


def test_echo_server_matches_the_echo_contract() -> None:
    sys.path.insert(0, str(EXAMPLES))
    try:
        import echo_server
    finally:
        sys.path.remove(str(EXAMPLES))
    contract = load_contract(EXAMPLES / "contracts" / "echo.yaml")
    assert [tool.name for tool in contract.tools] == [echo_server.ECHO_TOOL["name"]]
    assert contract.tools[0].input_schema == echo_server.ECHO_TOOL["inputSchema"]


def test_demo_client_example_runs(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(EXAMPLES / "demo_client.py"), "--db", str(tmp_path / "demo.sqlite")],
        capture_output=True,
        timeout=30,
        check=False,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "state=RESPONSE_OBSERVED" in result.stdout
    assert "evidence=RESPONSE_CONFIRMED" in result.stdout
    assert '"rewind_code": "CONTRACT_FAILED"' in result.stdout
