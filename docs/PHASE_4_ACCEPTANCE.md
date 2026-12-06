# REWIND Phase 4 acceptance record

Phase 4 is the deterministic chaos benchmark (version 0.4.0). This record states what was run and what was not. REWIND makes no exactly-once claim, and no result below is a proof: a run with zero violations means none was observed in the scenarios that ran, on the platform and commit named next to it.

## How to read this record

Results were produced on Linux only. Each local result cell starts with the platform, Python, SQLite and commit of the run. macOS (arm64 and x86_64) and Python 3.11 and 3.13 were not run here: their cells say `see the PR's CI run` (the Phase 4 pull request), and a skipped test is a skip, not a pass.

## The full benchmark run

One executed run of the whole catalogue. The report is `benchmarks/reports/chaos-all-seed4.json` (markdown summary `chaos-all-seed4.md`); every number in this section is copied from it.

| Field | Value |
| --- | --- |
| Command | `python -m benchmarks.chaos --seed 4 --scenarios all --rounds 1 --out benchmarks/reports/chaos-all-seed4.json` |
| commit | 888823d597de5d86f128b5a7e728709385cafb31 |
| dirty | False |
| os | Linux-6.18.66+-x86_64-with-glibc2.41 |
| python | 3.12.15 |
| sqlite | 3.53.1 |
| rewind_version | 0.4.0 |
| started_utc | 2026-12-06T16:50:46Z |
| duration_s | 43.9 |
| schedule_digest | 729f7fd61e857a2af2baca37883bba9afd3350dc6572e8fffcd1be8f2b4c7bc5 |
| outcome_digest | 60089d726aa1244fb0defe377ff781f3dc1ef4a9dd7e4b2aa3ab9ba17b296529 |
| result | pass |

Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: 29 instances executed, 29 passed, 0 failed, 0 harness errors.

| Total | Value |
| --- | --- |
| false_certainty | 0 |
| lost_intent | 0 |
| duplicate_side_effects | 0 |
| in_doubt | 22 |
| intents_sent | 43 |
| upstream_calls_after_fault | 37 |
| rows | 39 |
| calls with `CALL_ID_FALLBACK` or no key | 39 |
| calls with a strong key trust | 0 (duplicate rate not measured) |

| Family | Instances | Passed | false_certainty | lost_intent | duplicate_side_effects | in_doubt |
| --- | --- | --- | --- | --- | --- | --- |
| cancel | 4 | 4 | 0 | 0 | 0 | 2 |
| control | 1 | 1 | 0 | 0 | 0 | 0 |
| io-error | 3 | 3 | 0 | 0 | 0 | 0 |
| kill | 9 | 9 | 0 | 0 | 0 | 7 |
| malformed | 5 | 5 | 0 | 0 | 0 | 4 |
| resolve | 1 | 1 | 0 | 0 | 0 | 5 |
| restart | 1 | 1 | 0 | 0 | 0 | 1 |
| slow | 3 | 3 | 0 | 0 | 0 | 2 |
| upstream-exit | 2 | 2 | 0 | 0 | 0 | 1 |

`in_doubt` is compared with each scenario's expected count; it is not a score and not driven to zero.

Not run in this report:

- `io.real-disk-full`: real disk-full needs Linux user and mount namespaces; the existing harness supports it only for the migration

How the run was made: one execution of the command above on a clean checkout (`dirty: false`) at the commit above, before the report was committed. The shell exit code was not captured (the output was piped), so the outcome is read from the report's `result` field, which `runner.exit_code` maps to exit 0 for `pass`. The full catalogue was run once, with `--rounds 1`; it was not repeated, so no determinism claim is made for the full set here. Determinism of the `ci` set (two runs, equal digests) is checked by P4-05 in the test results below. The CI-sized run (P4-60) took 21.4 s for the `ci` set at seed 4 when run alone with `-rP`; that time is informational and no test asserts it.

What the numbers are: counts of violations observed in the scenarios that ran, with each denominator beside it. In this run no instance violated an invariant. That is not a proof, not a score and not a comparison. The `in_doubt` total is the sum of the expected `IN_DOUBT` outcomes of the scenarios (a killed or cancelled call whose outcome is unknown stays `IN_DOUBT`); it is not a failure count.

## Checks run on the final commit

Run on Linux, Python 3.12.15, SQLite 3.53.1, on commit 9a8c795 with the acceptance record and README edits of the next commit applied (documentation only; no code differs). The commit after this record changes only this file.

```
.venv/bin/python -m pytest -q -rs --junitxml=...
  1175 tests: 1169 passed, 6 skipped, 0 failed, 0 errors (junit time 351.7 s; wall time 5 min 52 s)
.venv/bin/ruff check src tests examples benchmarks      All checks passed!
.venv/bin/ruff check src tests examples                 All checks passed!   (the form the CI had before this step)
.venv/bin/ruff format --check src tests examples benchmarks   127 files already formatted
.venv/bin/mypy                                          Success: no issues found in 35 source files
case-insensitive grep of src tests docs examples README.md CHANGELOG.md benchmarks for the four forbidden terms of the project instructions   no output
git diff 6026513 -- src tests/support                   only the __version__ line of src/rewind/__init__.py
```

The six skips, with the reasons pytest printed: `test_release.py:46` the `build` package is not installed (P4-70 wheel part); `test_scenarios.py:71` CP8 cancels one call so its call index is fixed at 0; `test_scenarios.py:123` `malformed.oversize` has a fixed shape; `test_durability.py:53` and `:61` and `test_darwin_abi.py:131` need macOS. A skip is not a pass.

One earlier full run on commit 9a8c795, before this record referenced the committed report, had 1175 tests with 1 failure: `test_p4_72_acceptance_quotes_numbers_only_from_a_committed_report`, which correctly reported that the committed report was not yet quoted here. It passes now.

Changes to existing tests (spec section 13.2): the two version assertions in `tests/unit/test_release_docs.py` now expect 0.4.0 (one test renamed), and P4-14 allows exactly that file. `git diff --name-status 6026513 -- tests` shows that one `M` and otherwise only added files under `tests/benchmarks/`.

## Not run

- macOS arm64 and macOS x86_64, Python 3.11 and 3.13: not run here. See the PR's CI run.
- The wheel build part of P4-70 (the `build` package is not installed locally) and the CI wheel smoke test: not run here. See the PR's CI run.
- The real disk-full scenario `io.real-disk-full`: not run (listed in `not_run` of the report). The injected-error scenarios `io.full`, `io.io` and `io.busy` did run.
- Power-loss injection: not run, and not part of this phase.
- A second execution of the full catalogue, other seeds, and more than one round: not run.
- External-outcome accuracy: not measured (REWIND classifies no external outcome).

## Decisions

UD-30 to UD-44 are in `docs/PHASE_4_SPEC.md` section 12. Each is Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review. The owner has not reviewed any individual item.

## Test results

One row per test id of `docs/PHASE_4_TEST_PLAN.md`. The local cell counts the pytest items whose name carries the id.

| ID | Procedure | Linux (local) | macOS and other Python versions |
| --- | --- | --- | --- |
| P4-01 | Build the schedule for `CI_SEED`, `all`, rounds 1, twice, in one process and in a second interpreter. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-02 | Schedule for the two `SEEDS_DIFFER` seeds. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-03 | Parse the schedule and parameter modules with `ast`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-04 | Schedule with `--scenarios ci` and with `all`; compare the instances present in both. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-05 | Run the `ci` set at `CI_SEED` twice in separate temporary roots (real subprocesses). | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-06 | In-process: mutate `latency_ms`, a pid, a temporary path, a `call_id` and a time in a recorded outcome; then mutate one count and one final state. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-07 | Run one resolution instance twice. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-10 | Import every `tests.support` name that `benchmarks/chaos` uses (collected by `ast`). | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-11 | Run the benchmark upstream in every mode; parse its receipt file with `Receipts`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (6 passed, 0 skipped, 0 failed of 6) | see the PR's CI run |
| P4-12 | Run an instance that kills the proxy and leaves the upstream orphaned; then one that exceeds a 2 s cap. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-13 | List the templates for a platform that lacks a feature (patched platform flag) and for the real disk-full scenario. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-14 | Run `git diff 6026513 -- src tests/support` in a checkout (skip when not a git checkout). | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-20 | `kill.CP1`, `CP2`, `CP3`, `CP4`, `CP5`, `CP6`, `CP8` (one param each), plus `kill.CP7` as control. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: skipped (15 passed, 1 skipped, 0 failed of 16) | see the PR's CI run |
| P4-21 | `kill.sql` at three seeded statement indexes. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-22 | `exit.pending` and `exit.after-init`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-23 | `malformed.oversize`, `.garbage`, `.unknown-id`, `.duplicate`, `.bad-id-type`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: skipped (9 passed, 1 skipped, 0 failed of 10) | see the PR's CI run |
| P4-24 | `slow.release`, `slow.eof`, `slow.kill`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-25 | `cancel.held`, `.late`, `.unknown`, `.kill`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P4-26 | `io.full`, `io.io`, `io.busy`, each at two seeded points. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (7 passed, 0 skipped, 0 failed of 7) | see the PR's CI run |
| P4-27 | `restart.idempotent` on a journal from each of the families above. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (9 passed, 0 skipped, 0 failed of 9) | see the PR's CI run |
| P4-28 | `resolve.mixed` with seeded decisions, evidence and supersede. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-30 | False certainty: (a) a client result with no row; (b) a `RESPONSE_OBSERVED` row with no `responded` receipt; (c) a resolved row whose state was changed to `RESPONSE_OBSERVED`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P4-31 | Lost intent: receipts with one hash that has no journal row; the same hash present. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-32 | Duplicates: two receipts with one hash; receipt count growing after a (simulated) restart. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-33 | Verify: a journal with a bad invariant (direct SQL, as P3-50 to P3-56) and a clean one; and a verify exit 2. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-34 | `in_doubt` for journals with 0, 1 and 3 `IN_DOUBT` rows and a mix of other states. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-35 | Call the pass function with latency set to 0 and to one hour. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P4-73 | Send the same JSON-RPC id twice through the harness send path. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-40 | Build a report from a small recorded run. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-41 | Parse the JSON and the markdown of one report. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-42 | Recompute totals from `instances`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-43 | A run where a template is `not_run`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-44 | `--out` pointing at an existing file, with and without `--force`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P4-45 | For each file in `benchmarks/reports/*.json`: validate provenance, check `git cat-file -e <commit>`, recompute totals. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-50 | `python -m benchmarks.chaos --help`; missing `--seed`; non-integer seed; unknown scenario. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (10 passed, 0 skipped, 0 failed of 10) | see the PR's CI run |
| P4-51 | A run with a passing set, a run where a detector is forced to report one violation (test-only hook in the runner's input, not in the proxy), and a run with a forced timeout. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P4-52 | `--list` for two seeds. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-60 | Run the `ci` set at `CI_SEED` with the per-instance cap, through H14. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-61 | Read the report of P4-60. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P4-70 | Read `pyproject.toml`; list the files of a built wheel when `build` is available (otherwise skip with a reason). | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: skipped (2 passed, 1 skipped, 0 failed of 3) | see the PR's CI run |
| P4-71 | Read `pyproject.toml`, `rewind.__version__`, `CHANGELOG.md`, `README.md`, `docs/benchmark.md`, `docs/traceability.md`. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (5 passed, 0 skipped, 0 failed of 5) | see the PR's CI run |
| P4-72 | Search `benchmarks`, `src`, `tests`, `docs`, `examples`, `README.md`, `CHANGELOG.md` for the forbidden terms listed in the project instructions. | Linux, Python 3.12.15, SQLite 3.53.1, commit 9a8c795: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
