# The chaos benchmark

`python -m benchmarks.chaos` runs the real REWIND proxy as a subprocess against a local fake upstream, injects faults
from a seeded list, restarts the proxy, classifies and (in some scenarios) resolves the calls the fault left open, and
then counts violations. It exists to answer one question under an explicit list of faults: does the shipped proxy claim
certainty it does not have, lose an intent, send something twice, or leave a journal that fails its own verification?

It runs from a source checkout (it reuses `tests/support/`) and is not part of the wheel. The specification is
[PHASE_4_SPEC.md](PHASE_4_SPEC.md), the test plan [PHASE_4_TEST_PLAN.md](PHASE_4_TEST_PLAN.md) and the record of the one
full run made for the release [PHASE_4_ACCEPTANCE.md](PHASE_4_ACCEPTANCE.md).

## What a result means

Read these four sentences before any number. They are printed in every report.

- REWIND makes no exactly-once claim. An outcome that evidence cannot establish stays IN_DOUBT, and nothing is ever re-sent or retried automatically.
- Zero violations observed is not a proof. It means none was observed in the scenarios that ran, on this OS, Python and commit. It is not a score, not a comparison and not a target.
- Every scenario ran the real proxy as a subprocess against a local cooperative fake upstream that writes a receipt before it acts. It says nothing about a real server, a network or real power loss.
- Latency is informational. It is never a pass criterion and is shown only in its own section.

## How to run

```bash
python -m pip install -e ".[dev]"
python -m benchmarks.chaos --help
python -m benchmarks.chaos --seed 4 --scenarios ci --list
python -m benchmarks.chaos --seed 4 --scenarios ci --out /tmp/chaos-ci.json
python -m benchmarks.chaos --seed 4 --scenarios all --out /tmp/chaos-all.json
```

| Option | Meaning |
| --- | --- |
| `--seed N` | Required. An integer from 0 to 2**63-1. The same seed gives the same instances, parameters and order. |
| `--scenarios SPEC` | `all` (default), `ci` (one template per family, 12 instances) or a comma list of family names and template ids, for example `kill,control.clean`. |
| `--rounds R` | Rounds per template (default 1). Each round has its own seeded parameters. |
| `--out PATH` | Required to run. The JSON report. |
| `--markdown PATH` | The markdown summary. Default: the `--out` path with `.md`. |
| `--force` | Replace an existing `--out` or `--markdown`. Without it an existing file is refused (exit 2) and nothing runs. |
| `--timeout SECONDS` | Cap for one instance (default 60). An instance over the cap is a `harness_error`. |
| `--list` | Print the instances and the `schedule_digest` and run nothing: no process, no database. |

Exit codes: 0 every executed instance passed; 1 at least one instance violated an invariant or failed its expected
outcome; 2 a usage error or at least one harness error (a timeout, an unexpected exit of a required step). The report
is written in all three run cases. The `ci` set also runs inside the normal test run (`tests/benchmarks/test_ci_run.py`);
it prints its elapsed time and asserts none.

## What each measure means

Every `tools/call` the harness sends carries a payload unique to its instance and index, so an argument hash names one
intent. The harness never sends the same JSON-RPC id twice and never sends an intent again. Three sources of evidence are
used, and none is the proxy's own statement: the upstream's receipts (written and flushed before it acts), the client
transcript (what the harness read from the proxy), and the journal read through a read-only connection and by
`rewind journal verify`.

| Measure | What it counts | Pass |
| --- | --- | --- |
| `false_certainty` | The sum of (a) results the client was shown with no `RESPONSE_OBSERVED` row carrying the matching hash, (b) `RESPONSE_OBSERVED` rows with no `responded` receipt from the upstream, and (c) rows that a Phase 3 resolution left in a state other than `IN_DOUBT` or changed. | 0 |
| `lost_intent` | Upstream `tools/call` receipts with no journal row of the same argument hash. Checked at the end and after every restart and resolution. | 0 |
| `duplicate_side_effects` | Receipts beyond one per intent, plus any growth of the receipt count caused by a restart, a classification or a resolution. Reported by `business_key_trust`: with the echo contract every call is `CALL_ID_FALLBACK`, and the strong-contract group is shown with 0 calls and `not measured`, not as zero duplicates. | 0 |
| `in_doubt` | Rows in state `IN_DOUBT` when the scenario ends. It is compared with the scenario's expected count (or an allowed set), not driven to zero: `IN_DOUBT` is the correct state when the outcome is unknown. | equals expected |
| `verify` | `rewind journal verify` exit code and its `invariants:` line, plus the test-side invariant checker. Values `clean`, `violations(n)`, `refused(code)`, `not_run`. | `clean` |
| `outcome_match` | The scenario's expected rows, event histories and classification counts equal what was observed. | match |
| latency | Wall time of the faulted phase. Shown only under "Informational". | never |

An instance passes when the three counts are 0, `verify` is `clean`, `outcome_match` holds and the instance did not end in
a `harness_error`. The run passes when every executed instance passes. A `harness_error` is never a pass and is never
retried. A template that cannot run on this platform, and the real disk-full scenario, are listed under `not_run`; their
measures are `null` and they are in no total.

Each detector has a self-test that feeds it deliberately wrong evidence (built by direct SQL or hand-written receipts,
never by running the proxy against a bug) and requires a non-zero count. A detector that was never shown to report a
violation would not count as evidence.

## Scenarios

Eight families, each template with its own expected outcome, plus an unfaulted control: `kill` (SIGKILL at each crash
point, and at statements inside one tool-call transaction), `upstream-exit`, `malformed` (non-JSON line, unknown id,
duplicate response, bad id type, oversize frame), `slow` (a held response, client EOF, a kill while held), `cancel` (held,
late, unknown, then kill), `io-error` (injected `SQLITE_FULL`, `SQLITE_IOERR_WRITE`, `SQLITE_BUSY`), `restart` (repeated
restarts) and `resolve` (mixed resolutions after restart). The proxy has no call timeout, so "slow" means a held response,
a client EOF and a kill, not a timeout policy. The catalogue with each fault and expected outcome is section 6 of
[PHASE_4_SPEC.md](PHASE_4_SPEC.md).

## Determinism

The schedule is the list of `<template>#<round>` instances in a seeded order; each instance's parameters come from a
sub-seed of the run seed and the instance id, so selecting a subset changes no other instance. `schedule_digest` hashes
the schedule. `outcome_digest` hashes measures, rows, event sequences, exit classes, counts and resolution results, and
leaves out times, pids, paths, call ids, transaction ids and epochs. Running the same seed twice gives the same digests;
a difference in a field the digest leaves out is not detected. Two runs with equal digests show the same outcomes, not
that the proxy behaves the same under every timing.

## The report

`rewind-chaos-report/1`: `provenance` (command, seed, scenarios, rounds, `commit` and `dirty`, OS, Python, SQLite, REWIND
version, both digests, start time, duration), `instances`, `totals` (every sum next to its denominator: intents sent, rows,
upstream calls), `not_run`, `violations`, `harness_errors`, `statements` and `informational`. No rate is computed without
its denominator beside it. Start time and duration are informational and are not in the digests. The markdown summary is
printed from the same data and ends with the exact command to reproduce the run.

A report is committed under `benchmarks/reports/` only if it comes from an executed run on a clean checkout at a commit in
the history; a test checks every committed report.

## What this does not prove

- That REWIND has no bug. Zero violations means none was observed in these scenarios, with this seed, on this OS, Python and commit.
- Anything about a real MCP server, a network or a real disk. The upstream is a local, cooperative script that writes its receipt before it acts. A real server may send nothing, or lie.
- Anything about power loss. No power loss is injected; durability against it depends on the storage stack (see [durability.md](durability.md)).
- Anything about a real disk-full condition. The disk-full scenarios inject SQLite errors. The real-disk-full scenario is not run and is listed in `not_run` of every report that selects it.
- Anything about macOS or another Python version unless a CI run of the same commit shows it. A local report states the platform it ran on.
- That the external side effect happened or did not. REWIND classifies no external outcome, so the benchmark reports no external-outcome accuracy (EOA); `in_doubt` over the number of calls is the input to the unresolved-outcome rate, and the strong-contract duplicate rate has no data.
- That REWIND is better or worse than anything. There is no baseline, no comparison, no score and no target.
- Exactly-once behaviour. REWIND makes no exactly-once claim; the benchmark counts violations of a few invariants and nothing more.
