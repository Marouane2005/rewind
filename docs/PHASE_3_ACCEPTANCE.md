# Phase 3 acceptance record

Scope: reconciliation (schema v3, version gate, migration from v1 and v2, `journal in-doubt`, `journal resolve`, `report reconciliation`, resolution invariants I13 to I16, cancel visibility). Source documents: `docs/PHASE_3_SPEC.md` and `docs/PHASE_3_TEST_PLAN.md`. Decisions are adopted under their Recommendation column by owner instruction 2026-12-06 to complete the remaining phases; the owner has not reviewed any individual item. REWIND makes no exactly-once claim. An uncertain side effect stays `IN_DOUBT` unless an operator records evidence, and a recorded decision does not change the call's state. This phase does not re-send, retry or compensate anything.

## How to read this record

This record was written on Linux from local runs, on the `phase-3` branch before a pull request exists. It contains no CI result. macOS (arm64 and x86_64) and Python 3.11 and 3.13 are verified by CI on the pull request: see the PR's CI run. Nothing below claims a result for those jobs, and the local run did not exercise any Darwin-only code path.

**Status update (written in Phase 4).** Phase 3 has since been merged as pull request #5 (squash commit `6026513` on `main`). The paragraph above describes the state when this record was written and is kept as it was; "the pull request" below means that pull request, and its CI run is the place to see the macOS and other-Python results.

| Item | Result |
| --- | --- |
| Host | Linux x86_64, Python 3.12.15, SQLite 3.53.1 |
| Full suite, final run | 1031 tests collected: 1028 passed, 3 skipped, 0 failed, exit 0, 192 s (junit totals) |
| Earlier full run on the same code (before the release-guard tests existed) | 1024 tests: 1020 passed, 3 skipped, 1 failed in 341 s. The failure was `test_p2_69_the_frozen_build_still_accepts_its_own_version_1_journal`: a plain `journal verify` in a subprocess hit its 120 s timeout. It passed in 0.2 s on each of three immediate re-runs. The cause is not proven (note 5) |
| Phase 2 test files run unmodified against this tree (P3-71) | 630 collected, 575 passed, 52 failed, 3 skipped (note 2) |
| `ruff check`, `ruff format --check`, `mypy` | pass on the final tree: all checks passed; 103 files already formatted; mypy no issues in 35 source files |
| CI | See the PR's CI run. Not run locally: macOS arm64, macOS x86_64, Python 3.11, Python 3.13, the wheel smoke test |
| Tests that skip on Linux | 3. Two in `integration/test_durability.py` and one in `unit/test_darwin_abi.py`, all Darwin only. None is a Phase 3 test. These are skips, not passes |

## Acceptance gate (test plan section 6)

| # | Gate | Status |
| --- | --- | --- |
| 1 | Every Phase 3 test passes on each listed platform with no unexplained skip | Linux, py3.12: yes. macOS and the other Python versions: see the PR's CI run |
| 2 | The Phase 2 suite passes with only the changes of spec section 10 (P3-71) | Not exactly. The failures before the update are the version-number changes of section 10, plus three tests that patch a private function name and one release-version assertion (note 2). After the update none fails in this tree |
| 3 | `ruff check`, `ruff format --check` and `mypy` pass | Yes, locally (table above) |
| 4 | This record lists every requirement and every decision | Yes, below |
| 5 | No test is claimed that did not run | Rows say `pass` only for tests that ran in the local Linux run. CI columns say "see the PR's CI run" |

## Tests

One row per test in the plan. "Where" gives the file and the number of collected test cases that name the ID in their name, docstring or parameter id. A row marked `pass` means those cases passed in the local run named above. Tests for P3-51 to P3-57 are parametrised by invariant, so their counts are the cases for that invariant (note 3).

| ID | What it checks | Where | Platforms (plan) | Linux, py3.12, this tree (local) | CI: Linux py3.11 / py3.13, macOS arm64 / x86_64 |
| --- | --- | --- | --- | --- | --- |
| P3-01 | `rewind journal init` on a new path. | `integration/test_schema_v3.py` (1) | All | pass | see the PR's CI run |
| P3-02 | Compare the text of `schema.sql` (v3) with `schema_v2.sql`. | `integration/test_schema_v3.py` (3) | All | pass | see the PR's CI run |
| P3-03 | A v2 journal (H9) is given to `proxy`, `journal init`, `journal in-doubt`, `journal resolve`... | `integration/test_reconcile_cli.py` (7) | All | pass | see the PR's CI run |
| P3-04 | The same five commands on a v1 journal (H5). Then `journal verify` and `report schema` on v1... | `integration/test_reconcile_cli.py` (7) | All | pass | see the PR's CI run |
| P3-05 | A "version 4" journal built in test code. Every command above and `migrate`. | `integration/test_reconcile_cli.py` (5)<br>`integration/test_schema_v3.py` (4) | All | pass | see the PR's CI run |
| P3-06 | Install the Phase 2 build (`540d05b`) in a separate virtual environment. Run its `journal ve... | `integration/test_schema_v3.py` (1) | L | pass | see the PR's CI run |
| P3-07 | `migrate` on the H9 v2 fixture. | `integration/test_migration_v3.py` (1) | All | pass | see the PR's CI run |
| P3-08 | `migrate` once on the H5 v1 fixture. | `integration/test_migration_v3.py` (2) | All | pass | see the PR's CI run |
| P3-09 | Compare the journals migrated in P3-07 and P3-08 with a freshly created v3 journal. | `integration/test_migration_v3.py` (4) | All | pass | see the PR's CI run |
| P3-10 | `migrate` with a file, a directory and a dangling link at the backup name. | `integration/test_migration_v3.py` (4) | All | pass | see the PR's CI run |
| P3-11 | For every statement index k of the v2 to v3 transaction, and again of the combined v1 to v3... | `integration/test_migration_v3.py` (52) | All | pass | see the PR's CI run |
| P3-12 | Real disk full inside an unprivileged user and mount namespace during the backup and during... | `integration/test_migration_disk_full.py` (4) | L | pass | see the PR's CI run |
| P3-13 | Two `migrate` processes on the same v2 fixture, synchronised. | `integration/test_migration_v3.py` (1) | All | pass | see the PR's CI run |
| P3-14 | `migrate` on a v3 journal. | `integration/test_migration_v3.py` (1) | All | pass | see the PR's CI run |
| P3-15 | A v2 fixture whose `operator_resolutions` holds rows inserted by direct SQL; migrate; `verify`. | `integration/test_migration_v3.py` (1)<br>`integration/test_verify_invariants_v3.py` (1) | All | pass | see the PR's CI run |
| P3-20 | A real killed session leaves a CP4 row; restart classifies it; `resolve` with `CONFIRMED_APP... | `integration/test_resolve.py` (1)<br>`subprocess/test_resolve_sessions.py` (2) | All | pass | see the PR's CI run |
| P3-21 | All valid decision and evidence combinations: the two confirmed decisions with each evidence... | `integration/test_resolve.py` (5) | All | pass | see the PR's CI run |
| P3-22 | `ACCEPTED_UNKNOWN` with `--evidence`; each confirmed decision without `--evidence`; an unkno... | `integration/test_resolve.py` (43)<br>`integration/test_resolve_cli.py` (49) | All | pass | see the PR's CI run |
| P3-23 | `resolve` on a call in each non-`IN_DOUBT` state: `RESPONSE_OBSERVED` (real session) and `IN... | `integration/test_resolve.py` (4)<br>`integration/test_resolve_cli.py` (8) | All | pass | see the PR's CI run |
| P3-24 | An unknown `call_id`; a `call_id` that exists under another `--tx`; a missing `--tx`. | `integration/test_resolve.py` (1)<br>`integration/test_resolve_cli.py` (12) | All | pass | see the PR's CI run |
| P3-25 | `resolve` twice: without and with `--supersede`; then a third resolution. | `integration/test_resolve.py` (2)<br>`integration/test_resolve_cli.py` (5) | All | pass | see the PR's CI run |
| P3-26 | Direct SQL `UPDATE` and `DELETE` on `operator_resolutions` and `journal_events` from a raw c... | `integration/test_resolve.py` (1) | All | pass | see the PR's CI run |
| P3-27 | H1 **raise** and **kill** at RP1, RP2 and **kill** at RP3. | `integration/test_resolve.py` (5) | All | pass | see the PR's CI run |
| P3-28 | (a) In-process: another writer takes over the lease row (new epoch and token) before the wri... | `integration/test_resolve.py` (3) | All | pass | see the PR's CI run |
| P3-29 | Corrupt a leaf page that schema verification does not read (as P2-32), then `resolve`. | `integration/test_resolve.py` (1)<br>`integration/test_resolve_cli.py` (5) | All | pass | see the PR's CI run |
| P3-30 | H1 **raise** SQLite errors (busy, full, I/O, constraint, corrupt, not-a-database) inside `re... | `integration/test_resolve_cli.py` (22) | All | pass | see the PR's CI run |
| P3-31 | Resolve a CP3 row and a CP4 row with an H2 upstream receipt log; then run `in-doubt`, the re... | `integration/test_resolve_cli.py` (5)<br>`subprocess/test_resolve_sessions.py` (3) | All | pass | see the PR's CI run |
| P3-32 | After resolving some rows, start a proxy twice with other pending rows present. | `subprocess/test_resolve_sessions.py` (1) | All | pass | see the PR's CI run |
| P3-40 | `in-doubt` in text, json and markdown on an H8 journal with resolved and unresolved calls; t... | `integration/test_reconcile_cli.py` (5) | All | pass | see the PR's CI run |
| P3-41 | `in-doubt` when nothing is unresolved, and on a journal with no calls. | `integration/test_reconcile_cli.py` (1) | All | pass | see the PR's CI run |
| P3-42 | Read the three formats for a `CALL_ID_FALLBACK` call and for each other trust level. | `integration/test_reconcile_cli.py` (2) | All | pass | see the PR's CI run |
| P3-43 | `in-doubt` over each origin in H8, including a response after `CANCEL_REQUESTED`. | `integration/test_reconcile_cli.py` (1)<br>`subprocess/test_resolve_sessions.py` (5) | All | pass | see the PR's CI run |
| P3-44 | `report reconciliation` over a journal with unresolved calls, each decision, and superseded... | `integration/test_reconcile_cli.py` (1) | All | pass | see the PR's CI run |
| P3-45 | The history section in three formats. | `integration/test_reconcile_cli.py` (1) | All | pass | see the PR's CI run |
| P3-46 | Notes, tool names and business keys from the corpus through `in-doubt` and `report reconcili... | `integration/test_reconcile_cli.py` (5) | All | pass | see the PR's CI run |
| P3-47 | Run each of `in-doubt`, `resolve`, `report reconciliation` on a journal; compare H4 digests... | `integration/test_reconcile_cli.py` (6) | All | pass | see the PR's CI run |
| P3-48 | Golden comparison of `report schema` in all formats before and after Phase 3. | `integration/test_reconcile_cli.py` (3) | All | pass | see the PR's CI run |
| P3-49 | Read `guarantees` in every report format, and scan the new documents. | `integration/test_reconcile_cli.py` (5) | All | pass | see the PR's CI run |
| P3-50 | `verify` on a healthy v3 journal that has resolutions and supersessions. | `integration/test_invariant_checker_v3.py` (1)<br>`integration/test_verify_invariants_v3.py` (2) | All | pass | see the PR's CI run |
| P3-51 | An `OPERATOR_RESOLVED` as the last event after an `IN_DOUBT` history while the row says `RES... | `integration/test_invariant_checker_v3.py` (1)<br>`integration/test_verify_invariants_v3.py` (1) | All | pass | see the PR's CI run |
| P3-52 | `OPERATOR_RESOLVED` after `FORWARDED` with no `IN_DOUBT` event before it; and two `FORWARDED... | `integration/test_invariant_checker_v3.py` (3)<br>`integration/test_verify_invariants_v3.py` (3) | All | pass | see the PR's CI run |
| P3-53 | A resolution row whose call is in each of the four non-`IN_DOUBT` states (no event can pair... | `integration/test_invariant_checker_v3.py` (2)<br>`integration/test_verify_invariants_v3.py` (2) | All | pass | see the PR's CI run |
| P3-54 | A resolution row with `decision = 'MAYBE'` and a paired event on an `IN_DOUBT` call. | `integration/test_invariant_checker_v3.py` (1)<br>`integration/test_verify_invariants_v3.py` (1) | All | pass | see the PR's CI run |
| P3-55 | `ACCEPTED_UNKNOWN` with evidence; each confirmed decision with NULL evidence; each with a pa... | `integration/test_invariant_checker_v3.py` (2)<br>`integration/test_verify_invariants_v3.py` (2) | All | pass | see the PR's CI run |
| P3-56 | A resolution without its event; an event without its row; mismatched evidence between the pa... | `integration/test_invariant_checker_v3.py` (4)<br>`integration/test_verify_invariants_v3.py` (4) | All | pass | see the PR's CI run |
| P3-57 | `verify` on each journal of P3-51 to P3-56. | `integration/test_verify_invariants_v3.py` (13) | All | pass | see the PR's CI run |
| P3-58 | H3+ self-test over a journal built for each invariant, and over journals of P3-20 to P3-25. | `integration/test_invariant_checker_v3.py` (16) | All | pass | see the PR's CI run |
| P3-60 | `notifications/cancelled` for a forwarded call, then the upstream replies. | `integration/test_cancel_visibility.py` (1) | All | pass | see the PR's CI run |
| P3-61 | A cancellation that commits between the intent write and the dispatch write. | `integration/test_cancel_visibility.py` (1) | All | pass | see the PR's CI run |
| P3-70 | Release guards: version 0.3.0, one acceptance row per plan id, no pass for a test that did not run, README and CHANGELOG, new docs linked | `unit/test_release_docs.py` (7) | All | pass | see the PR's CI run |
| P3-71 | The Phase 2 test files run against the Phase 3 tree | the `tests/` of 540d05b, run in a clone, not a test file here (630), note 2 | All | pass with differences (note 2): 52 failures before the update, none after it | see the PR's CI run |

### Notes

1. **P3-43 and the killed-session origins.** CP2, CP3, CP4, CP5 and CP8 are covered by `subprocess/test_resolve_sessions.py` (five cases): a real SIGKILL at each crash point, a restart that classifies, then `journal in-doubt`. The other origins (a lost upstream, a restart row, a cancel followed by a lost upstream) are covered in `integration/test_reconcile_cli.py` and `integration/test_cancel_visibility.py` through the Journal API.
2. **P3-71, Phase 2 test files against the Phase 3 tree.** The test files of `main` at 540d05b were run unmodified, in a clone checked out at that commit (so the tests that build the frozen builds with `git archive` could run), against the Phase 3 sources: 630 collected, 575 passed, 52 failed, 3 skipped (the Darwin-only tests). An earlier attempt in an extracted copy without git history skipped 108 tests and is not the record. The 52 failures group as follows. **Version number (spec section 10):** a new journal or a migrated one is version 3 (`test_schema` 2, `test_schema_version_gate`, `test_schema_tamper` 9, `test_invariant_checker` 1, the `migrate` output text and the "already at schema version" line in `test_migration`, the version 1 to 3 messages in `test_migration_faults`, and the Phase 2 "version 3 is newer" fixture, which is now a valid journal and is version 4 in the updated test, see P3-05). **Not literally listed in section 10:** three cases in `test_migration_faults` patch the private function `rewind.journal.migrate._verify_version_2`, which no longer exists, and `test_version_is_0_2_0_everywhere` asserts the release version 0.2.0. Both are expected consequences of the version 3 work and the 0.3.0 release, and both were updated in this tree. In this tree the updated Phase 2 tests all pass (full run, table above). Their intent (each statement index, kill points, backup rules) is kept for both source versions (P3-07 to P3-11).
3. **P3-51 to P3-58.** The planted-violation cases are parametrised twice: against the production `rewind journal verify` (`integration/test_verify_invariants_v3.py`) and against the test-side checker H3+ (`integration/test_invariant_checker_v3.py`). Two plan rows cannot be built with exactly one violation: a resolution row on a call that is not `IN_DOUBT` is `{I13, I16}`, and an `OPERATOR_RESOLVED` event after a state other than `IN_DOUBT` breaks I4 as well as I3. The cases record the real sets.
4. **P3-06, P3-12, P3-48 and the Linux-only tests.** P3-06 (frozen Phase 2 build refuses a version 3 journal) and P3-12 (real disk full in a user and mount namespace) are Linux only and ran on Linux. They are skipped by design on macOS. P3-48 compares `report schema` with the frozen 540d05b build through `git archive` and skips when git history is unavailable. It ran here.
5. **Intermittent subprocess stalls.** In this environment a full run has sometimes failed with a `TimeoutExpired` in a test that passes in under a second when run alone, and the stalled test differs between runs. Evidence collected earlier in Phase 3: repeated plain `verify` runs and replays of the failing fault never hung; the VM logs `virtio_balloon: Out of puff` bursts. That is consistent with a VM stall and is not proof, because no stack of a hung process was ever captured. No source or test was changed for it. If a check fails with a `TimeoutExpired`, re-run it and read `--durations` before touching code.
6. **Not built in Phase 3.** UD-13 (read-only inspection), compensation, a replay or retry command, an automatic probe, and a `CLOSED` transaction state. Each is deferred or out of scope in the spec (section 3.2, section 13).

## Requirements

| Requirement | What it says | Tests (test plan appendix A) | Linux, py3.12, this tree |
| --- | --- | --- | --- |
| P3-R1 | Operator-recorded evidence only | P3-31, P3-49 | pass |
| P3-R2 | Schema v3 differs from v2 in exactly two places | P3-01, P3-02, P3-09, P3-15 | pass |
| P3-R3 | Version gate | P3-03, P3-04, P3-05, P3-06, P3-71 | pass |
| P3-R4 | Migration to v3 reuses the Phase 2 machinery | P3-07 to P3-15 | pass |
| P3-R5 | Closed vocabulary | P3-20, P3-21, P3-22 | pass |
| P3-R6 | The resolve write path | P3-20, P3-27, P3-28, P3-29 | pass |
| P3-R7 | Refusals | P3-22, P3-23, P3-24, P3-30 | pass |
| P3-R8 | Append-only, supersession | P3-20, P3-25, P3-26 | pass |
| P3-R9 | rewind journal in-doubt --db PATH [--allow-tmpfs] [--format text/json/markdown] [--include-resolved] | P3-40, P3-41, P3-42, P3-43 | pass |
| P3-R10 | rewind journal resolve | P3-20 to P3-25 (the command is the unit under test) | pass |
| P3-R11 | rewind report reconciliation --db PATH [--allow-tmpfs] [--format text/json/markdown] | P3-44, P3-45, P3-48 | pass |
| P3-R12 | Verify invariants | P3-15, P3-50 to P3-58 | pass |
| P3-R13 | Output safety | P3-42, P3-46 | pass |
| P3-R14 | Nothing else moves | P3-31, P3-32 | pass |
| P3-R15 | UD-15 stays and is documented | P3-43, P3-60, P3-61 | pass |
| P3-R16 | The lease and the epoch | P3-28, P3-47 | pass |
| P3-R17 | Platforms | every test marked All; P3-06 and P3-12 are L only | Linux part pass; macOS: see the PR's CI run |
| P3-R18 | Release | P3-70 | pass |
| P3-R19 | Honest records | P3-70, P3-71 (the P3-71 run is note 2) | pass |

The test-side checker (H3+) is run after every valid-state test that builds or changes a journal, and checks I1 to I16.

## Decisions

Status of every row: **Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review.** The owner has not reviewed any individual item.

| ID | Decision (recommended option) | Where it shows |
| --- | --- | --- |
| UD-2 (revisited) | Reconciliation is operator-recorded evidence only; no automatic probe, lookup or replay. | No resend, retry, probe or replay exists in the code. P3-31, P3-32. |
| UD-13 (revisited) | Read-only inspection stays deferred. | Every open, including `in-doubt`, `resolve` and `report reconciliation`, raises the epoch by exactly 1 (P3-47). |
| UD-14 (revisited) | `transactions.state = 'CLOSED'` stays unwritten. | No change made. |
| UD-15 (revisited) | A response after `CANCEL_REQUESTED` is kept withheld and documented; visibility only is added. | P3-43, P3-60, P3-61. `cancel_requested` is shown by `in-doubt`. |
| UD-23 | A resolution is a row plus an `OPERATOR_RESOLVED` event; the call stays `IN_DOUBT`; schema v3. | P3-01, P3-02, P3-20, P3-50 to P3-57. |
| UD-24 | The decision vocabulary and evidence rule are enforced by the write path and `verify` (I14, I15), not by a SQL `CHECK`. | P3-22, P3-54, P3-55. |
| UD-25 | `migrate` chains to the latest version in one transaction with one backup of the source. | P3-07, P3-08, P3-11, P3-13. |
| UD-26 | `quick_check` at `resolve` only. | P3-29. |
| UD-27 | Note required (1 to 2000 characters, no control characters); `--supersede` needed for a second decision. | P3-22, P3-25. |
| UD-28 | New `report reconciliation`; `report schema` is unchanged apart from the version. | P3-44, P3-45, P3-48. |
| UD-29 | `ACCEPTED_UNKNOWN` has NULL evidence and `--evidence` is refused with it. | P3-21, P3-22, P3-55. |

UD-1 to UD-22 not listed keep their Phase 2 status.

## What is not proven

- **macOS and the other Python versions.** Not run locally. CI on the pull request is the only source: see the PR's CI run. Darwin-only code paths (`fstatfs`, `fullfsync`) were not exercised by this local run.
- **Power loss and device honesty.** The optional power-loss harness (P2-54) was not built or run. A process kill leaves completed writes in the kernel's page cache; the crash tests show atomicity and consistency across process death only.
- **Real upstreams.** The upstream in the tests is a local cooperative fake. A killed proxy leaves its upstream running, so a call that is `IN_DOUBT` may have been completed by that process. An operator's decision is a record of what they established outside REWIND; REWIND has verified none of it.
- **A wrong decision.** It cannot be deleted. It can be superseded; both rows stay.
- **A direct SQL writer** bypasses the write path. `journal verify` reports I13 to I16 violations but does not repair them.
- **Report phase field.** `rewind report schema` still prints `phase: 1`. It is an observable value that spec section 10 says to leave alone.
