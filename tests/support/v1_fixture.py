"""H5: version 1 fixture builder.

Version 1 journals are written by the frozen Phase 1 build, extracted from git
history into a temporary directory and imported by a separate interpreter. The
fixture holds a row in every Phase 1 state, every Phase 1 event type, and rows
in the three compensation tables. It is closed cleanly (no ``-wal`` remains).

Deviation from the test plan text: rows are written through the frozen
``Journal`` API in one subprocess instead of driving proxy sessions, which
keeps the suite fast. The schema, triggers and write paths are still the
frozen Phase 1 ones.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
# The Phase 1 merge on origin/main. Pinned by commit because origin/main moves
# once Phase 2 lands; its journal code and schema.sql are the frozen Phase 1.
FROZEN_REF = "4421946"
REQUIRE_ENV = "REWIND_REQUIRE_FROZEN_PHASE1"


def _unavailable(reason: str) -> None:
    if os.environ.get(REQUIRE_ENV) == "1":
        pytest.fail(f"{REQUIRE_ENV}=1 but the frozen Phase 1 sources are unavailable: {reason}")
    pytest.skip(f"frozen Phase 1 sources unavailable: {reason}")


def extract_frozen_sources(dest: Path, ref: str = FROZEN_REF) -> Path:
    """Extract ``src/`` of a frozen commit (Phase 1 by default) into ``dest``; return the import root."""

    try:
        completed = subprocess.run(
            ["git", "-C", str(REPO), "archive", "--format=tar", ref, "src"],
            capture_output=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        _unavailable(f"git is not usable ({exc})")
    if completed.returncode != 0:
        _unavailable(f"git archive {ref} failed: {completed.stderr.decode(errors='replace').strip()}")
    with tarfile.open(fileobj=io.BytesIO(completed.stdout)) as archive:
        for member in archive.getmembers():
            target = (dest / member.name).resolve()
            if not target.is_relative_to(dest.resolve()) or not (member.isfile() or member.isdir()):
                raise AssertionError(f"unexpected archive member {member.name}")
            if hasattr(tarfile, "data_filter"):
                archive.extract(member, dest, filter="data")
            else:
                archive.extract(member, dest)
    root = dest / "src"
    assert (root / "rewind" / "journal" / "schema.sql").is_file()
    return root


_BUILD = r"""
import json, sys
src, db = sys.argv[1], sys.argv[2]
sys.path.insert(0, src)
import rewind
assert rewind.__file__.startswith(src), rewind.__file__
from rewind.journal.store import Journal

SHA = "a" * 64
journal = Journal.open(db)
journal.record_proxy_session(session_id="s1", tx_id="t1")
def intent(call):
    journal.record_tool_intent(call_id=call, tx_id="t1", jsonrpc_id=call, tool_name="echo",
        business_key="k-" + call, business_key_trust="CALL_ID_FALLBACK", arguments_sha256=SHA)
def mark(call, state, event, evidence=None, sha=None, only_from=None):
    journal.mark_tool_state(call_id=call, tx_id="t1", state=state, event_type=event,
        evidence_kind=evidence, payload_sha256=sha, only_from=only_from)
intent("c-intent")
intent("c-forwarded"); mark("c-forwarded", "FORWARDED", "FORWARDED", only_from="INTENT_RECORDED")
intent("c-response"); mark("c-response", "FORWARDED", "FORWARDED", only_from="INTENT_RECORDED")
mark("c-response", "RESPONSE_OBSERVED", "RESPONSE_OBSERVED", "RESPONSE_CONFIRMED", SHA, only_from="FORWARDED")
intent("c-doubt"); mark("c-doubt", "FORWARDED", "FORWARDED", only_from="INTENT_RECORDED")
mark("c-doubt", "IN_DOUBT", "TRANSPORT_LOST", "TRANSPORT_LOST", None, only_from=("FORWARDED",))
intent("c-cancel"); mark("c-cancel", "CANCEL_REQUESTED", "CANCEL_REQUESTED", only_from="INTENT_RECORDED")
with journal.write() as conn:
    conn.execute(
        "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, target_amount_minor, "
        "reversed_amount_minor, remaining_amount_minor, currency_code, minor_unit_exponent, created_at) "
        "VALUES ('comp-money', 'c-response', 't1', 'COMPENSATION_PARTIAL', 1000, 400, 600, 'USD', 2, "
        "'2026-01-01T00:00:00Z')")
    conn.execute(
        "INSERT INTO compensation_calls (compensation_id, call_id, tx_id, state, created_at) "
        "VALUES ('comp-doubt', 'c-doubt', 't1', 'COMPENSATION_IN_DOUBT', '2026-01-01T00:00:01Z')")
    conn.execute(
        "INSERT INTO compensation_adjustments (compensation_id, currency_code, adjustment_amount_minor, "
        "cumulative_reversed_minor, remaining_after_minor, created_at) "
        "VALUES ('comp-money', 'USD', 100, 500, 500, '2026-01-01T00:00:02Z')")
    conn.execute(
        "INSERT INTO operator_resolutions (call_id, tx_id, compensation_id, decision, evidence, note, created_at) "
        "VALUES ('c-doubt', 't1', 'comp-doubt', 'note', NULL, 'fixture', '2026-01-01T00:00:03Z')")
journal.close()
journal = Journal.open(db)
epoch = journal.epoch
journal.close()
print(json.dumps({"epoch": epoch}))
"""


def run_frozen(source_root: Path, script: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Run ``python -c script`` with the frozen Phase 1 sources first on ``sys.path``."""

    return subprocess.run(
        [sys.executable, "-c", script, str(source_root), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


@dataclass(frozen=True)
class V1Fixture:
    path: Path
    epoch: int


def build_v1_fixture(source_root: Path, db: Path) -> V1Fixture:
    completed = run_frozen(source_root, _BUILD, str(db))
    assert completed.returncode == 0, completed.stderr
    epoch = int(json.loads(completed.stdout.strip().splitlines()[-1])["epoch"])
    assert not Path(str(db) + "-wal").exists()
    return V1Fixture(db, epoch)
