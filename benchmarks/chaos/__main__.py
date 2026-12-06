"""``python -m benchmarks.chaos``: step 2 entry point (the report layer is added in step 3).

``--list`` prints the schedule and its digest and runs nothing. Otherwise the selected instances run and the raw
outcome data is written to ``--out`` (refused if it exists, unless ``--force``). Exit codes: 0 every executed instance
passed, 1 a violation or an expectation mismatch, 2 a usage error or a harness error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from benchmarks.chaos import metrics, runner, schedule


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.chaos", description=__doc__)
    parser.add_argument("--seed", type=int, required=True, help="integer from 0 to 2**63-1")
    parser.add_argument("--scenarios", default="all", help="all, ci, or a comma list of families and template ids")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--out", type=Path, help="where to write the outcome data")
    parser.add_argument("--force", action="store_true", help="overwrite an existing --out")
    parser.add_argument("--timeout", type=float, default=60.0, help="per-instance cap in seconds")
    parser.add_argument("--list", action="store_true", help="print the schedule and its digest, run nothing")
    options = parser.parse_args(argv)
    try:
        sched = schedule.build_schedule(options.seed, options.scenarios, options.rounds)
    except ValueError as exc:
        parser.error(str(exc))
    if options.list:
        for entry in sched:
            print(f"{entry['id']} {json.dumps(entry['params'], sort_keys=True)}")
        print(f"schedule_digest: {metrics.schedule_digest(sched)}")
        return 0
    if options.out is None:
        parser.error("--out is required to run")
    if options.out.exists() and not options.force:
        print(f"{options.out} exists; use --force to replace it", file=sys.stderr)
        return 2
    outcome = runner.run_all(options.seed, options.scenarios, options.rounds, timeout=options.timeout)
    options.out.write_text(json.dumps(outcome, indent=2, sort_keys=True) + "\n")
    print(f"result: {outcome['result']}", file=sys.stderr)
    return runner.exit_code(outcome)


if __name__ == "__main__":
    raise SystemExit(main())
