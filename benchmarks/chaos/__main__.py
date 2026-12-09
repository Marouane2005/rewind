"""``python -m benchmarks.chaos``: run the deterministic chaos benchmark and write its report.

``--list`` prints the schedule and its digest and runs nothing. Otherwise the selected instances run, one JSON report
(``--out``) and one markdown summary (``--markdown``, default the ``--out`` path with ``.md``) are written, and an
existing file is refused unless ``--force``. Exit codes: 0 every executed instance passed, 1 a violation or an
expectation mismatch, 2 a usage error or a harness error. Run it from a source checkout; it is not in the wheel.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from benchmarks.chaos import metrics, report, runner, schedule


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.chaos", description=__doc__)
    parser.add_argument("--seed", type=int, required=True, help="integer from 0 to 2**63-1")
    parser.add_argument("--scenarios", default="all", help="all, ci, or a comma list of families and template ids")
    parser.add_argument("--rounds", type=int, default=1, help="rounds per template (default 1)")
    parser.add_argument("--out", type=Path, help="JSON report path (required to run)")
    parser.add_argument("--markdown", type=Path, help="markdown summary path (default: --out with .md)")
    parser.add_argument("--force", action="store_true", help="replace an existing --out or --markdown")
    parser.add_argument("--timeout", type=float, default=60.0, help="per-instance cap in seconds (default 60)")
    parser.add_argument("--list", action="store_true", help="print the schedule and its digest, run nothing")
    return parser


def main(argv: list[str] | None = None, *, scenarios: Mapping[str, runner.ScenarioFn] | None = None) -> int:
    """``scenarios`` replaces the scenario table; it exists so tests can force a violation or a stall."""

    parser = _parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    options = parser.parse_args(arguments)
    try:
        sched = schedule.build_schedule(options.seed, options.scenarios, options.rounds)
    except ValueError as exc:
        parser.error(str(exc))
    if options.timeout <= 0:
        parser.error("--timeout must be positive")
    if options.list:
        for entry in sched:
            print(f"{entry['id']} {json.dumps(entry['params'], sort_keys=True)}")
        print(f"schedule_digest: {metrics.schedule_digest(sched)}")
        return 0
    if options.out is None:
        parser.error("--out is required to run")
    markdown = options.markdown if options.markdown is not None else options.out.with_suffix(".md")
    existing = [path for path in (options.out, markdown) if path.exists()]
    if existing and not options.force:
        print(f"{existing[0]} exists; use --force to replace it", file=sys.stderr)
        return 2
    git = report.git_state()  # taken before the run: the run itself writes nothing into the checkout
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    clock = time.monotonic()
    outcome = runner.run_all(
        options.seed, options.scenarios, options.rounds, timeout=options.timeout, scenarios=scenarios
    )
    built = report.build_report(
        outcome,
        command=["python", "-m", "benchmarks.chaos", *arguments],
        seed=options.seed,
        scenarios=options.scenarios,
        rounds=options.rounds,
        started_utc=started,
        duration_s=time.monotonic() - clock,
        git=git,
    )
    report.write_outputs(built, options.out, markdown, force=options.force)
    print(f"result: {built['result']}", file=sys.stderr)
    print(f"report: {options.out}  summary: {markdown}", file=sys.stderr)
    return runner.exit_code(outcome)


if __name__ == "__main__":
    raise SystemExit(main())
