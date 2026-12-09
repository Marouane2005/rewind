"""H11: version 3 fixture builder.

Version 3 journals are written by the frozen Phase 4 build (``main`` at ``6395c2c``, schema version 3),
extracted from git history like the version 1 and 2 fixtures. The rows are those of H9, built through
that build's ``Journal`` API, plus one operator resolution of the ``TRANSPORT_LOST`` call (a version 3
journal can hold ``OPERATOR_RESOLVED``). The journal is closed cleanly.
"""

from __future__ import annotations

import json
from pathlib import Path

from tests.support.v1_fixture import V1Fixture, run_frozen
from tests.support.v2_fixture import _BUILD as _V2_BUILD

FROZEN_PHASE4_REF = "6395c2c"

_RESOLVE = """
journal.resolve_in_doubt(call_id="c-doubt", tx_id="t1", decision="CONFIRMED_APPLIED",
    evidence="EXTERNALLY_RECONCILED", note="checked in the upstream system")
journal.close()
journal = Journal.open(db)
epoch = journal.epoch
"""

_BUILD = _V2_BUILD.replace("assert journal.schema_version == 2", "assert journal.schema_version == 3").replace(
    "journal.close()\njournal = Journal.open(db)\nepoch = journal.epoch\n", _RESOLVE.lstrip("\n"), 1
)


def build_v3_fixture(source_root: Path, db: Path) -> V1Fixture:
    """Build a version 3 journal with the frozen Phase 4 sources. The result is a path and its epoch."""

    completed = run_frozen(source_root, _BUILD, str(db))
    assert completed.returncode == 0, completed.stderr
    epoch = int(json.loads(completed.stdout.strip().splitlines()[-1])["epoch"])
    assert not Path(str(db) + "-wal").exists()
    return V1Fixture(db, epoch)
