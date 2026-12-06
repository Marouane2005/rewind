"""H9: version 2 fixture builder.

Version 2 journals are written by the frozen Phase 2 build (``main`` at ``540d05b``), extracted from git
history exactly like the version 1 fixture. The rows mirror H5 and add the two ``IN_DOUBT`` origins a
Phase 2 build can leave: ``TRANSPORT_LOST`` and ``RESTART_IN_DOUBT``. The journal is closed cleanly.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.support.v1_fixture import V1Fixture, run_frozen

FROZEN_PHASE2_REF = "540d05b"

_BUILD = r"""
import json, sys
src, db = sys.argv[1], sys.argv[2]
sys.path.insert(0, src)
import rewind
assert rewind.__file__.startswith(src), rewind.__file__
from rewind.journal.store import Journal

SHA = "a" * 64
journal = Journal.open(db)
assert journal.schema_version == 2, journal.schema_version
journal.record_proxy_session(session_id="s0", tx_id="t0")
journal.record_tool_intent(call_id="c-restart", tx_id="t0", jsonrpc_id="c-restart", tool_name="echo",
    business_key="k-restart", business_key_trust="CALL_ID_FALLBACK", arguments_sha256=SHA)
journal.mark_tool_state(call_id="c-restart", tx_id="t0", state="FORWARDED", event_type="FORWARDED",
    only_from="INTENT_RECORDED")
journal.close()
journal = Journal.open(db)
assert journal.classify_orphans() == 1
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
journal.close()
journal = Journal.open(db)
epoch = journal.epoch
journal.close()
print(json.dumps({"epoch": epoch}))
"""


def build_v2_fixture(source_root: Path, db: Path) -> V1Fixture:
    """Build a version 2 journal with the frozen Phase 2 sources. The result is a path and its epoch."""

    completed = run_frozen(source_root, _BUILD, str(db))
    assert completed.returncode == 0, completed.stderr
    epoch = int(json.loads(completed.stdout.strip().splitlines()[-1])["epoch"])
    assert not Path(str(db) + "-wal").exists()
    return V1Fixture(db, epoch)
