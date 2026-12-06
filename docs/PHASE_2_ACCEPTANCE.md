# Phase 2 acceptance record

Scope: the durable journal (schema v2, version gate, migration, restart classification, durability settings, corruption handling). Source documents: `docs/PHASE_2_SPEC.md` and `docs/PHASE_2_TEST_PLAN.md`. Every decision UD-1 to UD-22 is owner-approved as recommended (UD-10 to UD-16 and UD-18 to UD-22 by owner instruction 2026-12-05). REWIND makes no exactly-once claim. An uncertain side effect stays `IN_DOUBT`. This phase does not re-send, retry or resolve anything.

## How to read this record

This record was written on Linux from a local run, before the merge. The CI results were added afterwards from GitHub Actions run 47568194616 on `main` at 540d05b (the Phase 2 squash merge, PR #4, 2026-12-05): all 7 jobs succeeded (note 8). The only CI data recorded here are the per-job pytest totals and the skip lists. A test is called a pass on a CI job when that job reports no failure and the test is not in its skip list. A skipped test is not a pass. P2-54 was not run anywhere.

| Item | Result |
| --- | --- |
| Host | Linux x86_64, Python 3.12, SQLite 3.46.1 |
| Full suite | 626 passed, 3 skipped, about 80 seconds (629 collected; `origin/main` has 295) |
| `origin/main` (Phase 1), its own tests on its own code | 294 passed, 1 skipped (live Darwin `fstatfs`) |
| Phase 1 test files run unmodified against this tree | 292 passed, 1 skipped, 2 failed (note 1) |
| `ruff check`, `ruff format --check`, `mypy` | pass on the final commit |
| Final diff review against `origin/main` | One review of the whole branch diff (bugs and project rules): no findings |
| CI, [run 47568194616](https://github.com/Marouane2005/rewind/actions/runs/47568194616) on `main` at 540d05b | All 7 jobs succeeded. Linux py3.11: 627 passed, 3 skipped. Linux py3.12: 627 passed, 3 skipped. Linux py3.13: 627 passed, 3 skipped. macOS arm64 (py3.12): 616 passed, 14 skipped. macOS x86_64 (py3.12): 616 passed, 14 skipped. Lint and types: success. Wheel build and smoke test: success. The local run counted 626 passed; the one-test difference was not investigated |
| Tests that skip on Linux | 3. P2-51 (two tests, Darwin only) and the Phase 1 live Darwin `fstatfs` test. They are skipped by design and are not passes |

## Acceptance gate (test plan section 6)

| # | Gate | Status |
| --- | --- | --- |
| 1 | Every test in sections 5.1 to 5.7 passes on each listed platform with no unexplained skip | Linux, py3.12: yes, except P2-54 (optional, not run). CI jobs (run 47568194616): all succeeded. The macOS skips are the 14 Linux-only tests in note 8, so they are not macOS passes |
| 2 | The Phase 1 suite passes unchanged (P2-07) | Not exactly. Two Phase 1 assertions had to change (note 1) |
| 3 | `ruff check` and `ruff format --check` pass | Yes, locally |
| 4 | P2-54 run and reported, or reported as not run | Reported as **not run** (UD-16) |
| 5 | This record lists every requirement with tests and status, and every decision | Yes, below |

## Tests

One row per test in the plan. "Where" gives the file and the number of collected test cases that name the ID in their name or docstring. A row marked `pass` means those cases passed in the full local run.

| ID | What it checks | Where | Platforms (plan) | Linux, py3.12, this tree (local) | CI: Linux py3.11 / py3.13, macOS arm64 / x86_64 (run 47568194616) |
| --- | --- | --- | --- | --- | --- |
| P2-01 | rewind journal init on a new path | `integration/test_schema_version_gate.py` (1) | All | pass | pass in CI (note 8) |
| P2-02 | Reopen a v2 journal three times with rewind journal verify | `integration/test_schema_version_gate.py` (1) | All | pass | pass in CI (note 8) |
| P2-03 | One proxy session, H2 reply-immediately, three tools/call, clean EOF | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-04 | Clean session with no pending calls; start a second session | `integration/test_restart_classification.py` (1)<br>`integration/test_restart_cli.py` (1) | All | pass | pass in CI (note 8) |
| P2-05 | Open a journal and read effective PRAGMAs through the journal connection | `integration/test_durability.py` (2) | All (fullfsync case MA, MI) | pass (Linux asserts fullfsync is 0) | pass in CI (note 8) |
| P2-06 | rewind report schema --format json on the runner's default filesystem, and on tmpfs with... | `integration/test_durability.py` (3) | All (tmpfs case L) | pass (includes the tmpfs case) | pass on all four jobs; the tmpfs case is skipped on macOS (Linux only) |
| P2-07 | Run the complete Phase 1 suite unmodified against the Phase 2 code | the unmodified Phase 1 test files (note 1); guards: `integration/test_phase1_baseline.py`, `integration/test_frozen_phase1.py` | All | see note 1 | pass; on macOS the three frozen-build tests (P2-69) and one tmpfs baseline test are skipped (Linux only) |
| P2-08 | For each invariant I1–I10, build a journal with exactly one violation of it (raw SQL with... | `integration/test_invariant_checker.py` (13) | All | pass | pass in CI (note 8) |
| P2-10 | H1 kills at CP1 | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-11 | H1 kills at CP2 | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-12 | H1 kills at CP3 | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-13 | H2 never replies; H1 kills at CP4 | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-14 | H1 kills at CP5 | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-15 | H1 kills at CP6 | `subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-16 | Client sends notifications/cancelled for a forwarded call; H1 kills after CANCEL_REQUESTED... | `integration/test_restart_classification.py` (1)<br>`subprocess/test_crash_recovery.py` (1) | All | pass | pass in CI (note 8) |
| P2-17 | Prepare rows left by CP2, CP4, and CP8 (unrestarted) | `integration/test_restart_classification.py` (1)<br>`subprocess/test_crash_classification.py` (1) | All | pass | pass in CI (note 8) |
| P2-18 | Start from a fixture holding the killed (unrestarted) CP4 and CP8 rows from P2-13 and... | `integration/test_restart_classification.py` (1)<br>`subprocess/test_crash_classification.py` (1) | All | pass | pass in CI (note 8) |
| P2-19 | H1 kills inside the adoption transaction (after the epoch UPDATE, before COMMIT) | `integration/test_crash_adoption_bootstrap.py` (2) | All | pass | pass in CI (note 8) |
| P2-20 | H1 kills inside the bootstrap transaction of a new journal at three statement indexes... | `integration/test_crash_adoption_bootstrap.py` (3) | All | pass | pass in CI (note 8) |
| P2-21 | After any of P2-11 to P2-16, start a new proxy with a fresh H2 receipt log; the client... | `integration/test_restart_cli.py` (1) | All | pass | pass in CI (note 8) |
| P2-22 | Stream of 20 tools/call with H2 replying after a release file | `subprocess/test_crash_recovery.py` (4) | All | pass | pass in CI (note 8) |
| P2-30 | In a cleanly closed v2 journal, set the page-type byte of the tool_calls root page to an... | `integration/test_corruption.py` (4) | All | pass | pass in CI (note 8) |
| P2-31 | Replace the database with 64 KiB of fixed-seed random bytes | `integration/test_corruption.py` (2) | All | pass | pass in CI (note 8) |
| P2-32 | Corrupt a cell in a leaf page of journal_events that schema verification does not read;... | `integration/test_corruption.py` (4) | All | pass | pass in CI (note 8) |
| P2-33 | Run a session with 10 completed calls; SIGKILL the proxy so <db>-wal remains | `subprocess/test_wal_recovery.py` (6) | All | pass | pass in CI (note 8) |
| P2-34 | As P2-33, but flip one byte in the payload of the last commit frame instead of truncating | `subprocess/test_wal_recovery.py` (2) | All | pass | pass in CI (note 8) |
| P2-35 | After P2-33's kill, delete the main database file and keep <db>-wal | `integration/test_corruption.py` (4)<br>`subprocess/test_wal_recovery.py` (2) | All | pass | pass in CI (note 8) |
| P2-36 | Run the Phase 1 D7 tamper cases (missing tables, triggers, altered CHECK/DEFAULT/UNIQUE/FK,... | `integration/test_schema_tamper.py` (10) | All | pass | pass in CI (note 8) |
| P2-37 | Journals with one data-invariant violation each (state disagrees with last event; seq gap;... | `integration/test_verify_invariants.py` (3) | All | pass | pass in CI (note 8) |
| P2-40 | Proxy A running on the journal; start proxy B on the same journal | `subprocess/test_crash_classification.py` (1) | All | pass | pass in CI (note 8) |
| P2-41 | While A runs: rewind journal verify and rewind journal migrate | `integration/test_migration.py` (1) | All | pass | pass in CI (note 8) |
| P2-42 | A with H2 in ignore-EOF mode and a pending call; SIGKILL A only (not its upstream) | `subprocess/test_crash_classification.py` (1) | All | pass | pass in CI (note 8) |
| P2-43 | In-process, through the Journal API: open a journal with orphan rows, then change... | `integration/test_restart_classification.py` (1) | All | pass | pass in CI (note 8) |
| P2-44 | In-process: after adoption, unlink and recreate <db>.lock, then call classification | `integration/test_restart_classification.py` (1) | All | pass | pass in CI (note 8) |
| P2-45 | Start two rewind journal migrate processes on the same v1 fixture, synchronized by a... | `integration/test_migration.py` (1) | All | pass | pass in CI (note 8) |
| P2-46 | rewind proxy through H1 on a journal with orphan rows, with a **tamper** action at the... | `integration/test_restart_cli.py` (1) | All | pass | pass in CI (note 8) |
| P2-50 | Under H6, run a session with 5 tools/call (H2 reply-immediately) | `subprocess/test_fsync_order.py` (1) | L | pass (LD_PRELOAD tracer, note 2) | Linux py3.11 and py3.13: pass (the test is not in their skip lists). macOS: skipped by design (Linux only) |
| P2-51 | On Darwin, read back PRAGMA fullfsync on the journal connection; record... | `integration/test_durability.py` (2) | MA, MI | skipped by design (macOS only) | macOS arm64 and x86_64: both tests ran and passed (neither is in their skip lists). Linux py3.11 and py3.13: skipped, as on py3.12. The measured cost is not recorded in the CI evidence |
| P2-52 | In-process: connect through a wrapper that makes the read-back of synchronous return 1; on... | `integration/test_durability.py` (3) | All (fullfsync case MA, MI) | pass (Linux asserts fullfsync is 0) | pass in CI (note 8) |
| P2-53 | Covered by P2-06 tmpfs case; listed so the requirement has its own entry | `integration/test_durability.py` (1) | L | pass | Linux py3.11 and py3.13: pass. macOS: skipped by design (Linux only) |
| P2-54 | Optional manual power-loss harness | none | Manual | not run (optional, UD-16) | not run |
| P2-60 | Step 1: rewind journal migrate on the fixture | `integration/test_migration.py` (1) | All | pass | pass in CI (note 8) |
| P2-61 | rewind proxy on the fixture | `integration/test_schema_version_gate.py` (2) | All | pass | pass in CI (note 8) |
| P2-62 | Build a "version 3" journal in test code (v2 with schema_meta rebuilt to CHECK... | `integration/test_schema_version_gate.py` (4) | All | pass | pass in CI (note 8) |
| P2-63 | Compare the journal migrated in P2-60 step 1 with a freshly bootstrapped v2 journal | `integration/test_migration.py` (1) | All | pass | pass in CI (note 8) |
| P2-64 | For every statement index k of the migration transaction (0..n, plus "after the last... | `integration/test_migration_faults.py` (17) | All | pass | pass in CI (note 8) |
| P2-65 | H1 **kill** at each point of P2-64 and at each backup step (after temporary file creation,... | `integration/test_migration_faults.py` (21) | All | pass | pass in CI (note 8) |
| P2-66 | Real disk full in the migration transaction: inside an unprivileged user and mount... | `integration/test_migration_disk_full.py` (1) | L | pass | Linux py3.11 and py3.13: pass. macOS: skipped by design (needs Linux namespaces) |
| P2-67 | Apply each D7 tamper case to a fixture copy; migrate | `integration/test_schema_tamper.py` (11) | All | pass | pass in CI (note 8) |
| P2-68 | Case A: migrate a fixture | `integration/test_migration.py` (4) | All (H6 part L) | pass (order checked per function, note 3) | pass in CI (note 8) |
| P2-69 | Install the Phase 1 build from 8a80384 in a separate virtual environment; run its rewind... | `integration/test_frozen_phase1.py` (3) | L | pass | Linux py3.11 and py3.13: pass. macOS: skipped by design (Linux only) |
| P2-70 | rewind journal migrate on a v2 journal | `integration/test_migration.py` (1) | All | pass | pass in CI (note 8) |
| P2-71 | After P2-60, open normally and insert a journal_events row referencing a non-existent call... | `integration/test_migration.py` (1) | All | pass | pass in CI (note 8) |
| P2-72 | Three cases at each statement index of P2-64: (a) H1 **raise** sqlite3.OperationalError... | `integration/test_migration_faults.py` (39)<br>`unit/test_sqlerrors.py` (5) | All | pass | pass in CI (note 8) |
| P2-73 | At three statement indexes, H1 **raise** sqlite3.DatabaseError with sqlite_errorcode = 11,... | `integration/test_migration_faults.py` (3)<br>`unit/test_sqlerrors.py` (2) | All | pass | pass in CI (note 8) |
| P2-74 | Real disk full during the backup: tmpfs (as P2-66) sized S + B/2 | `integration/test_migration_disk_full.py` (1)<br>`unit/test_sqlerrors.py` (5) | L | pass | Linux py3.11 and py3.13: pass. macOS: the disk-full case is skipped by design; the unit cases ran |
| P2-75 | On a fixture: rewind journal verify, then rewind report schema --format json | `integration/test_schema_version_gate.py` (1) | All | pass | pass in CI (note 8) |
| P2-80 | In-process table test of the classification function with constructed exceptions: every... | `unit/test_sqlerrors.py` (32) | All | pass | pass in CI (note 8) |
| P2-81 | rewind journal verify through H1 with **raise** sqlite3.OperationalError (sqlite_errorcode... | `integration/test_error_classification_cli.py` (2)<br>`integration/test_restart_cli.py` (1) | All | pass | pass in CI (note 8) |
| P2-82 | Hold a write transaction (BEGIN IMMEDIATE) on the journal from a raw sqlite3 connection in... | `integration/test_error_classification_cli.py` (1) | All | pass | pass in CI (note 8) |
| P2-83 | rewind journal verify through H1 inside adoption: Case A **raise**... | `integration/test_error_classification_cli.py` (2) | All | pass | pass in CI (note 8) |
| P2-84 | As P2-83 with sqlite_errorcode = 19 and sqlite_errorname = "SQLITE_CONSTRAINT" (plus a... | `integration/test_error_classification_cli.py` (2) | All | pass | pass in CI (note 8) |

### Notes

1. **P2-07, Phase 1 suite unchanged.** The Phase 1 test files from `origin/main` were run unmodified against this tree: 292 passed, 1 skipped (live Darwin `fstatfs`), 2 failed. Both failures are in `tests/integration/test_schema.py` (`test_pragmas_and_inventory` and `test_d9_atomic_bootstrap`). They assert that a freshly created journal is at schema version 1. P2-R5 requires version 2, so the two assertions were changed to 2 in this tree. That is a rewrite of Phase 1 tests, which the plan's wording ("not rewritten") did not intend. The plan's alternative, running them against the version 1 reference, does not apply to a test that creates a new journal. The `SQLITE_CANTOPEN` case in `tests/integration/test_journal_open.py` was also made stricter (it now expects `JournalOperationalError`). The unmodified version still passes, so that edit was not required. `tests/support/fake_upstream.py` and `tests/support/proc.py` gained helpers. Phase 1 behaviour that Phase 2 must keep is also pinned by `tests/integration/test_phase1_baseline.py`.
2. **P2-50 uses a substitute tracer.** The plan names `strace` (H6). It is not installed here. `tests/support/syscall_trace.py` builds a small `LD_PRELOAD` library that logs `write`, `pwrite`, `fsync` and `fdatasync` for the proxy process. The test checks, for five calls, that the WAL is flushed after its last write and before the request is written to the upstream pipe, and that the WAL writes made after forwarding are flushed before the result is written to stdout. A negative check on a stripped trace confirms the assertion can fail. It observes the order in which libc calls are issued. It does not observe the kernel or the device. The test is skipped without Linux and a C compiler. It is not wired into a macOS job, as the plan says (L only). On the CI Linux jobs the test is not in the skip list, so a C compiler was present and it ran.
3. **P2-68 order.** The order flush, link, unlink and directory flush is checked by logging at function level (`_flush_file`, `_publish`, `_finish_publish`). The plan's system-call trace of the backup (H6 part) was not done. Mode `0600`, verification, symbolic-link, existing-file and mismatch cases are checked as planned.
4. **P2-17 and P2-18** use real killed sessions for the CP4 and CP8 shapes. The CP2 shape (`INTENT_RECORDED`) is added through the Journal API, because one process can only be killed once. The row is still left by a previous lease holder.
5. **P2-22** starts the upstream with its release file present, so replies race the kill. The assertions are invariants (I1 to I12, unique ids, states only `IN_DOUBT` or `RESPONSE_OBSERVED`), not fixed counts.
6. **P2-05, P2-52, P2-51 on macOS.** On Linux the tests assert `fullfsync` is 0. The Darwin branch (it must read back 1) and the cost report run only on the macOS jobs. In run 47568194616 neither macOS job lists them among its skips, and both jobs passed. The measured cost is printed by the test and is not recorded in the CI evidence kept with this record, so no figure is given here. The cost is reported, never asserted.
7. **Flaky candidate.** One full run during Phase 4 failed once at `test_crash_point_then_restart[P2-12-CP3]`. The traceback was not captured and it did not recur in more than 30 reruns and 9 full runs. The cause is unconfirmed. If it recurs, capture the traceback first and look at tight timeouts in the handshake helper.
8. **CI evidence (run 47568194616, `main` at 540d05b).** Jobs: Linux py3.11, py3.12 and py3.13 (627 passed, 3 skipped each); macOS arm64 and macOS x86_64 on py3.12 (616 passed, 14 skipped each); lint and types; wheel build and smoke test. All succeeded. Skipped on every Linux job (3): `test_durability.py` fullfsync and fullfsync-cost tests (macOS only) and the live Darwin `fstatfs` test in `test_darwin_abi.py`. Skipped on both macOS jobs (14, all Linux-only by design): the tmpfs case of P2-06/P2-53, the three UD-17 tests of P2-69, six tests in `test_linux_fs.py` (Linux mount and `O_PATH` checks), the two disk-full tests of P2-66/P2-74, the tmpfs CLI test in `test_phase1_baseline.py`, and P2-50. These are skips, not passes. Per-test CI results other than the skip lists were not retrieved. Python 3.11 and 3.13 ran on Linux only; macOS ran on 3.12 only.

## Requirements

| Requirement | Tests (test plan section 8) | Linux, py3.12, this tree |
| --- | --- | --- |
| P2-R1 | P2-36, P2-62 | pass |
| P2-R2 | P2-02, P2-36, P2-63, P2-75 | pass |
| P2-R3 | P2-62 | pass |
| P2-R4 | P2-61, P2-65, P2-75 | pass |
| P2-R5 | P2-01, P2-20 | pass |
| P2-R6 | P2-45, P2-60, P2-70 | pass |
| P2-R7 | P2-67 | pass |
| P2-R8 | P2-64, P2-72 (statement-level injection relies on individual execution) | pass |
| P2-R9 | P2-60, P2-63, P2-64, P2-72 | pass |
| P2-R10 | P2-64, P2-65, P2-66, P2-72, P2-73 | pass |
| P2-R11 | P2-45, P2-60 | pass |
| P2-R12 | P2-71 | pass |
| P2-R13 | P2-69, P2-70 | pass |
| P2-R14 | P2-60, P2-65, P2-68, P2-74 | pass (flush order checked per function, not per system call) |
| P2-R15, P2-R16 | P2-10 to P2-16, P2-42 | pass |
| P2-R17 | P2-04, P2-15 | pass |
| P2-R18 | P2-21 | pass |
| P2-R19 | P2-17, P2-18 | pass |
| P2-R20 | P2-43, P2-44, P2-46 | pass |
| P2-R21 | P2-04, P2-18 | pass |
| P2-R22 | P2-05, P2-50, P2-52 | pass (call order observed through a substitute tracer, not the device) |
| P2-R23 | P2-05, P2-51, P2-52 | Linux part pass locally; the Darwin part ran and passed on macOS arm64 and x86_64 in CI |
| P2-R24 | P2-06, P2-53 (UD-22, approved) | pass |
| P2-R25 | P2-30, P2-31, P2-36, P2-64, P2-66, P2-72, P2-73, P2-74, P2-80, P2-81, P2-82, P2-83, P2-84 | pass |
| P2-R26 | P2-32 (UD-10, approved) | pass |
| P2-R27 | P2-35 (UD-11, approved) | pass |
| P2-R28 | P2-30, P2-31, P2-35, P2-64, P2-67, P2-68 (unchanged-file assertions) | pass |

I1 to I10 are checked by the test-side checker after every valid-state test. I11 and I12 are checked in P2-03, P2-12, P2-14, P2-15, P2-22 and P2-50.

## Decisions

| ID | Decision (owner-approved as recommended) | Where it shows |
| --- | --- | --- |
| UD-1 | Phase 2 scope is spec section 3. | Implemented as written. |
| UD-2 | Phase 2 classifies only; any recovery action is Phase 3 or later. | No resend, retry or resolution exists in the code. P2-18, P2-21, P2-22, P2-81. |
| UD-3 | Classification runs at `rewind proxy` start only. | `verify`, `report schema` and `init` never classify (P2-04, P2-21, P2-46). |
| UD-4 | New event type `RESTART_IN_DOUBT`, schema v2. | Schema v2 differs from v1 in two checks (P2-01, P2-36, P2-63). |
| UD-5 | `CANCEL_REQUESTED` rows are classified. | Crash point CP8 (P2-16, P2-17, P2-18). |
| UD-6 | Explicit `rewind journal migrate`; the proxy refuses v1. | P2-45, P2-60, P2-61. |
| UD-7 | Backup is mandatory and refused if the target exists. | P2-60, P2-64 to P2-68. |
| UD-8 | `applied_at` is overwritten, no history table, 21 objects. | P2-01, P2-63. |
| UD-9 | `fullfsync=ON` on Darwin with read-back; cost measured and reported, not claimed. | The Darwin tests are skipped on Linux. They ran and passed on macOS arm64 and x86_64 in CI run 47568194616. The cost figure is not recorded. |
| UD-10 | `quick_check` at `verify` and `proxy`. | P2-32. |
| UD-11 | Refuse to bootstrap beside a non-empty orphan WAL. | P2-35. |
| UD-12 | Data invariants reported by `verify`, report-only. | `verify` reports I1 to I5 and I8, the ones one journal shows by itself (P2-37). I1 to I12 are all checked by the test-side checker (P2-08). |
| UD-13 | Read-only inspection deferred. | Every open, including `verify` and `report schema`, still increments the epoch (P2-02, P2-19, P2-33, P2-34, P2-60, P2-65, P2-75). |
| UD-14 | `transactions.state = 'CLOSED'` stays unwritten. | No change made. |
| UD-15 | A response after `CANCEL_REQUESTED` becomes `IN_DOUBT` and is withheld. | Phase 1 behaviour kept. Revisit in Phase 3. |
| UD-16 | Power-loss harness (P2-54) is optional. | Not built and not run. Not an acceptance gate. |
| UD-17 | CI proves the frozen Phase 1 build refuses a v2 journal. | P2-69 (Linux). |
| UD-18 | Undefined P1 to P9, P11 to P21, D1 to D6 stay unresolved. | Recorded in `docs/traceability.md`. They are not passed. |
| UD-19 | Upstream survival after a proxy SIGKILL is documented only. | P2-42 shows the lock is not inherited. Documented in `docs/operations.md`, `docs/durability.md` and `docs/threat-model.md`. |
| UD-20 | Phase 1 WAL switching of a non-REWIND file is kept. | No change made. Revisit separately. |
| UD-21 | Duplicate suppression by business key is not in Phase 2. | Not implemented. |
| UD-22 | Report `durability` section and tmpfs flag. | P2-06, P2-53. |

## What is not proven

- **Power loss and device honesty.** A process kill leaves completed writes in the kernel's page cache. The crash tests show atomicity and consistency across process death only. P2-54 has not been run.
- **macOS.** The local run was Linux. The macOS results come from CI jobs only (note 8): both passed, and the Darwin-guarded tests ran there. The CI evidence does not record the measured `F_FULLFSYNC` cost, the SQLite version on the macOS runners or any power-loss behaviour. `fullfsync` reading back as 1 shows the setting took effect. It does not show what the device did. The 14 Linux-only tests are skipped on macOS.
- **Python 3.11 and 3.13.** They ran on Linux in CI. They did not run on macOS, where only 3.12 ran. The local run was 3.12.
- **Real upstreams.** The upstream in the tests is a local cooperative fake. A killed proxy leaves its upstream running, so a restarted `IN_DOUBT` row can still be completed by that process.
- **Report phase field.** `rewind report schema` still prints `phase: 1`. Changing it is an observable change that the spec's section 7 does not list, so it was left alone.
