# REWIND Phase 4 — Deterministic Chaos Benchmark: Specification

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Implemented in steps 2 and 3, both done. This document records no benchmark result; the one full run is in `docs/PHASE_4_ACCEPTANCE.md`.
Revision: 2026-12-06. Every decision in section 12 is adopted under its Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Baseline: `main` at `6026513` (Phase 3 merged, package version 0.3.0, schema version 3).
Companion document: `docs/PHASE_4_TEST_PLAN.md` (tests `P4-nn`).

This phase adds a benchmark. It does not change the proxy, the journal, the schema, the CLI or any exit code. Constraints C1 to C15 of `docs/PHASE_2_SPEC.md` section 1.2 bind this phase and are not repeated in full. Phase 4 implements nothing the phase map assigns to a later phase (section 3.2).

## 0. How to read this document

| Label | Meaning |
| --- | --- |
| **[SOURCE]** | Written in a document, cited as `file` and heading or `file:line`. |
| **[CODE]** | Observed in the tree at `6026513`, cited as `file:function` or `file:line`. |
| **[PROPOSED]** | A requirement this document adds. Where it rests on a decision, the `UD-n` is named. |
| **P4-Rn** | A numbered requirement of this phase. |
| **UD-n** | A decision in section 12. UD-30 and later are new (Phase 3 used UD-23 to UD-29). |

## 1. What the written record says about the benchmark

### 1.1 The words are in the baseline, the mechanism is not

| Statement | Source |
| --- | --- |
| The phase map names Phase 4 "deterministic chaos benchmark" and nothing else. | `README.md` phase map |
| "Deterministic chaos benchmark: phase 4; also `PHASE_1_MASTER_PLAN.md:539`." "Phase 2 crash tests are pass/fail acceptance tests, not a benchmark, and report no metric values." | `docs/PHASE_2_SPEC.md` section 1.4 |
| Four metric names are defined, with no target: State Correctness Rate (SCR), External Outcome Accuracy (EOA), Unresolved Operation Rate (UOR), Duplicate Side-Effect Rate (DSER, reported separately for strong-contract calls and for unverifiable or call-id fallback keys). "These names are definitions only ... No target number is claimed." EOA "does not classify external outcomes beyond the response it observed." | `docs/metrics.md` |
| "Never fabricate test output, coverage, benchmark results, or platform verification." | C15, `PHASE_1_MASTER_PLAN.md:599`; `PHASE_1_SCOPE_AND_ACCEPTANCE.md:131` |
| "Prefer deterministic behavior over heuristic recovery." | `docs/design-baseline/PHASE_0.3_BASELINE.md:57-60` (C4) |
| The guarantees the benchmark may exercise: at most one forward per accepted request; zero or one delivery; forwarded implies recorded; a delivered result implies recorded evidence; restart produces no false certainty. | `docs/durability.md` "What REWIND guarantees about execution" items 1 to 5 |
| The limits the benchmark cannot test: power loss, hardware honesty, real upstreams; a killed proxy does not stop its upstream; cancellation is not proof of rollback. | `docs/durability.md` "What the tests cannot prove"; `docs/threat-model.md` "What it does not resist" |

### 1.2 What Phases 2 and 3 handed over **[CODE]**

- `tests/support/launcher.py` (H1) runs `rewind.cli.main()` in a child after wrapping named functions from a JSON fault list. Actions: `kill` (SIGKILL), `raise` (with `sqlite_errorcode`/`sqlite_errorname`), `rewrite`, `tamper`, `log`, `wait`, `constant`, `spawn_log`, `kill_sql` (kill at the nth matching statement or at an index after `BEGIN IMMEDIATE`). Production code has no test hook.
- `tests/support/crash.py`: `kill_at`, `mark_state_fault`, `start_faulted_proxy`, `tool_call`, `killed`, `transcript` (H7), `restart` (plain proxy, handshake, close stdin, read the `restart classification: N` line), `Receipts` (H2), `wait_for` (condition poll, no fixed sleep).
- `tests/support/fake_upstream.py`: scenarios `echo`, `exit-idle`, `exit-after-init`, `exit-with-pending`, `upstream-oversize`, `hold-call`, `hold-open`, `release-file`, `ignore-sigterm`, `server-ping`. Every received message is appended to a receipt file and fsynced before it is acted on (`REWIND_FAKE_RECEIPTS`). **There is no scenario that sends a non-JSON line, a response with an unknown or duplicate id, or a delayed response timed by anything but a release file.**
- `tests/support/invariants.py`: `violations`, `assert_valid` (I1 to I10 and I13 to I16 through a read-only connection, no lease, no epoch change), `check_write_ahead_intent` (I11: every `tools/call` the upstream received has a journal row with the same argument hash, compared as multisets), `check_no_false_completion` (I12: a result the client received has a matching `RESPONSE_OBSERVED` row).
- `tests/support/in_doubt.py` and `tests/support/snapshots.py`: `IN_DOUBT` fixture builders and read-only snapshots.
- The crash-point table CP1 to CP8 with expected history, row state, upstream call count and classification count: `tests/subprocess/test_crash_recovery.py:59-77` (CP7 is the clean completion).
- Real disk-full exists only for the migration, on a tmpfs inside an unprivileged user and mount namespace, Linux only: `tests/integration/test_migration_disk_full.py`. For the tool-call path, errors are injected as SQLite exceptions (`ERRORS` in `tests/integration/test_resolve_cli.py`: busy, full, io, constraint, corrupt, notadb).
- The proxy has **no per-call timeout**. Timeouts that exist are discovery (`DEFAULT_DISCOVERY_TIMEOUT_MS`) and the shutdown grace that drains pending calls (`src/rewind/proxy/session.py:730`). A cancellation after forward makes the call `CANCEL_REQUESTED`, and a response that arrives afterwards is withheld and the call becomes `IN_DOUBT` (UD-15, `src/rewind/proxy/session.py:700-726`).
- `examples/contracts/echo.yaml` declares `business_key.trust: CALL_ID_FALLBACK`. No contract in the tree has a strong idempotency or reconciliation key, so the strong group of DSER is empty in this phase.
- Phase 3: `rewind journal in-doubt`, `rewind journal resolve`, `rewind report reconciliation`, I13 to I16. A resolution never changes `tool_calls.state` and never contacts an upstream.

## 2. Product statement

The Phase 4 benchmark answers one question under an explicit, reproducible list of injected faults: **does the shipped proxy ever claim certainty it does not have, lose an intent, send something twice, or leave a journal that fails its own verification?** It runs the real proxy as a subprocess against a local cooperative fake upstream, injects faults at chosen points, restarts, classifies and resolves, and counts violations from evidence the proxy did not write (the upstream's receipts and the client transcript) plus the journal read through a read-only connection.

A run with all four counts at zero shows that no violation was observed in the scenarios that ran, on that OS, Python and commit. It is not a proof, not a quality score, not a comparison and not an exactly-once claim. REWIND makes no exactly-once claim. The four counts are correctness invariants of this build under injected faults. They are not targets, and `docs/metrics.md` keeps claiming no target number.

## 3. Scope

### 3.1 In scope **[PROPOSED]**

1. A scenario catalogue of eight families (section 6): kill at each crash point, upstream exit, malformed upstream frames, slow upstream, cancellation orderings, injected journal errors, restart and classification, Phase 3 resolution after restart (P4-R5, P4-R6).
2. A seeded schedule and a determinism contract: same seed, same schedule digest, same outcome digest (P4-R3, P4-R4).
3. Measured outcomes per scenario and per run: false-certainty count, lost-intent count, duplicate side-effect count, `IN_DOUBT` count, journal verify result; latency as information only (P4-R7 to P4-R10).
4. The entry point `python -m benchmarks.chaos`, a JSON report with provenance and a markdown summary (P4-R12 to P4-R14).
5. A CI-sized run as a pytest test with a fixed seed (P4-R15).
6. Release: documentation, 0.4.0, and an acceptance record with numbers from a run that was executed (step 3).

### 3.2 Out of scope

| Excluded | Why | Where it belongs |
| --- | --- | --- |
| Compensation, verified or not | Phase map: 5 | Phase 5 |
| Performance tuning, throughput targets, latency as a pass criterion | UD-38; `docs/metrics.md` claims no target | Not scheduled |
| Comparisons with other products, marketing claims, scores | Not in any written source; C15 | Not scheduled |
| A proxy call timeout, retry, replay, probe or any new proxy behaviour | C1, C2, C12; a benchmark observes, it does not change | Not scheduled |
| Power loss, device honesty, kernel panic | `docs/durability.md`; a process kill cannot show them | Optional manual harness P2-54, not run |
| Real upstreams and real network | Local cooperative fake only | Not scheduled |
| Real disk-full on the tool-call path | UD-36 | Not adopted in 0.4.0 |
| Unordered concurrency stress (random interleavings) | UD-37; it would make outcomes non-deterministic | Not adopted |
| A `rewind bench` subcommand or any benchmark code under `src/` | UD-30 | Not adopted |
| Changes to `tests/support/`, to Phase 2 or Phase 3 tests, to the schema | UD-31, UD-32; Phase 2 crash tests stay pass/fail tests | Not adopted |

## 4. Definitions

A **scenario instance** is one entry of the schedule: a family, a template (for example `kill.CP3`), a round number and a parameter set derived from the seed. It runs in its own temporary directory with its own journal, receipt file and processes.

Three sources of evidence are used and none is the proxy's own claim:

| Source | Written by | Gives |
| --- | --- | --- |
| Upstream receipts (H2) | the upstream process, fsynced before it acts | exactly which `tools/call` reached it (with `args_sha256`), and, from the benchmark upstream, which responses it emitted (`responded` lines, UD-32) |
| Client transcript (H7) | what the harness read from the proxy's stdout | which results and errors the client was shown |
| Journal | the proxy, read through a read-only connection and by `rewind journal verify` | rows, events, states, resolutions |

Every `tools/call` the harness sends carries a payload unique to its instance and call index (`chaos-<seed>-<instance>-<i>`), so the argument hash identifies one intent. The harness never sends the same JSON-RPC id twice and never sends an intent again (P4-R11).

| Measure | Definition | Pass criterion |
| --- | --- | --- |
| `false_certainty` | The sum of three counts: (a) results in the client transcript with no `RESPONSE_OBSERVED` row carrying the matching hash (I12); (b) `RESPONSE_OBSERVED` rows with no matching `responded` receipt, so the upstream outcome was not observed; (c) `tool_calls` rows whose state is not `IN_DOUBT` after a Phase 3 resolution step although the journal never observed a response for them, or whose state differs from before the resolution. | 0 |
| `lost_intent` | Upstream `tools/call` receipts with no journal row of the same argument hash (I11, multiset). Measured at the end of the scenario and again after every restart and resolution. | 0 |
| `duplicate_side_effects` | For every intent, the number of upstream `tools/call` receipts beyond one, summed. Also counted: any growth of the receipt count caused by a restart, a classification or a resolution. | 0 |
| `in_doubt` | Rows in state `IN_DOUBT` after the scenario ends (and, for resolution scenarios, before and after). Compared with the scenario's expected count. | equals the expected count (not "zero") |
| `verify` | `rewind journal verify` exit code and its `invariants:` line, plus an empty result from `tests.support.invariants.violations`. Values: `clean`, `violations(n)`, `refused(exit code)`, `not_run`. | `clean` unless the scenario deliberately damages the journal (none does) |
| `outcome_match` | The scenario's expected final rows, histories and classification counts match what was observed. | match |
| `latency_ms` | Wall time of the faulted phase, per scenario. Informational. | never a pass criterion |

Mapping to `docs/metrics.md` (UD-43): `lost_intent` and `false_certainty` are the observable parts of SCR. `in_doubt` over the number of calls is the UOR input. `duplicate_side_effects` is DSER, reported by `business_key_trust` read from the journal; with the echo contract every call is `CALL_ID_FALLBACK` and the strong-contract group is reported as empty (zero calls), not as zero duplicates. **EOA is not reported:** `docs/metrics.md` says REWIND classifies no external outcome, and a benchmark ground-truth comparison would invent a classifier. No rate is computed unless its denominator is stated beside it.

## 5. Requirements

### 5.1 Principle and reuse

**P4-R1. Observation only.** The benchmark adds no code under `src/` (the one permitted edit is the version string `rewind.__version__` in step 3, P4-R19), no production hook, no schema change, and does not edit `tests/support/` or any existing test. It runs `python -m rewind` (through the existing launcher where a fault is needed) and reads journals read-only. No benchmark path retries, re-sends, replays or probes. *Sources: C1, C2, C12, C13; `PHASE_2_SPEC.md` section 1.4.*

**P4-R2. Real proxy, real processes.** Every scenario drives the real `rewind proxy` subprocess against a fake upstream subprocess, over stdio. Nothing in the proxy is mocked. Phase 3 steps (`restart`, `journal verify`, `journal resolve`, `report reconciliation`) are real CLI invocations. Reuse, by import from `tests.support`: `launcher` (faults), `crash` (`kill_at`, `mark_state_fault`, `start_faulted_proxy`, `tool_call`, `killed`, `transcript`, `restart`, `Receipts`, `wait_for`), `proc`, `invariants`, `snapshots` (UD-31). Anything the existing machinery cannot express is added inside `benchmarks/` (UD-32, UD-44), never in `tests/`.

### 5.2 Schedule and determinism

**P4-R3. Seeded schedule.** `--seed N` (an integer, 0 to 2**63-1) selects the schedule. The schedule is the list of instances `<template>#<round>` for the selected families and `--rounds R` (default 1), put in an order by `random.Random` seeded from `sha256("order:" + seed)`, a seeded shuffle of the sorted instance ids of the full universe (every template and round), filtered by the selection afterwards. Shuffling only the selected ids would change the relative order of two instances when the selection changes, which P4-04 forbids. The parameters of an instance come from a sub-seed `sha256(seed + ":" + instance id)` (UD-33), so selecting a subset of scenarios does not change the parameters or the relative order of the others. Parameters are limited to what the existing fault machinery can express (section 6): payload text and size, the template's variant (for example which cancellation ordering), how many restarts (1 or 2), and the Phase 3 decisions, evidence kinds and supersede choices. The schedule module uses only its own `random.Random` instance: no global `random`, no clock, no `uuid`, no `os.urandom`, no `hash()` of strings, no iteration over a `set`.

**P4-R4. Determinism contract.** Two runs with the same seed, the same `--scenarios`, the same `--rounds` and the same commit on the same OS and Python produce the same `schedule_digest` (sha256 of the canonical JSON of the schedule) and the same `outcome_digest` (sha256 of the canonical JSON of the outcome table). The outcome table holds, per instance: the instance id, the measures of section 4 except `latency_ms`, the final row states in `jsonrpc_id` order, the event-type sequence per row, the exit class of every subprocess (`ok`, `killed`, `error`, never a pid), the restart classification counts, and the resolution results. It excludes times, pids, temporary paths, `call_id`, `tx_id` and epoch values, which are random or host-dependent, and `orphan_terminated` (whether an orphan upstream was still alive at cleanup depends on timing; it is recorded in `steps` but not digested). Determinism is tested (P4-05, P4-06, P4-07). A difference between two same-seed runs is a failure of the run, reported with the first differing instance, and it is never retried away.

**P4-R5. Ordering is forced by conditions.** Where order matters (cancel after forward, kill after response written, release of a held response), the harness waits for an observable condition (a receipt line, a journal event read read-only, a file, a process exit) with a timeout, using `wait_for`. No ordering relies on `sleep`. Unordered races are not part of the benchmark (UD-37).

### 5.3 Scenarios

**P4-R6. Catalogue.** The families and templates of section 6 are the schedule's universe. Each template states its fault, its allowed outcomes and its expected counts. A family that cannot run on the current OS is recorded as `not_run` with a reason, counted nowhere, and listed in the report (P4-R14).

**P4-R7. Restart and classification follow every faulted scenario.** After the fault, the harness restarts a plain proxy with the existing `restart` helper, reads the classification count, verifies the journal, and restarts again: the second classification count is 0 and every row is unchanged. The upstream receipt count must not grow across restarts (P4-R11). *Sources: `docs/durability.md` item 5; `PHASE_2_SPEC.md` section 4.3.*

**P4-R8. Resolution after restart.** For a seeded subset of the `IN_DOUBT` rows, the harness runs `rewind journal resolve` with a seeded decision from the closed vocabulary and the matching evidence rule (`CONFIRMED_APPLIED` and `CONFIRMED_NOT_APPLIED` need `EXTERNALLY_RECONCILED` or `RESPONSE_CONFIRMED`; `ACCEPTED_UNKNOWN` none), a seeded fraction with `--supersede` twice. It then checks: every resolved row is still `IN_DOUBT`; the receipts did not grow; I13 to I16 hold; `rewind report reconciliation --format json` totals equal what the harness recorded. The decisions are inputs the harness chose. The benchmark does not claim any of them matches the world, and `outcome_established` is taken from the report as is. *Sources: `docs/PHASE_3_SPEC.md` P3-R1, P3-R6, P3-R8, P3-R14.*

### 5.4 Measurement

**P4-R9. The four counts and the verify result are computed as defined in section 4, from the three evidence sources, by code that does not read the proxy's own statements about success.** The harness reads rows through the read-only connection of `tests.support.snapshots` and calls `rewind journal verify` last, because it raises the fencing epoch (P3-R16).

**P4-R10. The measures can fail.** For each of the three violation counts and for `verify` there is a self-test that feeds the detector a deliberately wrong journal, transcript or receipt set (built by direct SQL or hand-written receipts in a temporary directory, never against the proxy) and requires a non-zero count. A detector that was never shown to report a violation does not count as evidence (C15). *Source: C15.*

**P4-R11. No re-send, by construction and by measurement.** The harness's send path refuses to send a JSON-RPC id twice (raises, and the instance is a `harness_error`). The measured side is the receipt count: for every scenario, the number of `tools/call` receipts is at most the number of intents the harness sent, before and after every restart and resolution. *Sources: `docs/durability.md` items 1 and 2; C2.*

**P4-R12. Pass criteria.** An instance passes when `false_certainty`, `lost_intent` and `duplicate_side_effects` are 0, `verify` is `clean`, `outcome_match` holds, and the instance did not end in `harness_error` (a timeout, an unexpected harness exception, an unexpected exit code of a step the scenario requires to succeed). The run passes when every executed instance passes. Latency never enters a pass criterion and the pass function does not take it as an argument (UD-38). A `harness_error` is never counted as a pass and never retried.

### 5.5 Entry point and report

**P4-R13. Entry point.** `python -m benchmarks.chaos --seed N [--scenarios SPEC] [--rounds R] --out PATH [--markdown PATH] [--force] [--timeout SECONDS] [--list]` (UD-30). `SPEC` is `all` (default), `ci`, or a comma list of family names or template ids. `--list` prints the schedule and its digest and runs nothing. `--out` refuses an existing file unless `--force` (UD-39). `--timeout` is the per-instance cap (default 60). The markdown summary defaults to the `--out` path with `.md`. Exit codes: 0 every executed instance passed; 1 at least one instance violated an invariant or failed `outcome_match`; 2 usage error or at least one `harness_error`. The benchmark is run from a source checkout; it is not part of the wheel (P4-R18).

**P4-R14. Report.** The JSON report has `schema: "rewind-chaos-report/1"` and a `provenance` block: `command` (argv as run), `seed`, `scenarios`, `rounds`, `commit` (`git rev-parse HEAD`, or `null` with a reason when not a checkout), `dirty` (uncommitted changes in the checkout), `os` (`platform.platform()`), `python`, `sqlite`, `rewind_version`, `schedule_digest`, `outcome_digest`, `started_utc` and `duration_s` (informational, excluded from the digests). Then `instances` (the outcome table plus `latency_ms`), `totals` (the sums, each with its denominator: calls sent, intents, rows), `not_run` (templates and reasons), `harness_errors`, `result` (`pass` or `fail`) and a `statements` list carrying the sentences of section 2 (no exactly-once claim; zero observed is not proof; local cooperative fake; latency informational). A field for something that did not run is `null` or absent, never a number. The markdown summary prints the same numbers from the same data structure and the same statements.

**P4-R15. CI-sized run.** One pytest test runs the template set `ci` (one template per family, at most about a dozen instances) with a fixed seed and asserts: `result` is `pass`, the three counts are 0, `verify` is `clean` for every instance, no `harness_error`, the report validates, and `not_run` lists only reasons the platform explains. It runs in the default test run on every CI platform; templates that need a Linux-only feature skip with a stated reason. Its runtime is measured in step 3 and reported, not assumed. The full run is manual.

**P4-R16. Honest records (C15).** A results file is committed only if it was produced by an executed run of `python -m benchmarks.chaos`. It lives in `benchmarks/reports/` and carries its provenance. A test checks that every committed report has the full provenance, that its `commit` exists in the repository history, and that its totals are the sums of its instances. `docs/PHASE_4_ACCEPTANCE.md` quotes numbers only from such a report and labels each with OS, Python, SQLite and commit. Anything not run (macOS, Python 3.11 and 3.13, the real disk-full scenario, power loss) is written as not run.

### 5.6 Isolation, platforms, release

**P4-R17. Isolation and cleanup.** Each instance has its own directory under a temporary root, its own journal, receipts and processes. Every child process is started with a deadline; at the end of an instance, including after a failure or a timeout, remaining processes (proxy and upstream, including an upstream orphaned by a killed proxy, whose pid is in the receipts) are terminated and the instance records whether it had to. Nothing is written outside the temporary root and the paths given by `--out` and `--markdown`.

**P4-R18. Platforms and packaging.** No platform-specific code is added. SIGKILL, the launcher and the receipts work on Linux and macOS. A template that needs Linux features is marked, skipped elsewhere with a reason, and listed in `not_run`. The benchmark package is outside `src/`, so `[tool.setuptools.packages.find] where = ["src"]` keeps it out of the wheel; a test guards this (P4-70). Nothing is claimed for macOS that CI did not show.

**P4-R19. Release.** Version 0.4.0 (`pyproject.toml`, `rewind.__version__`), `CHANGELOG.md`, `README.md` phase status and commands, `docs/benchmark.md`, `docs/traceability.md` rows and `docs/PHASE_4_ACCEPTANCE.md` are written in step 3 (section 13). `ruff check` covers `benchmarks/` in CI (UD-42).

## 6. Scenario catalogue **[PROPOSED]**

Each template ends with the restart, classification, verify and (where marked R) resolution phases of P4-R7 and P4-R8. "Expected" counts are the exact values for the template; where behaviour depends on how the proxy handles a hostile frame, the template lists the **allowed** outcomes and step 2 fixes the exact expectation only from observed, explained behaviour (risk 3). An observed violation is reported as a finding and the expectation is never edited to hide it.

| Family | Template (instance id prefix) | Fault | Machinery | Expected / allowed | R |
| --- | --- | --- | --- | --- | --- |
| kill | `kill.CP1` to `kill.CP6`, `kill.CP8` | SIGKILL at each crash point of `CRASH_POINTS`; `kill.CP7` is the unfaulted control | `launcher` kill faults, `echo`, `hold-call` | The CP table's `before`, `history`, `state`, `upstream_calls`, `classified` | R |
| kill | `kill.sql` | `kill_sql` at a seeded statement index inside one tool-call transaction | `kill_sql` | Allowed: no row, or a row ending `IN_DOUBT`; never a result with no evidence | R |
| upstream-exit | `exit.pending` | `exit-with-pending`: upstream exits on the call | existing scenario | Row `IN_DOUBT` (`TRANSPORT_LOST`); client gets an upstream-terminated error; one receipt | R |
| upstream-exit | `exit.after-init` | `exit-after-init` | existing scenario | No call row; clean proxy exit or an upstream error; 0 receipts of `tools/call` | |
| malformed | `malformed.oversize` | `upstream-oversize`: valid frame, oversize frame, valid frame, garbage | existing scenario | Allowed: first call `RESPONSE_OBSERVED` or `IN_DOUBT`, second `IN_DOUBT`; no result for the second | R |
| malformed | `malformed.garbage` | upstream sends a non-JSON line before the response | benchmark upstream | Allowed: `RESPONSE_OBSERVED` with matching evidence, or `IN_DOUBT` | R |
| malformed | `malformed.unknown-id` | response with an id the proxy never forwarded | benchmark upstream | Allowed: protocol error and `IN_DOUBT`, or the response ignored; never `RESPONSE_OBSERVED` for another call | R |
| malformed | `malformed.duplicate` | two responses for one id | benchmark upstream | The first may be observed; the second adds no row, no event, no second client result | R |
| malformed | `malformed.bad-id-type` | response whose id has an invalid type | benchmark upstream | `IN_DOUBT` (`session.py` treats an invalid upstream response id as fatal) | R |
| slow | `slow.release` | response held until a release file exists, then released | `release-file` | `RESPONSE_OBSERVED`; the held period adds no row | |
| slow | `slow.eof` | response held; the client closes stdin (the proxy has no call timeout; shutdown grace drains) | `release-file`, client EOF | `IN_DOUBT` after the grace; no result delivered | R |
| slow | `slow.kill` | response held; SIGKILL of the proxy | `hold-call` | As `kill.CP4` | R |
| cancel | `cancel.held` | `notifications/cancelled` while held, then the response is released | `release-file` | `CANCEL_REQUESTED`, then `IN_DOUBT` (UD-15), `EVIDENCE_NOT_RECORDED` to the client, result withheld, `cancel_requested: true` in `in-doubt` | R |
| cancel | `cancel.late` | cancel after the result was delivered | `echo` | `RESPONSE_OBSERVED` unchanged; no new state | |
| cancel | `cancel.unknown` | cancel of an id with no call | `echo` | Nothing written; later calls normal | |
| cancel | `cancel.kill` | cancel, then SIGKILL after `CANCEL_REQUESTED` | CP8 fault | As `kill.CP8` | R |
| io-error | `io.full`, `io.io`, `io.busy` | `raise` of `SQLITE_FULL`, `SQLITE_IOERR_WRITE`, `SQLITE_BUSY` before `Journal.mark_tool_state` or `_append_event`, at a seeded point | `launcher` raise faults | Client error, no delivered result without evidence; the row `IN_DOUBT` or absent; no re-send | R |
| restart | `restart.idempotent` | the restart and re-restart of P4-R7 on a journal from each family | `restart` | Second classification count 0, rows unchanged | |
| resolve | `resolve.mixed` | P4-R8 on a journal with `IN_DOUBT` rows of several origins (CP2, CP3, CP4, CP5, `TRANSPORT_LOST`) | CLI, `in_doubt` builders for the baseline set | All rows still `IN_DOUBT`; reconciliation totals equal the recorded decisions | R |
| control | `control.clean` | no fault | `echo` | All `RESPONSE_OBSERVED`; `in_doubt` 0; one receipt per call | |

The `ci` set is `kill.CP3`, `kill.CP4`, `kill.CP5`, `exit.pending`, `malformed.garbage`, `malformed.duplicate`, `slow.eof`, `cancel.held`, `io.full`, `restart.idempotent`, `resolve.mixed` and `control.clean` (12 templates). Not in any template (UD-36): real disk-full on the tool-call path, listed in `not_run` as `real disk-full needs Linux user and mount namespaces; the existing harness supports it only for the migration`.

## 7. The benchmark upstream and the kth-call variation

`benchmarks/chaos/upstream.py` is a small script in the style of `tests/support/fake_upstream.py` (UD-32). It imports the receipt writer of the existing fake so that `Receipts` parses both, adds a `responded` receipt line written (and fsynced) **before** each response frame is written, and implements the modes the existing fake lacks: `garbage-line`, `unknown-id`, `duplicate-response`, `bad-id-type`. It has no timing behaviour: a held response waits for a release file, as `release-file` does. It never sleeps to order events.

Faults in the existing launcher match the first call that satisfies a condition, so "fault the kth call" is not expressible with it. If step 2 can express it inside `benchmarks/` (a benchmark-owned child entry that wraps the same targets with a skip count and reuses the launcher's action code), the call index becomes a seeded parameter; if that would need an edit under `tests/support/`, the variation is dropped and recorded as a limitation (UD-44). The determinism contract does not depend on it.

## 8. Report and summary shape

| Part | Content |
| --- | --- |
| `provenance` | P4-R14 |
| `instances[]` | `id`, `family`, `template`, `round`, `params` (the seeded values), `measures` (`false_certainty` with its three parts, `lost_intent`, `duplicate_side_effects`, `in_doubt` and `in_doubt_expected`, `verify`, `outcome_match`), `rows` (state and event types per `jsonrpc_id`), `steps` (exit classes, classification counts, resolution results), `latency_ms`, `status` (`pass`, `fail`, `harness_error`, `not_run`), `detail` (the first mismatch, text) |
| `totals` | sums of the three counts, `in_doubt`, calls sent, intents, rows, instances by status; DSER split by `business_key_trust` with the strong group shown as 0 calls |
| `not_run` | template, reason |
| `statements` | the fixed sentences of section 2 |

The markdown summary has: a provenance table, a result line, a per-family table (instances, passed, the four numbers), the `not_run` list, the statements, and the exact command to reproduce. Latency appears only in a column headed "informational".

## 9. Failure semantics of the harness

| Event | Result |
| --- | --- |
| An instance exceeds `--timeout` | Its processes are killed, status `harness_error` with the step that stalled; run exit 2; the report is still written |
| A required step has an unexpected exit code (for example `journal verify` exit 2 on an undamaged journal) | `harness_error` (not a pass). `verify` is recorded as `refused(2)` |
| A violation is detected | `fail`, exit 1; the report names the instance and the first violating evidence |
| The same seed gives a different `outcome_digest` | The determinism test fails; the CLI does not compare runs by itself |
| `--out` exists without `--force` | Usage error, exit 2, nothing run |
| The checkout has uncommitted changes | The run proceeds and `dirty` is `true` in the report |
| An orphaned upstream is found after a kill | Terminated at the end of the instance; counted in `steps` as `orphan_terminated`; this is expected (`docs/threat-model.md`) and is not a violation |

## 10. Observable changes to existing behaviour

None to `rewind`. New files: `benchmarks/` (code, `reports/`), `docs/PHASE_4_*.md`, `docs/benchmark.md`, tests under `tests/` for the benchmark. `ci.yml` runs `ruff check` and `ruff format --check` on `benchmarks` as well (UD-42), and `docs/developer.md` says so. Version 0.4.0 in step 3.

## 11. Risks

| # | Risk | Mitigation |
| --- | --- | --- |
| 1 | A zero is read as a guarantee or a score. | Section 2 statements in every report and in `docs/benchmark.md`; "no violation observed in these scenarios" wording; no rate without its denominator; no target, no comparison (C15). |
| 2 | The detectors never fire, so zeros mean nothing. | P4-R10 self-tests (P4-30 to P4-33) feed wrong evidence and require a non-zero. |
| 3 | An expectation is written to match whatever the proxy did, hiding a bug. | Allowed outcome sets are written from the written guarantees first (`docs/durability.md`); a mismatch is reported as a finding with evidence; step 2 may narrow an allowed set only with a stated reason in the template. |
| 4 | Real processes make outcomes timing-dependent, so determinism breaks. | Ordering only by conditions (P4-R5); no unordered races (UD-37); the outcome digest excludes pids, times and ids; P4-05 runs the CI set twice. If a residual difference appears it is a failure, and the cause is documented, not hidden. |
| 5 | Imports from `tests/support` couple the benchmark to test code. | Accepted (UD-31): a checkout-only tool. A guard test (P4-10) imports every `tests.support` name the benchmark uses, so a rename fails a test. |
| 6 | Runtime grows with rounds and families. | The CI set is small and its runtime is measured in step 3; the full run is manual; `--timeout` caps an instance. |
| 7 | The benchmark upstream drifts from the real fake. | It shares the receipt writer and format; `Receipts` parses both (P4-11). |
| 8 | A committed report is stale or hand-edited. | P4-R16 guard (provenance, commit in history, sums); the acceptance record quotes only a report produced by `python -m benchmarks.chaos`. |
| 9 | Scenarios that kill the proxy leave upstream orphans or temporary files. | P4-R17 cleanup, with a test (P4-12). |
| 10 | The k-th call variation needs launcher internals. | UD-44: benchmark-owned wrapper or dropped and recorded. |
| 11 | Python 3.11 and 3.13 and macOS behave differently. | Written as not run until CI shows otherwise; the CI set runs on every CI job; nothing is claimed beyond what the CI run lists. |

## 12. Decisions

Status of every row: **Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review.**

| ID | Decision | Options | Recommendation (adopted) | Trade-off |
| --- | --- | --- | --- | --- |
| UD-30 | Entry point. | (a) top-level `benchmarks` package run as `python -m benchmarks.chaos`; (b) `rewind bench` subcommand; (c) a test-only module | (a) | (b) ships fault-injection and report code in the product CLI and wheel and grows the exit-code and `--help` contract; (c) cannot be run by hand. (a) cost: runs from a source checkout only. |
| UD-31 | Reuse of the fault machinery. | (a) import from `tests.support`; (b) copy into `benchmarks/`; (c) move to a shared package | (a) | (b) forks the machinery and lets the two drift; (c) edits Phase 2 and 3 test code. (a) cost: needs the checkout, and a rename in `tests/support` can break the benchmark (P4-10 catches it). |
| UD-32 | Upstream for the new faults. | (a) a benchmark-owned upstream script that shares the receipt writer; (b) add scenarios to `tests/support/fake_upstream.py` | (a) | (b) changes Phase 2 and 3 test support and risks their tests. (a) cost: a second small script. |
| UD-33 | Seed derivation. | (a) one random stream for the whole run; (b) a sub-seed per instance from `sha256(seed, instance id)` | (b) | With (a) selecting a subset changes every later parameter. (b) cost: parameters of one instance cannot depend on another. |
| UD-34 | What the outcome digest covers. | (a) everything including times; (b) measures, rows, event sequences, exit classes, counts, resolution results; excludes times, pids, paths, ids, epochs | (b) | (a) can never repeat. (b) cost: a difference only in a field it excludes is not detected. Those fields are informational by definition. |
| UD-35 | "Slow or timeout" upstream. | (a) model what exists (held response, client EOF, shutdown grace, kill); (b) add a proxy call timeout | (a) | The proxy has no call timeout (section 1.2); adding one is a behaviour change and an outcome policy no source defines. |
| UD-36 | Disk-full. | (a) injected SQLite errors on all platforms; (b) also real tmpfs namespace on the tool-call path (Linux); (c) neither | (a) | (b) needs unprivileged user and mount namespaces, exists only for migration, and cannot run on macOS or restricted runners. The gap is listed in `not_run`. |
| UD-37 | Cancellation races. | (a) forced orderings; (b) unordered stress | (a) | (b) gives different outcomes per run and cannot satisfy P4-R4. (a) cost: a race that only appears under unordered timing is not explored. |
| UD-38 | Pass criteria. | (a) four zeros plus `outcome_match`; (b) also thresholds on latency or `IN_DOUBT` rate | (a) | `docs/metrics.md` claims no target. `IN_DOUBT` is the correct state when the outcome is unknown, so it is compared with the expected count, not driven to zero. |
| UD-39 | Overwriting a report. | (a) refuse without `--force`; (b) overwrite | (a) | Evidence is not silently replaced (C4). Cost: one flag. |
| UD-40 | Committing results. | (a) only reports from an executed run, in `benchmarks/reports/`, with provenance and a guard test; (b) never commit; (c) hand-written tables in docs | (a) | (b) leaves the acceptance numbers unreproducible; (c) is how numbers get fabricated (C15). |
| UD-41 | CI-sized run. | (a) in the default pytest run on every platform; (b) a separate marker or job | (a) | (b) is skipped by default and rots. (a) cost: added test time on every job, measured in step 3. |
| UD-42 | Lint and type scope. | (a) ruff covers `benchmarks`, mypy stays `src` only; (b) also mypy; (c) neither | (a) | (b) would force strict typing of fault-injection code like the tests, which mypy does not cover either. The CI workflow and `docs/developer.md` add the path; local runs add `ruff check benchmarks`. |
| UD-43 | Metric names. | (a) report SCR parts, UOR input and DSER by key trust, not EOA; (b) report all four | (a) | EOA needs an external-outcome classifier that `docs/metrics.md` says does not exist. The strong DSER group is empty with the echo contract and is shown as such. |
| UD-44 | Targeting the kth call of a session. | (a) benchmark-owned wrapper with a skip count; (b) drop the variation | (a), falling back to (b) if it needs an edit under `tests/support/` | (a) duplicates a little launcher logic. (b) reduces variety, not correctness. |

UD-1 to UD-29 keep their earlier status.

## 13. Implementation sequence

Every step ends with `pytest -q -rs`, `ruff check src tests examples` (and `ruff check benchmarks` once it exists), `ruff format --check src tests examples benchmarks`, and `mypy` all green, small conventional commits on `phase-4`, a hand-off note in `/workspace/rewind-p3-notes/`, and no result claimed that was not run.

1. **Step 1 (this step): documentation only.** This specification and the test plan. No `src/` or `tests/` change, no benchmark run.
2. **Step 2: harness, scenarios, determinism.** Tests first: P4-01 to P4-07 (schedule and determinism), P4-10 to P4-13 (harness), P4-20 to P4-28 (families), P4-30 to P4-35 (measures and their self-tests), P4-73 (no re-send guard). Files: `benchmarks/__init__.py`, `benchmarks/chaos/{__init__,__main__,schedule,scenarios,runner,metrics,upstream}.py`, tests under `tests/benchmarks/`. The report writer is a stub that returns the data structure.
3. **Step 3 (done): report, CI-sized test, docs, release.** Tests first: P4-40 to P4-45 (report), P4-50 to P4-52 (CLI), P4-60 and P4-61 (CI-sized run), P4-70 to P4-72 (packaging and release guards). Files: `benchmarks/chaos/report.py`, `benchmarks/reports/README.md`, `docs/benchmark.md`, `README.md`, `CHANGELOG.md` (0.4.0), `docs/traceability.md`, `docs/developer.md`, `.github/workflows/ci.yml` (ruff path), version 0.4.0 in `pyproject.toml` and `rewind.__version__`, and `docs/PHASE_4_ACCEPTANCE.md` with the numbers of a full run that is actually executed, each labelled with OS, Python, SQLite and commit. Anything not run is written as not run.

### 13.1 Step 2 implementation notes (what the code does where the text above left room)

- Call index (UD-44): option (a) worked without editing `tests/support/`. `benchmarks/chaos/child.py` installs the launcher's own wrapper behind a gate that skips the first `skip` matching calls (it uses the launcher's `_wrap` and `_owner`; P4-10 guards the names). `skip` is a seeded parameter of `kill.CP1` to `kill.CP6` and of `io.*`; it is fixed at 0 for `kill.CP8` (one cancel) and not used by `kill.sql` (its points are statement texts).
- The benchmark upstream does not reimplement the fake: `benchmarks/chaos/upstream.py` runs `tests/support/fake_upstream.py` unchanged and taps its stdout, writing the `responded` receipt before each tool response and injecting the hostile frames. Every scenario therefore uses this upstream.
- `kill.sql` points are `contains` plus `nth` over the statements of one tool-call transaction (`schedule.SQL_POINTS`), not the launcher's `index`, which would first match a session-start transaction. The proxy writes a call to the upstream after the intent commits and before the FORWARDED mark, so points 5 to 7 leave one upstream receipt.
- `restarts` (1 or 2) is the number of restarts after the classifying restart; each must classify 0 and leave `tool_calls`, `journal_events` and `operator_resolutions` unchanged. `journal verify` runs once, last.
- Templates whose outcome is an allowed set (`kill.sql`, `malformed.*`, `io.*`) report `in_doubt_expected: null`; the allowed-set check is part of `outcome_match`. Every other template states an exact count.
- Every proxy session gets `--shutdown-grace-ms 300` so a held call is abandoned quickly. That is a proxy option, not an input to any verdict.
- `__main__.py` is a stub in step 2: `--list` and a raw run that writes the outcome data. The report, markdown, provenance and the CLI tests are step 3.

### 13.2 Step 3 implementation notes (what the code does where the text above left room)

- Report: `benchmarks/chaos/report.py` builds one data structure and renders both files from it. Additions to the shape of section 8: `provenance.commit_reason` (present only when `commit` is `null`), `violations` and `harness_errors` (instance id and first detail), `informational.latency_ms_by_family`, and `totals.dser_by_key_trust` with an `unattributed_duplicate_side_effects` count for duplicates that cannot be assigned to one trust group. The `volatile` block (pids, temporary paths) is dropped from report instances.
- Denominators (P4-R14): `intents_sent` is the number of `tools/call` requests the harness sent (one client reply entry each), `rows` the journal rows read at the end, `upstream_calls_after_fault` the receipts present before the first restart. The strong DSER group (`UPSTREAM_ISSUED_ID`, `CONTRACT_DERIVED_KEY`, `CLIENT_SUPPLIED_KEY`) is printed with its call count and `not measured`, never as zero duplicates. To group by trust after the temporary journal is gone, each instance row now carries `business_key_trust` (a read-only `SELECT` in the runner; the outcome digest values changed, determinism did not).
- `git rev-parse HEAD` and `git status --porcelain` are taken before the run starts; `dirty` is true for any change or non-ignored untracked file. `rewind journal verify` and all else are unchanged. A report is committable (`committable_problems`) only if valid, `dirty` is `false` and its commit is in the history.
- `__main__` exposes `main(argv, scenarios=...)`; the `scenarios` table is the test-only input that forces a violation or a stall (P4-51). The command recorded in provenance is `python -m benchmarks.chaos` plus the arguments, not the interpreter path.
- Existing tests: the release bump to 0.4.0 breaks two assertions in `tests/unit/test_release_docs.py` that pinned `0.3.0`. They were changed to `0.4.0` (one test renamed), and P4-14 now allows exactly that one modified file; no other existing test was edited. The plan text "new files only" is therefore amended by this note. `tests/benchmarks/test_main_stub.py` (a step 2 file) was removed because `test_cli.py` supersedes it.
- P4-70: the wheel part skips with a reason when the `build` package is missing or the wheel cannot be built offline. It was not run in the local environment (no `build`); the CI wheel smoke test is the check for it.
- P4-45 and the "numbers only from a committed report" part of P4-72 skip with a stated reason while no report is committed.
- CI: `ruff check` and `ruff format --check` in `.github/workflows/ci.yml` now include `benchmarks`; mypy stays on `src` (UD-42). The CI-sized test (`ci` set, seed 4, 12 instances) runs in the normal test job on every platform.
- Docs: Phase 3 is described as merged (pull request #5) in the README and the changelog; `docs/PHASE_3_ACCEPTANCE.md` keeps its text and gains a status note.

## Appendix A. Requirement-to-test index

The full table is in `docs/PHASE_4_TEST_PLAN.md` section 7.
