"""Run ``python -m rewind`` as a real subprocess."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def run_cli(
    *args: str | Path, timeout: float = 60, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "rewind", *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env=None if env is None else {**os.environ, **env},
    )


def assert_one_line_error(completed: subprocess.CompletedProcess[str]) -> str:
    """Exit 2, one ``rewind:`` line on stderr, no traceback."""

    assert completed.returncode == 2, (completed.returncode, completed.stderr)
    lines = [line for line in completed.stderr.splitlines() if line.strip()]
    assert len(lines) == 1, completed.stderr
    assert lines[0].startswith("rewind: "), completed.stderr
    assert "Traceback" not in completed.stderr
    return lines[0]
