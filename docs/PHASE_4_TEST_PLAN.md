# REWIND Phase 4 — Acceptance and Test Plan

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Nothing here is a claim that a test passed or that a benchmark ran: step 1 ran no new test and no benchmark. Results will be in `docs/PHASE_4_ACCEPTANCE.md`.
Revision: 2026-12-06. Decisions are adopted under their Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Specification: `docs/PHASE_4_SPEC.md` (requirements `P4-R<n>`, decisions `UD-<n>`, constraints `C<n>`).
Baseline: `main` at `6026513`.

## 1. Principles

- Tests come first: each test is written failing, then the behaviour is added. A test names its ID in the function name or docstring.
- Two kinds of test exist and are kept apart. **Tests of the benchmark** (this plan) check that the harness, the detectors, the schedule and the report are correct. **The benchmark** is the run itself; its numbers are never asserted by a test except the invariants of the CI-sized run (P4-60).
- A measure that has no test showing it can fail is not evidence (P4-R10). P4-30 to P4-33 come first in step 2.
- No test or document claims exactly-once, a score, a comparison or a target. P4-61 checks the denial is in the report.
- Real subprocesses only where a row says so. Detector, schedule, digest and report tests are in-process on hand-built data.
- Waits are condition polls with a timeout, never a fixed sleep used for ordering.
- A skipped test says why. Linux-only tests skip with a reason elsewhere. Nothing is reported as passed that did not run (C15).
- Existing Phase 2 and Phase 3 tests and `tests/support/` are not edited. The benchmark's own tests live in `tests/benchmarks/`.
- "Same outcome table" means equal `outcome_digest` (P4-R4); on a mismatch the test prints the first differing instance.

## 2. Platforms

| Code | Runner | Architecture |
| --- | --- | --- |
| L | `ubuntu-latest` (Python 3.11, 3.12, 3.13) | x86_64 |
| MA | `macos-15` (Python 3.12) | arm64 |
| MI | `macos-15-intel` (Python 3.12) | x86_64 |
| All | L, MA, MI | |

These are the CI jobs of `.github/workflows/ci.yml`. Nothing in step 1 ran on any of them. Nothing is claimed for macOS or for Python 3.11 and 3.13 until a CI run shows it.

## 3. Test harness (test and benchmark code only)

Reused unchanged: H1 launcher, H2 receipts, H3 invariant checker, H4 snapshots, H7 transcript, H8 `IN_DOUBT` builders (`tests/support/`). New, inside `benchmarks/chaos/` or `tests/benchmarks/`:

| ID | Component | Purpose |
| --- | --- | --- |
| H11 | Benchmark upstream (`benchmarks/chaos/upstream.py`) | Receipt format shared with H2, plus a `responded` line before each response frame and the modes `garbage-line`, `unknown-id`, `duplicate-response`, `bad-id-type` (UD-32). |
| H12 | Schedule and digests (`schedule.py`, `metrics.py`) | Seeded instance list, canonical JSON, `schedule_digest`, `outcome_digest`. |
| H13 | Evidence builders (tests only) | Hand-built wrong evidence: a journal with a `RESPONSE_OBSERVED` row and no `responded` receipt, a transcript result with no row, receipts with no row, two receipts with one hash, a journal that fails verification. Built by direct SQL or hand-written files, never by running the proxy against a bug. |
| H14 | CI-set runner | Runs the template set `ci` at the fixed seed through the same function the CLI uses. |

## 4. Fixed values

| Name | Value | Used by |
| --- | --- | --- |
| `CI_SEED` | 4 | P4-05, P4-60, P4-61 |
| `SEEDS_DIFFER` | 4 and 5 | P4-02 |
| `ci` template set | `kill.CP3`, `kill.CP4`, `kill.CP5`, `exit.pending`, `malformed.garbage`, `malformed.duplicate`, `slow.eof`, `cancel.held`, `io.full`, `restart.idempotent`, `resolve.mixed`, `control.clean` | P4-05, P4-60 |
| Per-instance cap | 60 s (`--timeout`) | P4-12, P4-60 |

## 5. Tests

### 5.1 Schedule and determinism (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-01 | P4-R3 | UD-33 | Build the schedule for `CI_SEED`, `all`, rounds 1, twice, in one process and in a second interpreter. | Equal instance lists and equal `schedule_digest`. | All |
| P4-02 | P4-R3 | UD-33 | Schedule for the two `SEEDS_DIFFER` seeds. | Digests differ; the instance set is the same, the order or a parameter differs. | All |
| P4-03 | P4-R3 | UD-33 | Parse the schedule and parameter modules with `ast`. | No `import random` outside `random.Random(...)`, no `time`, `datetime`, `uuid`, `os.urandom`, `secrets`, string `hash(`, or iteration over a `set`. | All |
| P4-04 | P4-R3 | UD-33 | Schedule with `--scenarios ci` and with `all`; compare the instances present in both. | Identical parameters and equal relative order. | All |
| P4-05 | P4-R4, P4-R5 | UD-34 | Run the `ci` set at `CI_SEED` twice in separate temporary roots (real subprocesses). | Equal `schedule_digest` and equal `outcome_digest`; the test prints the first differing instance on failure. | All |
| P4-06 | P4-R4 | UD-34 | In-process: mutate `latency_ms`, a pid, a temporary path, a `call_id` and a time in a recorded outcome; then mutate one count and one final state. | Digest unchanged for the first group, changed for the second. | All |
| P4-07 | P4-R4 | UD-34 | Run one resolution instance twice. | Same resolution results although `call_id` and `tx_id` differ between the runs. | All |

### 5.2 Harness (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-10 | P4-R2 | UD-31 | Import every `tests.support` name that `benchmarks/chaos` uses (collected by `ast`). | All resolve; a rename in `tests/support` fails this test. | All |
| P4-11 | P4-R2 | UD-32 | Run the benchmark upstream in every mode; parse its receipt file with `Receipts`. | `Receipts.tool_calls()` and `started_pids()` work; a `responded` line precedes each response frame (receipt time order). | All |
| P4-12 | P4-R17 | | Run an instance that kills the proxy and leaves the upstream orphaned; then one that exceeds a 2 s cap. | Orphan pid terminated and recorded; the timeout instance is `harness_error`, processes gone, run exit class 2, nothing outside the temporary root was written. | L, MA, MI |
| P4-13 | P4-R6, P4-R18 | UD-36 | List the templates for a platform that lacks a feature (patched platform flag) and for the real disk-full scenario. | The template is in `not_run` with a reason, absent from the totals, never `pass`. | All |
| P4-14 | P4-R1 | UD-30 | Run `git diff 6026513 -- src tests/support` in a checkout (skip when not a git checkout). | Empty, except that from step 3 the only changed line under `src/` is the `__version__` string. Tests under `tests/benchmarks/` are new files only. | All |

### 5.3 Scenario families (step 2; real subprocesses)

Each test runs the template, then the restart, classification, verify and, where the spec marks R, the resolution phases, and checks the expectation named in spec section 6.

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-20 | P4-R6, P4-R7 | | `kill.CP1`, `CP2`, `CP3`, `CP4`, `CP5`, `CP6`, `CP8` (one param each), plus `kill.CP7` as control. | Per `CRASH_POINTS`: row state before, exact history after restart, upstream call count, classification count; three counts 0; verify clean. | All |
| P4-21 | P4-R6 | | `kill.sql` at three seeded statement indexes. | Allowed outcomes only; the three counts 0. | All |
| P4-22 | P4-R6 | | `exit.pending` and `exit.after-init`. | `exit.pending`: one row `IN_DOUBT` with `TRANSPORT_LOST`, client error, one receipt. `exit.after-init`: no `tools/call` receipt. Counts 0. | All |
| P4-23 | P4-R6 | UD-32 | `malformed.oversize`, `.garbage`, `.unknown-id`, `.duplicate`, `.bad-id-type`. | Allowed outcomes only; no client result without a matching `RESPONSE_OBSERVED` and `responded` receipt; `.duplicate` adds no second row, event or result; counts 0. | All |
| P4-24 | P4-R6 | UD-35 | `slow.release`, `slow.eof`, `slow.kill`. | `slow.release`: `RESPONSE_OBSERVED`, one receipt. `slow.eof`: `IN_DOUBT`, no result delivered. `slow.kill`: as CP4. No sleep used for ordering. | All |
| P4-25 | P4-R6 | UD-15, UD-37 | `cancel.held`, `.late`, `.unknown`, `.kill`. | `.held`: `CANCEL_REQUESTED` then `IN_DOUBT`, `EVIDENCE_NOT_RECORDED`, result withheld, `in-doubt` shows `cancel_requested: true`. `.late`: unchanged `RESPONSE_OBSERVED`. `.unknown`: no write. `.kill`: as CP8. Counts 0. | All |
| P4-26 | P4-R6 | | `io.full`, `io.io`, `io.busy`, each at two seeded points. | Client error, no delivered result without evidence, row `IN_DOUBT` or absent, receipts never exceed intents. | All |
| P4-27 | P4-R7, P4-R11 | | `restart.idempotent` on a journal from each of the families above. | First classification equals the pending rows; second is 0; rows byte-identical; receipt count equal before and after both restarts. | All |
| P4-28 | P4-R8 | | `resolve.mixed` with seeded decisions, evidence and supersede. | Every resolved row still `IN_DOUBT`; receipts unchanged; I13 to I16 clean; `report reconciliation` totals equal the harness's record; `control.clean`: all `RESPONSE_OBSERVED`, `in_doubt` 0. | All |

### 5.4 Measures and their self-tests (step 2)

These use H13 data. Each must fail on wrong evidence (P4-R10).

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-30 | P4-R9, P4-R10 | | False certainty: (a) a client result with no row; (b) a `RESPONSE_OBSERVED` row with no `responded` receipt; (c) a resolved row whose state was changed to `RESPONSE_OBSERVED`. | Each case gives `false_certainty >= 1` with the matching part; the clean fixture gives 0. | All |
| P4-31 | P4-R9, P4-R10 | | Lost intent: receipts with one hash that has no journal row; the same hash present. | 1 then 0; multiset behaviour with repeated hashes. | All |
| P4-32 | P4-R9, P4-R10 | | Duplicates: two receipts with one hash; receipt count growing after a (simulated) restart. | `duplicate_side_effects` 1 and the growth case counted; the clean fixture 0. | All |
| P4-33 | P4-R9, P4-R10 | | Verify: a journal with a bad invariant (direct SQL, as P3-50 to P3-56) and a clean one; and a verify exit 2. | `violations(n)` and `refused(2)` reported, `clean` for the clean one; the exit-2 case is `harness_error`, not a pass. | All |
| P4-34 | P4-R9 | | `in_doubt` for journals with 0, 1 and 3 `IN_DOUBT` rows and a mix of other states. | Equals the number of rows in state `IN_DOUBT`; compared with the expected count. | All |
| P4-35 | P4-R12 | UD-38 | Call the pass function with latency set to 0 and to one hour. | Identical result; `inspect.signature` shows no latency parameter; a count of 1 fails regardless of latency. | All |

### 5.5 Send path (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-73 | P4-R11 | | Send the same JSON-RPC id twice through the harness send path. | Raises; the instance would be `harness_error`; no second frame is written. | All |

### 5.6 Report (step 3)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-40 | P4-R14 | | Build a report from a small recorded run. | `schema` is `rewind-chaos-report/1`; every provenance field present (`command`, `seed`, `scenarios`, `rounds`, `commit`, `dirty`, `os`, `python`, `sqlite`, `rewind_version`, both digests, `started_utc`, `duration_s`); `commit` is a 40-hex string or `null` with a reason. | All |
| P4-41 | P4-R14 | | Parse the JSON and the markdown of one report. | Every number in the markdown equals the JSON; latency appears only under "informational"; both carry the statements. | All |
| P4-42 | P4-R14 | | Recompute totals from `instances`. | Equal to `totals`; DSER split by `business_key_trust`; the strong group shown with 0 calls. | All |
| P4-43 | P4-R14, P4-R16 | | A run where a template is `not_run`. | Its measures are `null`, it is in `not_run`, it is in no total. | All |
| P4-44 | P4-R13 | UD-39 | `--out` pointing at an existing file, with and without `--force`. | Without: exit 2, file unchanged, nothing run. With: replaced. | All |
| P4-45 | P4-R16 | UD-40 | For each file in `benchmarks/reports/*.json`: validate provenance, check `git cat-file -e <commit>`, recompute totals. | All hold. Skips with "no committed report" when none exists. A report with `dirty: true` fails. | All |

### 5.7 Command line (step 3)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-50 | P4-R13 | UD-30 | `python -m benchmarks.chaos --help`; missing `--seed`; non-integer seed; unknown scenario. | Help exits 0 and names every option; each error exits 2 with one line and no traceback. | All |
| P4-51 | P4-R13 | | A run with a passing set, a run where a detector is forced to report one violation (test-only hook in the runner's input, not in the proxy), and a run with a forced timeout. | Exit 0, 1 and 2; the report is written in all three. | All |
| P4-52 | P4-R13 | | `--list` for two seeds. | Prints the instances and the digest, runs nothing (no process spawned, no database created), digest equals P4-01's. | All |

### 5.8 CI-sized run (step 3)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-60 | P4-R15 | UD-41 | Run the `ci` set at `CI_SEED` with the per-instance cap, through H14. | `result` is `pass`; `false_certainty`, `lost_intent`, `duplicate_side_effects` are 0; `verify` is `clean` for every instance; no `harness_error`; `not_run` lists only reasons the platform explains. The test records the elapsed time in its output, not as an assertion. | All |
| P4-61 | P4-R14, P4-R15 | | Read the report of P4-60. | The statements are present: no exactly-once claim; zero observed is not proof; local cooperative fake; latency informational. | All |

### 5.9 Packaging and release (step 3)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P4-70 | P4-R18 | UD-30 | Read `pyproject.toml`; list the files of a built wheel when `build` is available (otherwise skip with a reason). | `where = ["src"]`; no `benchmarks/` file in the wheel; the CI wheel smoke test still passes. | All (wheel part L) |
| P4-71 | P4-R19 | | Read `pyproject.toml`, `rewind.__version__`, `CHANGELOG.md`, `README.md`, `docs/benchmark.md`, `docs/traceability.md`. | Version 0.4.0 in both; changelog and README mention Phase 4; `docs/benchmark.md` has the statements; the README does not say exactly-once. | All |
| P4-72 | P4-R16, P4-R19 | | Search `benchmarks`, `src`, `tests`, `docs`, `examples`, `README.md`, `CHANGELOG.md` for the forbidden terms listed in the project instructions. | No match. Every table cell of `docs/PHASE_4_ACCEPTANCE.md` starts with a labelled run (OS, Python, SQLite, commit) or "not run". | All |

## 6. What these tests cannot prove

- **That REWIND is correct in general.** A run shows that no violation was observed in the instances that ran, at one seed, on one OS, Python and commit. Another seed or another fault may find one.
- **Real storage behaviour.** Process kills leave completed writes in the page cache. Power loss and device honesty are not exercised (`docs/durability.md`).
- **Real upstreams.** The upstream is a local cooperative fake. A killed proxy leaves its upstream running; the benchmark terminates it at the end of the instance and does not measure what it would have done.
- **Real disk-full on the tool-call path.** Injected SQLite errors only (UD-36).
- **Unordered concurrency.** Forced orderings only (UD-37).
- **That the digests are equal for the right reasons.** They exclude times, pids, paths and ids by decision (UD-34).
- **macOS and other Python versions** until CI has run them, and then only what the CI evidence lists. Not run in step 1.
- **Performance.** Latency is recorded and never judged.

## 7. Traceability (requirement → tests)

| Requirement | Tests |
| --- | --- |
| P4-R1 | P4-14, P4-72 |
| P4-R2 | P4-10, P4-11, P4-20 to P4-28 |
| P4-R3 | P4-01 to P4-04 |
| P4-R4 | P4-05, P4-06, P4-07 |
| P4-R5 | P4-05, P4-24 |
| P4-R6 | P4-13, P4-20 to P4-26 |
| P4-R7 | P4-20, P4-27 |
| P4-R8 | P4-28 |
| P4-R9 | P4-30 to P4-34 |
| P4-R10 | P4-30 to P4-33 |
| P4-R11 | P4-27, P4-32, P4-73 |
| P4-R12 | P4-35, P4-12, P4-33 |
| P4-R13 | P4-44, P4-50, P4-51, P4-52 |
| P4-R14 | P4-40 to P4-43, P4-61 |
| P4-R15 | P4-60, P4-61 |
| P4-R16 | P4-45, P4-72 |
| P4-R17 | P4-12 |
| P4-R18 | P4-13, P4-70 |
| P4-R19 | P4-70, P4-71, P4-72 |

## 8. Step order

Step 2 writes P4-30 to P4-35 first (the detectors can fail), then P4-01 to P4-07, P4-10 to P4-14, P4-20 to P4-28, P4-73. Step 3 writes P4-40 to P4-45, P4-50 to P4-52, P4-60, P4-61, P4-70 to P4-72, then runs the full benchmark once by hand and records it. Anything not run is written as not run.
