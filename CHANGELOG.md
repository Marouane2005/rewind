# Changelog

## Unreleased

### Phase 6: release readiness (version 0.6.0)

In plain words: the package can now be built, checked and released from a tag, and two defects found while preparing it are fixed. Nothing was published: no tag was pushed, no GitHub release exists and nothing is on PyPI. REWIND still makes no exactly-once claim, never retries or re-sends anything, and an outcome it did not observe stays `IN_DOUBT` until an operator records evidence.

- **Fixed: `schema_v3.sql` was missing from the wheel and the sdist** (in 0.5.0, the release that added it). The package data listed the schema files for versions 1, 2 and 4 only, so an installed wheel could not load the schema of a version 3 journal to check or migrate it. Every file in `SCHEMA_FILES` is now packaged, and a test builds the wheel and sdist and looks for each one (P6-01, P6-02).
- **Fixed: a deeply nested frame escaped the parser.** Valid JSON nested deeper than Python's decoder can recurse (for example 100,000 `[` in a 200 KB frame, well under the 10 MiB limit) raised `RecursionError` from `parse_frame`. It is now a parse error: a client gets `-32700` / `PARSE_ERROR` and the session goes on; from the upstream it is a malformed frame, so pending calls become `IN_DOUBT` and nothing is re-sent. The compensation runner already treated it as not observed; its message is now the generic "malformed frame" one (P6-03, UD-60).
- **Fixed: a message too deep to encode or hash escaped the frame handler.** On Python 3.11 a frame can decode and then fail to re-encode a few stack frames deeper. `encode_frame` now treats such a message as unencodable; a `tools/call` whose arguments cannot be hashed gets `-32602` / `INVALID_PARAMS` before any intent is recorded and is not forwarded; a reply that cannot be hashed is not recorded as evidence, so the call becomes `IN_DOUBT` and is not re-sent (P6-13, P6-R15). Found by the code review of this phase; the Python 3.11 case was reasoned, not reproduced (Python 3.11 was not available locally).
- **Packaging.** Development status `4 - Beta` (UD-56), more classifiers (console, audiences, `3 :: Only`, topics), Documentation and Source URLs. The dev extra gains `build`, `twine` and `setuptools`, so the wheel tests run offline; P6-02 builds from a clean copy of the tree, so stale `build/` output cannot hide a missing file. `twine check --strict` passes on the sdist and the wheel.
- **CI.** The package job runs `twine check --strict` and, from the installed wheel, `journal verify`, `journal in-doubt` and `--help` of every reconciliation, report and compensation command.
- **Release workflow.** `.github/workflows/release.yml` runs only on a pushed `v*` tag: it refuses a tag that does not match the package version, builds and checks the distributions, creates the GitHub release with the `gh` CLI, and then publishes to PyPI by trusted publishing from the environment named `pypi`. Each job has only the permissions it needs, and no secret is stored in the repository. The PyPI side is an owner step that has not been done, so the publish job cannot publish yet. See `docs/release.md`.
- **Docs.** README `Status` section (what each phase delivers, version, pull request, honest limits), `docs/release.md`, `SECURITY.md`, `CONTRIBUTING.md`, `docs/PHASE_6_SPEC.md`, `docs/PHASE_6_ACCEPTANCE.md` and Phase 6 rows in `docs/traceability.md`.
- **Version.** 0.6.0, not 1.0.0: the condition for 1.0.0 (no open blocker in any earlier acceptance record) did not hold, see `docs/PHASE_6_SPEC.md` section 6 (UD-55). Release guards that pinned 0.5.0 now expect 0.6.0. P6-11 stops at the Phase 6 merge, so later test changes cannot fail it (P6-14). Decisions UD-55 to UD-61 are adopted under the recommended option by owner instruction 2026-12-06; the owner has not reviewed each one.
- **Known gaps.** The release workflow has never run, and the PyPI distribution name was not checked. macOS and Python 3.11 and 3.12 were not run locally; see `docs/PHASE_6_ACCEPTANCE.md`.

### Phase 5: verified compensation (version 0.5.0)

In plain words: an operator can now undo the effect of a tool call whose outcome is established, by running one compensating call that the contract describes, and the journal records exactly what happened to it. Nothing runs by itself, a compensating call is sent at most once, and a reply that was not observed and recorded leaves the compensation `COMPENSATION_IN_DOUBT`. REWIND still makes no exactly-once claim, never re-sends or retries anything, and `COMPLETE` means the upstream's reply matched the contract's rule, not that REWIND verified the world changed.

- **Contract.** A tool may carry an optional `compensation` block: the compensating tool (declared in the same contract, both mutating, no chains), its arguments as `path`, `const` or bounded JSON logic over the original `input` and `output`, a `success_rule`, an optional `partial_rule` (non-monetary) and an optional `monetary` block (currency, exponent, target and reversed amount paths). Contracts without it load unchanged and stay `contract_version: 1`. Errors are one `CompensationContractError`. See `docs/contract-format.md`.
- **Commands.** `rewind compensation plan` (checks the operator's `--source` file against the journal's argument and response hashes, writes one row and one event, sends nothing), `rewind compensation run` (intent and forward recorded before exactly one `tools/call`; exit 0 complete, 1 partial, failed, in doubt or not recorded, 2 refused before the intent), `rewind compensation resolve` (`COMP_CONFIRMED_COMPLETE`, `COMP_CONFIRMED_PARTIAL`, `COMP_CONFIRMED_FAILED`, `COMP_ACCEPTED_UNKNOWN`, only for an in-doubt compensation, append-only with `--supersede`), `rewind compensation supplement` (runtime supplemental compensation for a monetary `PARTIAL`: one adjustment and one event), `rewind compensation list` and `rewind report compensation` (effective status, history, resolutions, per-currency totals, with the targets of unresolved monetary compensations shown apart). See the walkthrough in `docs/operations.md`.
- **Schema version 4.** Adds the append-only `compensation_events` table (index and two triggers) and makes the compensation snapshot trigger set-once; nothing else changes (25 objects). `rewind journal migrate` reaches version 4 from version 1, 2 or 3 in one transaction after the usual verified backup (`<db>.v3-backup-...` from version 3). `rewind proxy`, `journal init`, the reconciliation commands and every compensation command refuse an older journal and name `migrate`; `verify` and `report schema` still read it. A Phase 4 build refuses a version 4 journal without modifying it. See `docs/schema.md` and `docs/migration.md`.
- **Restart classification.** Wherever calls are classified, and at the start of `compensation run` and `compensation resolve`, a compensation left dispatched by an earlier process becomes `COMPENSATION_IN_DOUBT` with one `COMPENSATION_RESTART_IN_DOUBT` event. `rewind proxy` prints a second `restart classification: N compensation(s) ...` line only when N > 0. The proxy never sends a compensating call.
- **Verify.** `journal verify` reports I17 to I24 on version 4 (plan first on an eligible call, event path, write-ahead intent, terminal evidence, monetary snapshot, adjustments, compensation resolutions, at most one live compensation per call). Report-only.
- **Guarantees block.** Every `guarantees` block now says `exactly_once: false`, `automatic_retry: false`, `automatic_compensation: false`, `compensation_execution: "operator-run"` (it said `compensation_execution: false`). The chaos benchmark expects the new block; it gains no scenario.
- **Release.** Package version is 0.5.0 (`pyproject.toml`, `rewind.__version__`, description); new journals are schema version 4. `docs/PHASE_5_SPEC.md`, `docs/PHASE_5_TEST_PLAN.md`, `docs/PHASE_5_ACCEPTANCE.md` and Phase 5 rows in `docs/traceability.md` are new; README, `operations.md`, `contract-format.md`, `schema.md` and `migration.md` describe the phase.
- **Observable changes to existing tests.** Phase 2 to 4 tests that pinned "a new journal is version 3", "migrate ends at version 3", the old guarantees block or version 0.4.0 now expect version 4, the new block and 0.5.0, or are parametrised by source version. The list of files is in `docs/PHASE_5_ACCEPTANCE.md` (P5-72).
- **Known gaps.** The upstream in every test is a local cooperative fake; no test can show that a compensation changed anything, and REWIND moves no money. `run` discards the upstream's stderr. A late reply after the transport was marked lost is not recorded. Every open still raises the fencing epoch (UD-13). The local run was Linux, Python 3.13.5 only (corrected in Phase 6: this line first said Python 3.12; `docs/PHASE_5_ACCEPTANCE.md` records 3.13.5); macOS and Python 3.11 and 3.12 are left to CI on the Phase 5 pull request (see the PR's CI run), and the wheel smoke test was not run locally. Decisions UD-45 to UD-54 are adopted under the recommended option by owner instruction 2026-12-06; the owner has not reviewed each one.

### Phase 4: deterministic chaos benchmark (version 0.4.0)

In plain words: there is now a way to run the proxy under a seeded, repeatable list of injected faults and count what went wrong, from evidence the proxy did not write. REWIND still makes no exactly-once claim, never re-sends or retries a call, and a clean benchmark run is not a proof: it means no violation was observed in the scenarios that ran.

- **Benchmark.** `python -m benchmarks.chaos --seed N [--scenarios all|ci|FAMILY,TEMPLATE...] [--rounds R] --out PATH [--markdown PATH] [--force] [--timeout SECONDS] [--list]`. It runs from a source checkout and is not in the wheel. It drives the real proxy as a subprocess against a local cooperative fake upstream that writes a receipt before it acts. See `docs/benchmark.md`.
- **Scenarios.** Eight families: kill at each crash point and at statements of one tool-call transaction, upstream exit, malformed upstream frames, slow or held upstream and client EOF, cancellation orderings, injected journal write errors, repeated restarts, and mixed resolutions, plus an unfaulted control. The real disk-full case is not run and is listed as `not_run` in every report that selects it.
- **Determinism.** A sub-seed per instance, a subset-stable order and two digests (`schedule_digest`, `outcome_digest`). The same seed gives the same instances and the same outcome digest; times, pids, paths and ids are left out of the digest.
- **Measures.** `false_certainty` (three parts), `lost_intent`, `duplicate_side_effects` (reported by business key trust, the strong group shown as 0 calls), `in_doubt` compared with each scenario's expected count, `verify` and `outcome_match`. Each detector has a self-test that feeds it deliberately wrong evidence. Latency is informational and never a pass criterion.
- **Report.** One JSON report (`rewind-chaos-report/1`) with provenance (command, seed, commit, dirty flag, OS, Python, SQLite, version, both digests) and a markdown summary printed from the same data. Totals carry their denominators. Exit codes 0, 1 and 2; an existing `--out` is refused without `--force`; the report is written even when a run fails.
- **CI-sized run.** One test runs the `ci` template set (12 instances) at seed 4 in the default test run and checks the report. Its elapsed time is printed, not asserted.
- **Honest records.** A report may be committed under `benchmarks/reports/` only if it came from a clean checkout at a commit that exists in the history; a test checks every committed report. `docs/PHASE_4_ACCEPTANCE.md` quotes numbers only from such a report.
- **Release.** Package version is 0.4.0 (`pyproject.toml` and `rewind.__version__`; the only change under `src/`). CI now runs ruff on `benchmarks/` as well; mypy stays on `src` only. `docs/benchmark.md`, `docs/PHASE_4_SPEC.md`, `docs/PHASE_4_TEST_PLAN.md`, `docs/PHASE_4_ACCEPTANCE.md` and Phase 4 rows in `docs/traceability.md` are new.
- **Observable changes to existing behaviour.** None to the proxy, the journal or the CLI. The two release-version assertions in `tests/unit/test_release_docs.py` now expect 0.4.0 (spec section 13.2).
- **Docs.** The README and this changelog now say that Phase 3 is merged (pull request #5). `docs/PHASE_3_ACCEPTANCE.md` keeps its original text and gains a status note.
- **Known gaps.** The benchmark is local, cooperative and single-machine. No real disk-full run, no power-loss injection, no external-outcome accuracy (REWIND classifies no external outcome). The local run was Linux only; macOS and Python 3.11 and 3.13 are left to CI on the Phase 4 pull request (see the PR's CI run). Decisions UD-30 to UD-44 are adopted under the recommended option by owner instruction 2026-12-06; the owner has not reviewed each one.

### Phase 3: reconciliation (version 0.3.0)

In plain words: an operator can now list the calls that are `IN_DOUBT`, record what they established about each one, and see the counts and the full history. REWIND still makes no exactly-once claim, never re-sends or retries a call, never verifies an outcome itself, and a resolved call is still `IN_DOUBT`.

- **Reconciliation commands.** `rewind journal in-doubt` lists `IN_DOUBT` calls (`--include-resolved`, text, json or markdown). `rewind journal resolve CALL_ID --tx TX_ID --decision ... --note ...` records `CONFIRMED_APPLIED`, `CONFIRMED_NOT_APPLIED` (both need `--evidence EXTERNALLY_RECONCILED` or `RESPONSE_CONFIRMED`) or `ACCEPTED_UNKNOWN` (no evidence). `rewind report reconciliation` prints totals by decision, a per-transaction table and the history. Every output says `verified_by_rewind: false`. See `docs/operations.md`.
- **Schema version 3.** New journals are version 3. It adds the `OPERATOR_RESOLVED` event type and moves the `schema_meta` check to 3; the object inventory is unchanged (21 objects). `rewind journal migrate` upgrades version 1 or 2 in one transaction after one verified backup of the source version (`.v1-backup-` or `.v2-backup-`). `rewind proxy`, `journal init` and the three new commands refuse an older journal and name that command. A Phase 2 build refuses a version 3 journal. There is no downgrade. See `docs/migration.md` and `docs/schema.md`.
- **Append-only.** A resolution is one `operator_resolutions` row plus one `OPERATOR_RESOLVED` event, written in one fenced `BEGIN IMMEDIATE` transaction. A wrong decision is superseded with `--supersede` (a new row and event); nothing is edited or deleted. `resolve` runs `PRAGMA quick_check` before it writes.
- **Verify.** `rewind journal verify` reports I13 to I16 (resolution only on an `IN_DOUBT` call, decision vocabulary, evidence rule, row and event pair) and accepts `OPERATOR_RESOLVED` in I3 and I4. It stays report-only.
- **Output safety.** Notes, tool names and keys are escaped in every output, including control, zero-width and bidirectional characters.
- **UD-15 kept.** A response after `notifications/cancelled` is still withheld and the call is `IN_DOUBT`. It is now visible: `journal in-doubt` shows `cancel_requested`, and the docs say the operator must establish the outcome elsewhere.
- **Docs.** `docs/PHASE_3_SPEC.md`, `docs/PHASE_3_TEST_PLAN.md`, `docs/PHASE_3_ACCEPTANCE.md`, a reconciliation section in `docs/operations.md` with an example, and Phase 3 rows in `docs/traceability.md`.
- **Version.** Package version is 0.3.0.
- **Observable changes to Phase 2 behaviour** (spec section 10): new journals are version 3; `migrate` ends at version 3; `proxy` and `journal init` refuse version 2 until migrated; `verify` prints I13 to I16. Phase 2 tests that asserted version 2 were updated, and the difference is recorded in the acceptance record (P3-71).
- **Known gaps.** Every open, including the three new commands, still raises the fencing epoch (read-only inspection is deferred, UD-13). `transactions.state = 'CLOSED'` is still never written (UD-14). No automatic probe, replay or compensation exists. The local run was Linux only: macOS and the other Python versions were left to CI on pull request #5, which has since been merged (see that PR's CI run). The optional power-loss harness was not run. Decisions UD-2, UD-13 to UD-15 and UD-23 to UD-29 are adopted under the recommended option by owner instruction 2026-12-06; the owner has not reviewed each one.

The detail follows.

### Schema version 3

- A new journal is created at schema version 3. Version 3 differs from version 2 in two places only: the `schema_meta.schema_version` check is 3, and the `journal_events.event_type` check also accepts `OPERATOR_RESOLVED`. No new table, index or trigger.
- `migrate` is a table of steps (1 to 2, 2 to 3) and runs every step from the source version in one transaction, with one backup named after the source version. On a version 3 journal it only adopts (epoch + 1) and prints that nothing needs migrating.
- A journal that declares a version above 3 is refused without being modified.

### Reconciliation

- `resolve` refuses, with exit 2 and one `rewind:` line, a missing call, a call under another `--tx`, a call that is not `IN_DOUBT`, a wrong evidence rule, a bad note (1 to 2000 characters, no control characters) and a second decision without `--supersede`.
- Restart classification ignores resolved calls and does not reclassify them. Nothing is sent to an upstream by any of the new commands.

### Phase 2: durable journal (version 0.2.0)

In plain words: the journal can now be upgraded, survives a crash with every unfinished call marked `IN_DOUBT`, says what it can and cannot promise about durability, and fails cleanly on damage. REWIND still makes no exactly-once claim, never re-sends or retries, and resolves nothing.

- **Upgrade.** New journals are schema version 2. `rewind journal migrate --db PATH` upgrades a version 1 journal after writing and verifying a backup. There is no downgrade. See `docs/migration.md`.
- **After a crash.** `rewind proxy` marks calls an earlier process left unfinished as `IN_DOUBT` before the upstream starts and prints how many. See `docs/operations.md`.
- **Durability.** `synchronous=FULL` is mandatory, macOS also sets `fullfsync`, and `rewind report schema` shows the effective settings. Power-loss durability depends on the storage and is not claimed. See `docs/durability.md`.
- **Damage.** SQLite errors and a damaged or foreign file end in one `rewind:` line with exit 2 instead of a traceback. A `-wal` file with content is never bootstrapped over.
- **Docs.** New `docs/durability.md`, `docs/migration.md` and `docs/PHASE_2_ACCEPTANCE.md`. The acceptance record says which results are from the local Linux run and which are from CI, and lists the tests skipped on macOS as skipped.
- **Version.** Package version is 0.2.0 and the package description no longer says phase 1 only.
- **Known gaps.** The optional power-loss harness (P2-54) was not run. Read-only inspection is deferred, so `verify` and `report schema` still raise the epoch. CI result: [run 47568194616](https://github.com/Marouane2005/rewind/actions/runs/47568194616) on `main` at 540d05b passed on all 7 jobs (Linux 3.11, 3.12, 3.13; macOS arm64 and x86_64 on 3.12). 14 Linux-only tests are skipped on macOS. The measured `F_FULLFSYNC` cost is not recorded.

The detail follows.

### Schema version 2

- A new journal is created at schema version 2. Version 2 adds the `RESTART_IN_DOUBT` event type and moves the `schema_meta` version check to 2; the object inventory is unchanged (9 tables, 8 triggers, 4 indexes).
- `rewind journal migrate --db PATH` upgrades a version 1 journal. It writes and verifies a backup next to the journal first (it refuses to run if the backup name already exists), migrates in one transaction, verifies the result as version 2 and prints the backup path. There is no downgrade.
- `rewind proxy` and `rewind journal init` refuse a version 1 journal and name the migrate command. `rewind journal verify` and `rewind report schema` still open one and report `migration_required`.
- A journal that declares a newer schema version than this build supports is refused without being modified.
- A Phase 1 build reports a version 2 journal as a DDL fingerprint mismatch. This is expected.

### Restart classification

- `rewind proxy` now classifies unfinished tool calls at start, in a separate fenced write after adoption and before the upstream starts. Every row left in `INTENT_RECORDED`, `FORWARDED` or `CANCEL_REQUESTED` by a previous lease holder becomes `IN_DOUBT` with one `RESTART_IN_DOUBT` event. It sends nothing upstream, never retries and resolves nothing. A second start changes nothing. A failure exits 2 before the upstream starts. One `rewind: restart classification: N row(s) set to IN_DOUBT` line goes to stderr.
- `rewind journal verify` lists violated data invariants (I1 to I5, I8) after the report. It is report-only and does not change the exit code. `verify`, `report schema` and `journal init` never classify.

### Durability and corruption

- Every SQLite error while opening, verifying or adopting a journal is classified: corruption (`SQLITE_CORRUPT`, `SQLITE_NOTADB`), operational (busy, full, I/O, permission and similar), or unclassified. The CLI prints one `rewind:` line naming the category and the SQLite error and exits 2. Damaged pages used to end in a traceback and exit 1. The database file is not modified.
- `rewind journal verify` and `rewind proxy` run `PRAGMA quick_check` inside the adoption transaction. Anything other than a single `ok` row is corruption.
- A missing or empty database next to a non-empty `<db>-wal` is no longer bootstrapped over. The check runs before SQLite can delete the WAL.
- On macOS the connection sets `PRAGMA fullfsync=ON` and refuses to open if it does not read back as 1. Linux is unchanged.
- `rewind report schema` has a `durability` section: effective PRAGMA values, the SQLite version, tmpfs status, and `power_loss_durable` (`false` on tmpfs, `null` elsewhere).
- The not-a-database message changed from `database file is not a readable SQLite database` to `journal corruption (SQLITE_NOTADB): file is not a database`.

### Fixed

- Opening a journal in an unwritable directory, or any other OS or SQLite failure while taking the lock or connecting, raised a raw traceback. It is now a `JournalError`, so the CLI prints one `rewind:` line and exits 2.
- `rewind proxy` crashed with `ValueError` when stdin or stdout was a regular file (`> replies.jsonl`), after the upstream had already started, and left that process unreaped. Regular files are now supported and the upstream is always terminated.
- `rewind COMMAND --help` printed a usage error and exited 2. It now prints help and exits 0.
- JSON logic rejected every nested array, so the documented `missing_some` operator and rules such as `{"in": [{"var": "input.currency"}, ["EUR", "USD"]]}` could not load. Arrays inside operator arguments are now literals whose elements are evaluated.
- JSON logic `all` over an empty list returned `true`. It now returns `false`, as in JsonLogic, so a rule cannot pass vacuously.
- Frames containing `NaN` or `Infinity` were accepted and re-encoded as invalid JSON. They are now parse errors, and the encoder refuses non-finite numbers.

### Added

- `examples/echo_server.py`, a stdlib-only MCP server matching `examples/contracts/echo.yaml`, and `examples/demo_client.py`, which drives the proxy in front of it and prints the journal.
- Tests for the CLI, journal open failures, journal outcomes of completed, failed, cancelled, and lost calls, the full JSON logic subset, contract cross-checks, business keys, redaction paths, and JSON-RPC classification.
- `mypy --strict` over `src/`, wider ruff rules, Python 3.11 and 3.13 CI jobs, and a CI job that builds the wheel and runs the installed CLI.

### Changed

- Package metadata uses the SPDX `license = "Apache-2.0"` form. The license is unchanged.
- CI runs on every push and pull request.

### Phase 1 hardening (merged in `8a80384`)

- Journal state changes are one fenced transaction: `BEGIN IMMEDIATE`, the epoch check, a conditional update, and the event insert. A mismatched state appends no event and raises `StateTransitionError`.
- `RESPONSE_OBSERVED` is recorded only after `FORWARDED` commits for that call. A failed evidence write is not reported as completion; the client gets `-32603` / `EVIDENCE_NOT_RECORDED`, and the row stays non-terminal when the follow-up `IN_DOUBT` write commits.
- Darwin `statfs` layout is cited to XNU `bsd/sys/mount.h` tag `xnu-11215.81.4`. CI runs `ubuntu-latest` (x86_64), `macos-15` (arm64), and `macos-15-intel` (x86_64).
- P1–P9, P11–P21, and D1–D6 are UNRESOLVED / SPECIFICATION DETAIL MISSING.
- Intel `fstatfs` is bound as `fstatfs$INODE64` (or `fstatfs64` when that is the exported 64-bit entry). The plain symbol is the legacy 32-bit-inode struct. arm64 keeps plain `fstatfs`, which is the only 64-bit form there.
- A failed `RESPONSE_OBSERVED` write whose `IN_DOUBT` follow-up also fails leaves the row `FORWARDED`, returns `-32603` / `EVIDENCE_NOT_RECORDED`, and does not forward the upstream result. A rewritten `CHECK` clause fails schema verification.
- Downstream oversized input while a tool call is pending returns `-32600` and then `-32014`, and the journal row stays `IN_DOUBT`. A live Linux overmount is selected by the directory fd's mount id. An upstream that ignores `SIGTERM` is reaped with `SIGKILL` after one second.

Phase names from here:

| Phase | Name |
| --- | --- |
| 0 | Research |
| 1 | MCP proxy |
| 2 | Durable journal |
| 3 | Reconciliation |
| 4 | Deterministic chaos benchmark |
| 5 | Verified compensation |
| 6 | Release |

Phase 2 is implemented in this release. Phases 3 to 6 are not started.

## 0.1.0 — cb2535b

Phase 1 MCP proxy: stdio proxy pinned to MCP `2025-11-25`, Linux and macOS filesystem checks, and the local SQLite journal used by that proxy. No exactly-once claim. No recovery, retry, reconciliation, or compensation execution.
