# REWIND Phase 4 acceptance record

Phase 4 is the deterministic chaos benchmark (version 0.4.0). This record states what was run and what was not. REWIND makes no exactly-once claim, and no result below is a proof: a run with zero violations means none was observed in the scenarios that ran, on the platform and commit named next to it.

## Status

No run is recorded yet. Every result cell says `not run`.

| ID | Procedure | Linux (local) | macOS and other Python versions |
| --- | --- | --- | --- |
| P4-01 | Build the schedule for `CI_SEED`, `all`, rounds 1, twice, in one process and in a second interpreter. | not run | not run |
| P4-02 | Schedule for the two `SEEDS_DIFFER` seeds. | not run | not run |
| P4-03 | Parse the schedule and parameter modules with `ast`. | not run | not run |
| P4-04 | Schedule with `--scenarios ci` and with `all`; compare the instances present in both. | not run | not run |
| P4-05 | Run the `ci` set at `CI_SEED` twice in separate temporary roots (real subprocesses). | not run | not run |
| P4-06 | In-process: mutate `latency_ms`, a pid, a temporary path, a `call_id` and a time in a recorded outcome; then mutate one count and one final state. | not run | not run |
| P4-07 | Run one resolution instance twice. | not run | not run |
| P4-10 | Import every `tests.support` name that `benchmarks/chaos` uses (collected by `ast`). | not run | not run |
| P4-11 | Run the benchmark upstream in every mode; parse its receipt file with `Receipts`. | not run | not run |
| P4-12 | Run an instance that kills the proxy and leaves the upstream orphaned; then one that exceeds a 2 s cap. | not run | not run |
| P4-13 | List the templates for a platform that lacks a feature (patched platform flag) and for the real disk-full scenario. | not run | not run |
| P4-14 | Run `git diff 6026513 -- src tests/support` in a checkout (skip when not a git checkout). | not run | not run |
| P4-20 | `kill.CP1`, `CP2`, `CP3`, `CP4`, `CP5`, `CP6`, `CP8` (one param each), plus `kill.CP7` as control. | not run | not run |
| P4-21 | `kill.sql` at three seeded statement indexes. | not run | not run |
| P4-22 | `exit.pending` and `exit.after-init`. | not run | not run |
| P4-23 | `malformed.oversize`, `.garbage`, `.unknown-id`, `.duplicate`, `.bad-id-type`. | not run | not run |
| P4-24 | `slow.release`, `slow.eof`, `slow.kill`. | not run | not run |
| P4-25 | `cancel.held`, `.late`, `.unknown`, `.kill`. | not run | not run |
| P4-26 | `io.full`, `io.io`, `io.busy`, each at two seeded points. | not run | not run |
| P4-27 | `restart.idempotent` on a journal from each of the families above. | not run | not run |
| P4-28 | `resolve.mixed` with seeded decisions, evidence and supersede. | not run | not run |
| P4-30 | False certainty: (a) a client result with no row; (b) a `RESPONSE_OBSERVED` row with no `responded` receipt; (c) a resolved row whose state was changed to `RESPONSE_OBSERVED`. | not run | not run |
| P4-31 | Lost intent: receipts with one hash that has no journal row; the same hash present. | not run | not run |
| P4-32 | Duplicates: two receipts with one hash; receipt count growing after a (simulated) restart. | not run | not run |
| P4-33 | Verify: a journal with a bad invariant (direct SQL, as P3-50 to P3-56) and a clean one; and a verify exit 2. | not run | not run |
| P4-34 | `in_doubt` for journals with 0, 1 and 3 `IN_DOUBT` rows and a mix of other states. | not run | not run |
| P4-35 | Call the pass function with latency set to 0 and to one hour. | not run | not run |
| P4-73 | Send the same JSON-RPC id twice through the harness send path. | not run | not run |
| P4-40 | Build a report from a small recorded run. | not run | not run |
| P4-41 | Parse the JSON and the markdown of one report. | not run | not run |
| P4-42 | Recompute totals from `instances`. | not run | not run |
| P4-43 | A run where a template is `not_run`. | not run | not run |
| P4-44 | `--out` pointing at an existing file, with and without `--force`. | not run | not run |
| P4-45 | For each file in `benchmarks/reports/*.json`: validate provenance, check `git cat-file -e <commit>`, recompute totals. | not run | not run |
| P4-50 | `python -m benchmarks.chaos --help`; missing `--seed`; non-integer seed; unknown scenario. | not run | not run |
| P4-51 | A run with a passing set, a run where a detector is forced to report one violation (test-only hook in the runner's input, not in the proxy), and a run with a forced timeout. | not run | not run |
| P4-52 | `--list` for two seeds. | not run | not run |
| P4-60 | Run the `ci` set at `CI_SEED` with the per-instance cap, through H14. | not run | not run |
| P4-61 | Read the report of P4-60. | not run | not run |
| P4-70 | Read `pyproject.toml`; list the files of a built wheel when `build` is available (otherwise skip with a reason). | not run | not run |
| P4-71 | Read `pyproject.toml`, `rewind.__version__`, `CHANGELOG.md`, `README.md`, `docs/benchmark.md`, `docs/traceability.md`. | not run | not run |
| P4-72 | Search `benchmarks`, `src`, `tests`, `docs`, `examples`, `README.md`, `CHANGELOG.md` for the forbidden terms listed in the project instructions. | not run | not run |
