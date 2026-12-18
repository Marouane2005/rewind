# REWIND Phase 5 acceptance record

Phase 5 is operator-run verified compensation (version 0.5.0, schema version 4). This record states what was run and what was not. REWIND makes no exactly-once claim. A passing test shows the behaviour in the case it built, against a local cooperative fake upstream; it does not show that any compensation changed anything in the world, and REWIND does not try to show that (spec UD-50, test plan section 7).

## How to read this record

Results were produced on Linux only. Each local result cell starts with the platform, Python, SQLite and commit of the run and counts the pytest items whose function name carries the id (`test_p5_33_...`, or a range such as `test_p5_50_to_57_...`; parametrised items count one each). macOS (arm64 and x86_64) and the other Python versions were not run here: their cells say `see the PR's CI run` (the Phase 5 pull request). A skipped test is a skip, not a pass.

## Checks run on the final commit

Run on Linux x86_64, Python 3.13.5, SQLite 3.46.1, on commit 03cb4d9. The commit after this record changes only this file.

```
.venv/bin/python -m pytest -q -rs --junitxml=...
  1598 tests: 1592 passed, 6 skipped, 0 failed, 0 errors (junit time 575.2 s; wall time 9 min 36 s)
.venv/bin/ruff check src tests examples                 All checks passed!
.venv/bin/ruff format --check src tests examples        143 files already formatted
.venv/bin/mypy                                          Success: no issues found in 46 source files
grep -rniE (the four forbidden terms of the project instructions) src tests docs examples README.md CHANGELOG.md   no output
```

The 6 skips, with the reasons pytest printed: `test_release.py::test_p4_70_a_built_wheel_has_no_benchmark_file` (the build package is not installed; the CI wheel smoke test builds the wheel); `test_scenarios.py::test_p4_20_each_crash_point_at_the_first_and_a_later_call[1-CP8]` (CP8 cancels one call: the call index is fixed at 0 by the template); `test_scenarios.py::test_p4_23_hostile_upstream_frames[2-malformed.oversize]` (malformed.oversize has a fixed shape (two calls, then the oversize frame)); `test_durability.py::test_p2_51_fullfsync_is_on_and_the_runner_is_recorded` (fullfsync is required on macOS only); `test_durability.py::test_p2_51_report_the_fullfsync_cost_without_asserting_it` (the macOS cost of F_FULLFSYNC is measured on macOS only); `test_darwin_abi.py::test_d13_live_fstatfs_records_machine` (live Darwin fstatfs requires macOS). A skip is not a pass.

## Changes to earlier tests (P5-72)

Spec section 10 allows Phase 3 and Phase 4 tests that pin "a new journal is version 3", "migrate ends at version 3", the old guarantees block or the release version to be updated. `git diff --name-status 6395c2c -- tests` shows these earlier test files as modified (`M`); every other file under `tests/` that differs is new:

- `tests/benchmarks/test_harness.py`
- `tests/benchmarks/test_release.py`
- `tests/integration/test_frozen_phase1.py`
- `tests/integration/test_invariant_checker.py`
- `tests/integration/test_invariant_checker_v3.py`
- `tests/integration/test_journal_open.py`
- `tests/integration/test_migration.py`
- `tests/integration/test_migration_disk_full.py`
- `tests/integration/test_migration_faults.py`
- `tests/integration/test_migration_v3.py`
- `tests/integration/test_phase1_baseline.py`
- `tests/integration/test_reconcile_cli.py`
- `tests/integration/test_schema.py`
- `tests/integration/test_schema_tamper.py`
- `tests/integration/test_schema_v3.py`
- `tests/integration/test_schema_version_gate.py`
- `tests/integration/test_verify_invariants_v3.py`
- `tests/unit/test_canonical_and_split.py`
- `tests/unit/test_cli.py`
- `tests/unit/test_release_docs.py`

What changed, by kind: the expected schema version of a new or migrated journal (3 to 4) and the object inventory (21 to 25); migration tests parametrised by source version (v1, v2 and now v3); the `guarantees` dictionaries (`compensation_execution: "operator-run"`, `automatic_compensation: false`) in `test_journal_open.py`, `test_phase1_baseline.py` and `test_reconcile_cli.py` (P3-48 now compares the guarantees separately; P3-49 and P3-45 values); `CHECKED` in `test_verify_invariants_v3.py` (compensation rows are judged by I17 and later, only I1 to I16 must stay silent); the frozen-schema references; the release version (0.4.0 to 0.5.0) in `tests/unit/test_release_docs.py` and P4-71 of `tests/benchmarks/test_release.py`; the real disk-full test gained a v3 source (P5-15); P4-14 in `tests/benchmarks/test_harness.py` compares fixed commits and needed no change of intent.

**The Phase 3 and Phase 4 versions run against this tree.** In a shared local clone of this branch at `a5b1a2a` with `tests/` replaced by the `6395c2c` (Phase 4 merge) version, the 20 earlier test files listed above were run with this branch's `src` (Linux, Python 3.13.5, SQLite 3.46.1): 602 items, 417 passed, 1 skipped (the `build` package), 184 failed. Every failure was grouped by its assertion message, and each group is one of the changes of spec section 10:

| Failures | What the Phase 4 version asserted | Spec section 10 row |
| --- | --- | --- |
| 136 | `migrate` ends at `schema_version: 3`, "already at schema version 3", and the v3 statement and inventory counts of a migrated journal (P2 and P3 migration and fault-injection tests, P2-63, P2-70, P3-08, P3-11) | `migrate` reaches v4 |
| 19 | a new journal is version 3 with 21 objects (9 tables, 8 triggers, 4 indexes), including the `I10` planted version `3` and the CLI's `explicit_objects: 21` | new journals are schema version 4 |
| 15 | a version 4 journal is refused as unsupported (P3-05, P3-06), a concurrent migration compared with a v3 reference (P2-45), and a Phase 1 build's exact refusal text for the newer journal (it still refuses, with "schema object inventory does not match") | new journals are v4; older builds refuse it |
| 8 | the `guarantees` block with `compensation_execution: false` and without `automatic_compensation`; `report schema` differing from Phase 2 only in the version (P3-45, P3-48) | the guarantees block (P5-R17) |
| 3 | version 0.4.0 (P4-71 and the two Phase 2 and P3-70 guards) | release version (step 4) |
| 2 | `verify` declares only I1 to I16 and does not judge compensation rows | `verify` prints I17 to I24 for v4 |
| 1 | P4-14 diffed the Phase 3 baseline against the working tree (now compares the two fixed commits of Phase 4) | release version and the new source files of this phase |

After the updates listed above, the current versions of all these files pass in the full run.

## Review of the phase diff

One code review was run on `git diff origin/main...HEAD` at the end of step 4. It reported ten findings; each was checked against the code, and each was fixed with a test that failed before the fix (`git log` shows the `fix:` commits after the review):

| Finding | Fix | Tests |
| --- | --- | --- |
| A JSON-RPC error filed under `result` in the source passes the hash check (the proxy hashes both kinds the same way), so a failed call could be planned | `plan`/`run` refuse an error-shaped `result` and a result with `isError: true` | P5-25 |
| A reply nested too deeply to decode crashed `run` with a traceback after the intent | treated as a malformed reply: `COMPENSATION_IN_DOUBT`, exit 1; a refusal during the handshake | P5-36 (`deep` mode of the fake upstream) |
| A source file nested a few hundred levels crashed `plan`/`run` | iterative depth check, one `rewind:` line | P5-25 |
| A request larger than `--max-frame-bytes` was marked in doubt although never sent | refused before the intent, exit 2 | P5-38 |
| `journal resolve` counted compensation resolutions as call resolutions | counts only `compensation_id IS NULL` | P5-29 |
| `resolve --contract` accepted any contract to unlock a partial decision | the block hash must equal the plan's | P5-41 |
| `invariants.checked` listed I17 to I24 for journals where they do not run | listed only from version 4 | P5-50 to P5-57 |
| I22 did not look at evidence; I23 did not check that a resolution follows an in-doubt event | both checks added, in `verify` and in the test-side checker | P5-55, P5-56, P5-58 |
| Totals silently left out the targets of unresolved monetary compensations | shown apart as `unresolved_target_minor` / `unresolved_compensations` | P5-44 |
| The release-guard test file had not been committed | committed | P5-70 to P5-72 |

## Not run

- macOS arm64 and macOS x86_64: not run here. See the PR's CI run. Linux-only tests (P5-07 second part, P5-15, and the P5-33 flush-order tracer) skip on macOS with a stated reason; those are skips, not passes. The test plan marks P5-39 Linux-only, but its kill-point tests carry no platform skip and are expected to run on macOS too; that is unverified until the PR's CI run.
- Python 3.11 and 3.12: not run here (the local virtual environment is Python 3.13.5). See the PR's CI run.
- The wheel smoke test and the wheel build part of P4-70: not run here (the `build` package is not installed). See the PR's CI run.
- A real upstream: not run. Every test upstream is the local cooperative fake (`tests/support/fake_upstream.py`).
- Real disk-full during a compensation command: not run; only the migration is tested with a real full disk (P5-15). Errors inside compensation transactions are injected (P5-14, P5-43).
- Power-loss injection: not run, and not part of this phase.
- The chaos benchmark gained no compensation scenario (spec section 10); a full benchmark run was not repeated for this phase.

## Requirements

| Requirement | Subject | Tests | Status |
| --- | --- | --- | --- |
| P5-R1 | Nothing runs by itself | P5-30, P5-49 | pass on Linux (5 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R2 | Optional `compensation` block on a tool | P5-20, P5-21 | pass on Linux (33 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R3 | Mapping is evaluated by a pure function | P5-22, P5-23 | pass on Linux (15 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R4 | Schema v4 differs from v3 only where the spec says | P5-01 to P5-05, P5-08, P5-09, P5-72 | pass on Linux (15 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R5 | Version gate | P5-06, P5-07 | pass on Linux (37 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R6 | Migration reuses the Phase 2/3 machinery | P5-10 to P5-16, P5-70, P5-72 | pass on Linux (67 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R7 | Eligible calls | P5-24, P5-60 | pass on Linux (13 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R8 | Source data is operator-supplied and checked against the journal | P5-25 | pass on Linux (7 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R9 | `plan` is one fenced transaction | P5-26, P5-31, P5-32 | pass on Linux (13 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R10 | `run` is write-ahead, once, and explicit | P5-28, P5-33, P5-37 to P5-39 | pass on Linux (32 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R11 | Unobserved means in doubt | P5-36 | pass on Linux (5 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R12 | Restart classification of compensations | P5-29, P5-39, P5-45, P5-61 | pass on Linux (18 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R13 | The outcome write | P5-27, P5-28, P5-34, P5-35 | pass on Linux (20 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R14 | Operator resolution of a compensation (`rewind compensation resolve`) | P5-40, P5-41 | pass on Linux (9 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R15 | Supplemental compensation (`rewind compensation supplement`) | P5-42, P5-43 | pass on Linux (6 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R16 | Compensation list and report | P5-44, P5-45, P5-49 | pass on Linux (9 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R17 | Existing reports and the guarantees block | P5-48 | pass on Linux (2 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R18 | Commands share one preamble | P5-31, P5-47 | pass on Linux (3 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R19 | Output safety | P5-46 | pass on Linux (5 passed, 0 skipped); macOS: see the PR's CI run |
| P5-R20 | Verify invariants | P5-16, P5-50 to P5-58 | pass on Linux (90 passed, 0 skipped); macOS: see the PR's CI run |

## Decisions

UD-45 to UD-54 are in `docs/PHASE_5_SPEC.md` section 13. Each is Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review. The owner has not reviewed any individual item. UD-24 and UD-25 (Phase 3) are used as before.

| Decision | Adopted option |
| --- | --- |
| UD-45 | (b) additive schema v4: `compensation_events` plus a set-once snapshot trigger |
| UD-46 | (a) explicit operator `plan` and `run` only |
| UD-47 | (a) optional `compensation` block in the same contract, contract version 1, no chains |
| UD-48 | (b) partial non-monetary as a derived status, only where the contract declares `partial_rule` |
| UD-49 | (a) each argument is exactly one of `path`, `const`, `logic` |
| UD-50 | (a) outcome from contract rules over the observed `result`, else `IN_DOUBT` |
| UD-51 | (a) operator `--source FILE`, hash-checked against the journal |
| UD-52 | (a) four `COMP_*` decisions, enforced by the write path and `verify` |
| UD-53 | (a) `compensation supplement` writes an adjustment and a `COMPENSATION_ADJUSTED` event |
| UD-54 | the `run` exit code table of spec section 6 |

Syntax the spec left open and step 3 chose (now written in spec section 6): `plan CALL_ID --db --tx --contract --source [--attest-output] [--format text|json]`; an optional `resolve --contract` used only to learn whether `partial_rule` is declared.

## Test results

One row per test id of `docs/PHASE_5_TEST_PLAN.md`.

| ID | Procedure | Linux (local) | macOS and other Python versions |
| --- | --- | --- | --- |
| P5-01 | `rewind journal init` on a new path. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-02 | Compare `schema.sql` (v4) with the frozen `schema_v3.sql`, and `schema_v3.sql` with the v3 text at `6395c2c`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-03 | `UPDATE` and `DELETE` on `compensation_events`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-04 | Repeat the spec section 1.4 probe on the v3 text; then on v4. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-05 | Set-once edge cases on v4. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-06 | compensation`. Then `verify` and `report schema` on each. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (36 passed, 0 skipped, 0 failed of 36) | see the PR's CI run |
| P5-07 | A "version 5" journal built in test code; every command and `migrate`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run (Linux-only parts are skipped on macOS; a skip is not a pass) |
| P5-08 | Tamper each new object in a v4 journal (drop the table, change a CHECK, drop one trigger, restore the v3 snapshot trigger, rename the index). | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (6 passed, 0 skipped, 0 failed of 6) | see the PR's CI run |
| P5-09 | `compensation_calls`, `compensation_adjustments`, `operator_resolutions`, `tool_calls`, `journal_events` DDL in v4. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-10 | `migrate` on the H11 v3 fixture. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-11 | `migrate` on the H9 v2 fixture and on the H5 v1 fixture. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P5-12 | Compare the journals migrated in P5-10 and P5-11 with a fresh v4 journal. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P5-13 | `migrate` with a file, a directory and a dangling link at the backup name. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P5-14 | For every statement index k of the v3 to v4 transaction, and of the combined v2 to v4 and v1 to v4 transactions: H1 **raise** `OperationalError`, **raise** a constrain... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (39 passed, 0 skipped, 0 failed of 39) | see the PR's CI run |
| P5-15 | Real disk full during the backup and during the transaction (as P3-12). | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (6 passed, 0 skipped, 0 failed of 6) | see the PR's CI run (Linux-only parts are skipped on macOS; a skip is not a pass) |
| P5-16 | A v3 fixture whose `compensation_*` and `operator_resolutions` tables hold rows inserted by direct SQL; migrate; `verify`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-20 | Load every contract in `examples/` and `tests` fixtures, and a golden set from Phase 1 to 4, with the new loader. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-21 | output`, wildcard, logic over the limits, `partial_rule` with `monetary`, bad currency, exponent 19, `reversed_amount_path` under `$.input`, unknown key, non-string ty... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (31 passed, 0 skipped, 0 failed of 31) | see the PR's CI run |
| P5-22 | `derive_compensation_request` on H13 for `path`, `const`, `logic`, nested values, missing path, `null`. Run it twice, in two processes, with `PYTHONHASHSEED` differing. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (13 passed, 0 skipped, 0 failed of 13) | see the PR's CI run |
| P5-23 | Derived arguments that fail the compensating tool's `input_schema` or `rules`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-24 | The eligibility matrix of H12. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (12 passed, 0 skipped, 0 failed of 12) | see the PR's CI run |
| P5-25 | Source file checks: input hash mismatch, result hash mismatch, error source, missing result for a `RESPONSE_OBSERVED` call, result for an `IN_DOUBT` call without `--at... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (7 passed, 0 skipped, 0 failed of 7) | see the PR's CI run |
| P5-26 | `plan` library call on an eligible call, monetary and non-monetary; then each refusal: earlier compensation `PLANNED(dispatched)`, `IN_DOUBT`, `COMPLETE`, `PARTIAL`; f... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (10 passed, 0 skipped, 0 failed of 10) | see the PR's CI run |
| P5-27 | `classify_response` over the table in spec section 4, for both modes, including `isError`, a float amount, a negative one, an amount above target, a missing path, `par... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P5-28 | Library: intent transaction, then outcome write for `COMPLETE`, `PARTIAL`, `FAILED` (monetary and non-monetary). | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (8 passed, 0 skipped, 0 failed of 8) | see the PR's CI run |
| P5-29 | Rows `PLANNED` with `dispatch_recorded` 1 and rows with 0, left by a previous lease holder; call `classify`. Also run it at the start of `run` and `resolve`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P5-30 | Run `proxy` sessions with compensation contracts (calls that succeed, fail, and end `IN_DOUBT`), a restart, `plan`, `list`, `resolve`, `supplement` and `report compens... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-31 | `rewind compensation plan` CLI, non-monetary and monetary, text and JSON. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-32 | The refusals of P5-24 to P5-26 through the CLI. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-33 | `run` against the fake upstream, non-monetary success. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run (Linux-only parts are skipped on macOS; a skip is not a pass) |
| P5-34 | `run`, monetary: reported amount equal to target, below target, zero, above target, float. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (6 passed, 0 skipped, 0 failed of 6) | see the PR's CI run |
| P5-35 | `run` with a JSON-RPC error reply, with `isError: true`, and with a `result` the `success_rule` rejects. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-36 | `run` where the reply never comes (timeout), the upstream exits mid-call, a malformed frame arrives, and a reply arrives after the timeout. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P5-37 | `run` a second time on a dispatched row (each of `IN_DOUBT`, `COMPLETE`, `PARTIAL`, `FAILED`); `run` of an undispatched row whose call has another live compensation; `... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P5-38 | `run` where the upstream fails the handshake, discovery lacks the compensating tool, or `--timeout-ms` is out of range. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (6 passed, 0 skipped, 0 failed of 6) | see the PR's CI run |
| P5-39 | Kill points KP1 to KP6 (H1 **kill**) around a `run`, then restart classification via `run` of another plan and via `proxy`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (13 passed, 0 skipped, 0 failed of 13) | see the PR's CI run |
| P5-40 | `resolve` on an `IN_DOUBT` row for each decision, with `EXTERNALLY_RECONCILED` and `RESPONSE_CONFIRMED`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P5-41 | `resolve` refusals and the partial non-monetary path. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P5-42 | `supplement` on a `PARTIAL` monetary row whose snapshot is target 1000, reversed 400 (a `PARTIAL` row cannot start at reversed 0): 200, then 300, then the last 100. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-43 | `supplement` refusals and KP7. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P5-44 | `compensation list` and `report compensation`, text, markdown, JSON, with rows in every effective status; `--call` and `--tx` filters. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P5-45 | A dead run's leftover (dispatched, no outcome) seen by `list` before and after classification. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-46 | Text and markdown escape control characters, ` | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P5-47 | A running `proxy` (or another command) holds the journal; run each compensation command. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-48 | `report schema` and `report reconciliation` after the change; `journal in-doubt` unchanged. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P5-49 | Search every command's output and the docs for the denial text. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P5-50 | I17: rows with no `PLANNED` first event, or whose call was ineligible at plan time (direct SQL). | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (9 passed, 0 skipped, 0 failed of 9) | see the PR's CI run |
| P5-51 | I18: gaps, an event after a terminal outcome, `RESOLVED` without an in-doubt event, `ADJUSTED` on a non-partial row. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (9 passed, 0 skipped, 0 failed of 9) | see the PR's CI run |
| P5-52 | I19: `dispatch_recorded` without an intent event, an intent after `FORWARDED`, two intents. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (9 passed, 0 skipped, 0 failed of 9) | see the PR's CI run |
| P5-53 | I20: terminal state without evidence, without `resolved_at`, evidence kind that differs from the event, `IN_DOUBT` with `resolved_at`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (9 passed, 0 skipped, 0 failed of 9) | see the PR's CI run |
| P5-54 | I21: snapshot sums, target different from the plan event, currency different, non-monetary row with a snapshot. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (9 passed, 0 skipped, 0 failed of 9) | see the PR's CI run |
| P5-55 | I22: an adjustment without its event (and the reverse), a cumulative over target, an adjustment on a non-`PARTIAL` parent. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (11 passed, 0 skipped, 0 failed of 11) | see the PR's CI run |
| P5-56 | I23: a compensation resolution row without its event, a Phase 3 decision on a compensation row, evidence rule broken, resolution on a terminal row. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (11 passed, 0 skipped, 0 failed of 11) | see the PR's CI run |
| P5-57 | I24: two live compensations of one call. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (10 passed, 0 skipped, 0 failed of 10) | see the PR's CI run |
| P5-58 | Checker self-test: every valid-state test of this phase leaves I17 to I24 clean; each tamper above is caught by the test-side checker too; the Phase 3 checks I13 to I1... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (11 passed, 0 skipped, 0 failed of 11) | see the PR's CI run |
| P5-60 | Resolve a call `CONFIRMED_APPLIED`, plan, then supersede the call with `CONFIRMED_NOT_APPLIED`. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-61 | `rewind proxy` starts on a journal holding a dispatched `PLANNED` compensation. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P5-70 | Release guards: version 0.5.0 in `pyproject.toml`, `rewind.__version__` and the description; `docs/PHASE_5_ACCEPTANCE.md` has one row for every P5 id in this plan; REA... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (8 passed, 0 skipped, 0 failed of 8) | see the PR's CI run |
| P5-71 | Banned-term grep over `src tests docs examples README.md CHANGELOG.md`; every UD row of spec section 13 carries the adopted status text; no doc says the owner reviewed... | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P5-72 | The Phase 3 and Phase 4 test files run against the Phase 5 tree. | Linux, Python 3.13.5, SQLite 3.46.1, commit 03cb4d9: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
