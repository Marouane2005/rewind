# REWIND Phase 5 — Acceptance and Test Plan

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Nothing here is a claim that a test passed: the results will be in `docs/PHASE_5_ACCEPTANCE.md` (not written yet; step 4).
Revision: 2026-12-09. Decisions are adopted under their Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Specification: `docs/PHASE_5_SPEC.md` (requirements `P5-R<n>`, invariants `I<n>`, constraints `C<n>`, decisions `UD-<n>`).
Baseline: `main` at `6395c2c` (Phase 4 merged, version 0.4.0, schema version 3).

Decisions the tests depend on (spec section 13): UD-45 additive schema v4 (`compensation_events`, set-once snapshot trigger); UD-46 operator-run only; UD-47 optional `compensation` block, no chains; UD-48 partial non-monetary as derived status; UD-49 `path | const | logic` mapping; UD-50 outcome from contract rules, else `IN_DOUBT`; UD-51 `--source FILE` hash-checked; UD-52 `COMP_*` resolution vocabulary; UD-53 supplement writes an adjustment and an event; UD-54 `run` exit codes. UD-24 and UD-25 from Phase 3 apply.

## 1. Principles

- Tests come first: each test is written failing, then the behaviour is added. A test names its ID in the function name or docstring.
- Phase 3 and Phase 4 tests that pin "version 3" are updated to 4 or parametrised by source version (spec section 10). The intent of each is kept and no assertion about refusal, rollback, backup or fencing is weakened.
- No exactly-once claim is made by any test or document. P5-49 checks the denial is present.
- **Never re-sent** is checked by the receipt log of the fake upstream (H2): the number of `tools/call` receipts, not a state read from the journal.
- Real subprocesses only where a row says so (`run` against the fake upstream, kill points, concurrency, real disk-full). Everything else is in-process or a single CLI call.
- A skipped test says why. A Linux-only test skips on macOS with a reason. Nothing is reported as passed that did not run (C15).
- "Nothing written" for a refusal means: no new `compensation_calls`, `compensation_events`, `compensation_adjustments` or `operator_resolutions` row, `tool_calls` and `journal_events` digests equal; the epoch may have risen by one when the journal was opened, and not otherwise.
- No test uses wall-clock races. Timeouts are driven by fake-upstream hooks (a reply that never comes, an exit, a reply after the deadline) with a small `--timeout-ms`.

## 2. Platforms

| Code | Runner | Architecture |
| --- | --- | --- |
| L | `ubuntu-latest` (Python 3.11, 3.12, 3.13) | x86_64 |
| MA | `macos-15` (Python 3.12) | arm64 |
| MI | `macos-15-intel` (Python 3.12) | x86_64 |
| All | L, MA, MI | |

These are the CI jobs of `.github/workflows/ci.yml`. Step 1 has no code and ran no new test.

## 3. Test harness (test code only)

H1 (launcher with kill/raise at named points), H2 (receipt-logging fake upstream), H3 (invariant checker), H4 (snapshots), H5 and H9 (v1 and v2 builders), H8 (`IN_DOUBT` call builder) and H10 (output corpus) are reused. No production test hook is added. New:

| ID | Component | Purpose |
| --- | --- | --- |
| H11 | v3 fixture builder | A v3 journal from the frozen `schema_v3.sql`, with calls in every eligibility class (below), so migration starts from v1, v2 and v3. |
| H12 | Eligibility fixtures | Calls through the `Journal` API: `RESPONSE_OBSERVED` (result), `RESPONSE_OBSERVED` (error), `INTENT_RECORDED`, `FORWARDED`, `CANCEL_REQUESTED`, `IN_DOUBT` unresolved, resolved `CONFIRMED_APPLIED`, `CONFIRMED_NOT_APPLIED`, `ACCEPTED_UNKNOWN`, and a superseded pair. Each has its source file (input, result) so hashes match. |
| H13 | Compensation contracts | Contract texts with a non-monetary block, a monetary block, a `partial_rule` block, and a mapping that uses `path`, `const` and `logic`. |
| H14 | Fake upstream behaviours | Extends H2 only in `tests/support/fake_upstream.py`: reply success, error, `isError`, an unclassifiable result, a float amount, a partial amount, an amount above target, a reply that never comes, an exit mid-call, a reply after a gate file appears. |
| H3+ | Checker extension | I17 to I24 (spec P5-R20); strict mode runs after every valid-state test; self-test P5-58. |

## 4. Crash points

Phase 2 crash points CP1 to CP8 and Phase 3 RP1 to RP3 are unchanged. Phase 5 adds points on the run and write paths, driven by H1 **kill** and **raise**:

| Point | Location | Required state after restart |
| --- | --- | --- |
| KP1 | `run`, inside the intent transaction before `COMMIT` | Row still undispatched `PLANNED`, no intent event; nothing sent |
| KP2 | After the intent `COMMIT`, before `COMPENSATION_FORWARDED` | `COMPENSATION_IN_DOUBT` after classification; nothing sent (receipt log) |
| KP3 | After `FORWARDED`, before the bytes are written | `IN_DOUBT`; receipt log shows zero `tools/call` |
| KP4 | After the bytes are written, before the response is read | `IN_DOUBT`; at most one `tools/call` receipt |
| KP5 | Inside the outcome transaction, before `COMMIT` | `IN_DOUBT` (row and event both absent from the outcome write) |
| KP6 | After the outcome `COMMIT`, before the CLI prints | Outcome row and event present |
| KP7 | `resolve` and `supplement`, inside the transaction before `COMMIT` | Nothing written; row, resolution and adjustment counts unchanged |

## 5. Tests

### 5.1 Schema v4, version gate, migration (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P5-01 | P5-R4 | UD-45 | `rewind journal init` on a new path. | Exit 0; version 4; 10 tables, 10 triggers, 5 indexes, 25 objects; v4 verification passes; epoch 1; H3 strict. The `compensation_events` text equals spec section 8. | All |
| P5-02 | P5-R4 | UD-45 | Compare `schema.sql` (v4) with the frozen `schema_v3.sql`, and `schema_v3.sql` with the v3 text at `6395c2c`. | v3 text identical to the old file. v4 differs only in the `schema_meta` CHECK, the new table, its index and two triggers, and the replaced snapshot trigger. | All |
| P5-03 | P5-R4 | UD-45 | `UPDATE` and `DELETE` on `compensation_events`. | Both refused by trigger. Unknown event type, bad evidence kind, bad hash length, bad currency refused by CHECK; a missing parent refused by the foreign key. | All |
| P5-04 | P5-R4 | UD-45 | Repeat the spec section 1.4 probe on the v3 text; then on v4. | v3: the five refusals and one acceptance of section 1.4 reproduce. v4: a monetary row `PLANNED` with NULL snapshot sets state and snapshot once (`COMPENSATION_PARTIAL`, reversed 400 of 1000); a second change to any snapshot column is refused; an adjustment of 600 is then accepted. | All |
| P5-05 | P5-R4 | UD-45 | Set-once edge cases on v4. | A partial snapshot (some columns NULL) is refused by the existing CHECK; a snapshot inserted complete at `INSERT` still works; updating `state` alone never touches the trigger; the three Phase 1 trigger tests for adjustments pass unchanged. | All |
| P5-06 | P5-R5 | | v1, v2 and v3 journals given to `proxy`, `journal init|in-doubt|resolve`, `compensation plan|run|resolve|supplement|list`, `report reconciliation|compensation`. Then `verify` and `report schema` on each. | The first group exits 2 with one `rewind:` line naming `rewind journal migrate`; nothing written; no upstream is started. The last two open and report `migration_required: true`. | All |
| P5-07 | P5-R5 | | A "version 5" journal built in test code; every command and `migrate`. Then a Phase 4 build (`6395c2c`, separate virtual environment) runs `journal verify`, `report schema`, `proxy` on a v4 copy. | Exit 2, unsupported-version text, journal unmodified, no backup. The Phase 4 build refuses with the copy's SHA-256 unchanged. | L (second part), All (first) |
| P5-08 | P5-R4 | | Tamper each new object in a v4 journal (drop the table, change a CHECK, drop one trigger, restore the v3 snapshot trigger, rename the index). | Each is a DDL fingerprint mismatch, `JournalCorruptionError`, exit 2, nothing repaired. | All |
| P5-09 | P5-R4 | | `compensation_calls`, `compensation_adjustments`, `operator_resolutions`, `tool_calls`, `journal_events` DDL in v4. | Byte-identical to v3 (canonical form). | All |
| P5-10 | P5-R6 | UD-25 | `migrate` on the H11 v3 fixture. | Exit 0; backup `<db>.v3-backup-<UTC>-e<E>` mode `0600`, verifies as v3, same rows; result verifies as v4; epoch E+1; every pre-existing table's rows equal; `applied_at` overwritten; H3 strict. | All |
| P5-11 | P5-R6 | UD-25 | `migrate` on the H9 v2 fixture and on the H5 v1 fixture. | One backup named after the source version, verified as that version; one command ends at v4; no intermediate version visible to a second connection; H3 strict. | All |
| P5-12 | P5-R6 | | Compare the journals migrated in P5-10 and P5-11 with a fresh v4 journal. | Identical fingerprints, columns, foreign keys and indexes for every object. | All |
| P5-13 | P5-R6 | UD-7 | `migrate` with a file, a directory and a dangling link at the backup name. | Exit 2 before any write; nothing replaced or followed; a leftover `*.tmp` is named and not deleted. | All |
| P5-14 | P5-R6 | | For every statement index k of the v3 to v4 transaction, and of the combined v2 to v4 and v1 to v4 transactions: H1 **raise** `OperationalError`, **raise** a constraint error, **kill**. | A verified journal at the source version, old epoch, rows unchanged; a rerun succeeds; any backup intact; H3 strict. | All |
| P5-15 | P5-R6 | | Real disk full during the backup and during the transaction (as P3-12). | Exit 2, category `operational`; journal unchanged; no partial backup published. | L |
| P5-16 | P5-R6, P5-R20 | | A v3 fixture whose `compensation_*` and `operator_resolutions` tables hold rows inserted by direct SQL; migrate; `verify`. | Rows byte-identical after migration; `verify` reports exactly the invariants they break (I17 to I23) and exits 0. Two concurrent `migrate` processes: one wins, one exits 2 busy, one backup. `migrate` on v4: "already at schema version 4", no backup. | All |

### 5.2 Contract, mapping, eligibility, write path (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P5-20 | P5-R2 | UD-47 | Load every contract in `examples/` and `tests` fixtures, and a golden set from Phase 1 to 4, with the new loader. | All load; the parsed models are equal to those from the old loader (no new field set); contract version stays 1. | All |
| P5-21 | P5-R2 | UD-47, UD-49 | Load H13 contracts with one defect each: unknown tool, self-target, chain, read-effect tool, empty arguments where a schema needs fields, argument with two of `path|const|logic`, root other than `input|output`, wildcard, logic over the limits, `partial_rule` with `monetary`, bad currency, exponent 19, `reversed_amount_path` under `$.input`, unknown key, non-string types. | Each raises `CompensationContractError` (a `ContractError`) with one line; no partial load; the valid variants load. | All |
| P5-22 | P5-R3 | UD-49 | `derive_compensation_request` on H13 for `path`, `const`, `logic`, nested values, missing path, `null`. Run it twice, in two processes, with `PYTHONHASHSEED` differing. | Equal requests and equal hashes; a missing path is an error, not a silent `None`; no I/O (checked by running with the clock and environment patched to raise). | All |
| P5-23 | P5-R3 | | Derived arguments that fail the compensating tool's `input_schema` or `rules`. | Refusal at plan time with the loader's validation message; nothing written. | All |
| P5-24 | P5-R7 | | The eligibility matrix of H12. | Eligible: `RESPONSE_OBSERVED` (result) and `IN_DOUBT` + `CONFIRMED_APPLIED`. Refused (exit 2 text names the reason): every other row, a read tool, a tool with no block, an `error` observed payload. A superseding `CONFIRMED_NOT_APPLIED` makes the formerly eligible call refused at once. | All |
| P5-25 | P5-R8 | UD-51 | Source file checks: input hash mismatch, result hash mismatch, error source, missing result for a `RESPONSE_OBSERVED` call, result for an `IN_DOUBT` call without `--attest-output`, oversized, non-UTF-8, over-deep, duplicate keys. | Each refused before any write; the message names which check failed and never echoes content; with `--attest-output` the plan event's `detail` records `output_attested`. | All |
| P5-26 | P5-R9 | UD-45 | `plan` library call on an eligible call, monetary and non-monetary; then each refusal: earlier compensation `PLANNED(dispatched)`, `IN_DOUBT`, `COMPLETE`, `PARTIAL`; float, string, bool and negative target. | One row (undispatched `PLANNED`, monetary columns NULL) and one `PLANNED` event (hash, amount, currency, detail) in one transaction; an earlier `FAILED` or an undispatched `PLANNED` does not block; each refusal writes nothing. | All |
| P5-27 | P5-R13 | UD-50 | `classify_response` over the table in spec section 4, for both modes, including `isError`, a float amount, a negative one, an amount above target, a missing path, `partial_rule` true and false, and `success_rule` false. | Exactly the outcome in the table in each case; every unclassifiable case is `IN_DOUBT`; the function is pure. | All |
| P5-28 | P5-R10, P5-R13 | UD-45, UD-50 | Library: intent transaction, then outcome write for `COMPLETE`, `PARTIAL`, `FAILED` (monetary and non-monetary). | Intent: `dispatch_recorded = 1` and one `INTENT_RECORDED` event together, conditional (a second call, a terminal row, or another live compensation of the call is refused and writes nothing). Outcome: row and event together; snapshot set once with reversed + remaining = target; evidence `RESPONSE_CONFIRMED`; I17 to I24 hold. | All |
| P5-29 | P5-R12 | | Rows `PLANNED` with `dispatch_recorded` 1 and rows with 0, left by a previous lease holder; call `classify`. Also run it at the start of `run` and `resolve`. | Dispatched rows become `COMPENSATION_IN_DOUBT` with one `RESTART_IN_DOUBT` event each, `resolved_at` NULL; undispatched rows are untouched; running it twice adds nothing; no upstream is contacted. | All |

### 5.3 Commands and reports (step 3)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P5-30 | P5-R1 | UD-46 | Run `proxy` sessions with compensation contracts (calls that succeed, fail, and end `IN_DOUBT`), a restart, `plan`, `list`, `resolve`, `supplement` and `report compensation`. | The receipt log of the fake upstream shows no `tools/call` beyond the calls the test itself made; no compensation row exists unless `plan` created it. | All |
| P5-31 | P5-R9, P5-R18 | | `rewind compensation plan` CLI, non-monetary and monetary, text and JSON. | Exit 0; line `planned compensation_id=... request_sha256=...`; no upstream process started (receipt log has no `started`); epoch +1. | All |
| P5-32 | P5-R9 | | The refusals of P5-24 to P5-26 through the CLI. | Each exits 2 with one `rewind:` line, no traceback, nothing written. | All |
| P5-33 | P5-R10 | UD-50, UD-54 | `run` against the fake upstream, non-monetary success. | Exit 0; exactly one `tools/call` receipt, carrying the planned arguments and no `_rewind`; state `COMPLETE`, evidence `RESPONSE_CONFIRMED`; events `PLANNED`, `INTENT_RECORDED`, `FORWARDED`, `RESPONSE_OBSERVED` in order; the intent commit precedes the receipt (fsync-order style check, as P2-47). | All |
| P5-34 | P5-R13 | UD-50 | `run`, monetary: reported amount equal to target, below target, zero, above target, float. | `COMPLETE` (exit 0), `PARTIAL` (exit 1, reversed and remaining as reported), `FAILED` (exit 1, reversed 0), `IN_DOUBT` (exit 1) for the last two; snapshot invariants hold; the minor-unit integers round-trip exactly. | All |
| P5-35 | P5-R13 | UD-50 | `run` with a JSON-RPC error reply, with `isError: true`, and with a `result` the `success_rule` rejects. | `FAILED` with `RESPONSE_CONFIRMED` for the first two; `IN_DOUBT` for the third; output says "reported by the upstream"; one receipt each. | All |
| P5-36 | P5-R11 | | `run` where the reply never comes (timeout), the upstream exits mid-call, a malformed frame arrives, and a reply arrives after the timeout. | `COMPENSATION_IN_DOUBT` with a `TRANSPORT_LOST` event; exit 1; the late reply is not recorded; exactly one `tools/call` receipt in every case. | All |
| P5-37 | P5-R10 | | `run` a second time on a dispatched row (each of `IN_DOUBT`, `COMPLETE`, `PARTIAL`, `FAILED`); `run` of an undispatched row whose call has another live compensation; `run` after the contract's block changed; after `--source` changed. | Each exits 2 with one line; no new receipt (not even `started` where refused before the upstream start); nothing written. | All |
| P5-38 | P5-R10 | | `run` where the upstream fails the handshake, discovery lacks the compensating tool, or `--timeout-ms` is out of range. | Exit 2 before the intent write; row still undispatched `PLANNED`; no `tools/call`. | All |
| P5-39 | P5-R10, P5-R12 | | Kill points KP1 to KP6 (H1 **kill**) around a `run`, then restart classification via `run` of another plan and via `proxy`. | The state in section 4 for every point; the receipt log never shows more than one `tools/call` per compensation; H3 strict. | L (kill harness), All otherwise |
| P5-40 | P5-R14 | UD-52 | `resolve` on an `IN_DOUBT` row for each decision, with `EXTERNALLY_RECONCILED` and `RESPONSE_CONFIRMED`. | One resolution row (`compensation_id` set), one `RESOLVED` event with the same evidence, and for the confirmed decisions the matching `COMPLETE`, `PARTIAL` (reversed from `--reversed-minor`, 0 < N < target) or `FAILED` row with `terminal_evidence`; `COMP_ACCEPTED_UNKNOWN` leaves `IN_DOUBT`, evidence NULL, `resolved_at` NULL. | All |
| P5-41 | P5-R14 | UD-48 | `resolve` refusals and the partial non-monetary path. | Refused: row not in doubt, terminal row, evidence missing or present against the rule, `--reversed-minor` for a non-monetary row without `partial_rule`, N out of range, bad note (UD-27 rules). With `partial_rule`: stored `FAILED` plus outcome `PARTIAL_NON_MONETARY`; the report shows `PARTIAL_NON_MONETARY`. | All |
| P5-42 | P5-R15 | UD-53 | `supplement` on a `PARTIAL` monetary row whose snapshot is target 1000, reversed 400 (a `PARTIAL` row cannot start at reversed 0): 200, then 300, then the last 100. | Each call: one adjustment and one `ADJUSTED` event; cumulative and remaining-after exact; parent row and snapshot unchanged; after the last, effective status `EFFECTIVELY_COMPLETE`, stored state `PARTIAL`. | All |
| P5-43 | P5-R15 | | `supplement` refusals and KP7. | Refused: non-monetary, not `PARTIAL`, zero, negative, float, above remaining, wrong evidence, empty note; the trigger text surfaces as one `rewind:` line; **raise** and **kill** inside the transaction leave counts unchanged. | All |
| P5-44 | P5-R16 | | `compensation list` and `report compensation`, text, markdown, JSON, with rows in every effective status; `--call` and `--tx` filters. | Totals by effective status add up; monetary totals per currency in minor units, never mixed; `PLANNED`, `DISPATCHED_UNOBSERVED` and in-doubt first; event history in `seq` order; resolutions listed; all three forms from the same data. | All |
| P5-45 | P5-R16 | | A dead run's leftover (dispatched, no outcome) seen by `list` before and after classification. | Before: `DISPATCHED_UNOBSERVED`, no write. After a `run` or `resolve` start: `IN_DOUBT`. | All |
| P5-46 | P5-R19 | | H10 corpus in notes, tool names, business keys, compensation tool names. | Text and markdown escape control characters, `|` and backticks; JSON round-trips the exact string; no argument, response, payload, source content or fence token is printed. | All |
| P5-47 | P5-R18 | | A running `proxy` (or another command) holds the journal; run each compensation command. | Fails at once with a busy-lock error, exit 2, nothing written; each success raises the epoch by one. | L, MA, MI |
| P5-48 | P5-R17 | | `report schema` and `report reconciliation` after the change; `journal in-doubt` unchanged. | Same fields as Phase 3 except `schema_version` and the `guarantees` block; compensation resolution rows stay out of the Phase 3 views; the `cli.py` help text no longer says compensation is never executed. | All |
| P5-49 | P5-R1, P5-R16 | | Search every command's output and the docs for the denial text. | Every report carries `verified_by_rewind: false` (or the sentence), `exactly_once: false`, `automatic_retry: false`, `automatic_compensation: false`; no output says "verified" about an outcome REWIND did not observe. | All |

### 5.4 Invariants (step 3)

| ID | Req | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- |
| P5-50 | P5-R20 | I17: rows with no `PLANNED` first event, or whose call was ineligible at plan time (direct SQL). | `verify` prints `invariant_violation: I17 ...`, exit unchanged. | All |
| P5-51 | P5-R20 | I18: gaps, an event after a terminal outcome, `RESOLVED` without an in-doubt event, `ADJUSTED` on a non-partial row. | I18 per finding. | All |
| P5-52 | P5-R20 | I19: `dispatch_recorded` without an intent event, an intent after `FORWARDED`, two intents. | I19. | All |
| P5-53 | P5-R20 | I20: terminal state without evidence, without `resolved_at`, evidence kind that differs from the event, `IN_DOUBT` with `resolved_at`. | I20. | All |
| P5-54 | P5-R20 | I21: snapshot sums, target different from the plan event, currency different, non-monetary row with a snapshot. | I21. | All |
| P5-55 | P5-R20 | I22: an adjustment without its event (and the reverse), a cumulative over target, an adjustment on a non-`PARTIAL` parent. | I22. | All |
| P5-56 | P5-R20 | I23: a compensation resolution row without its event, a Phase 3 decision on a compensation row, evidence rule broken, resolution on a terminal row. | I23. | All |
| P5-57 | P5-R20 | I24: two live compensations of one call. | I24. | All |
| P5-58 | P5-R20 | Checker self-test: every valid-state test of this phase leaves I17 to I24 clean; each tamper above is caught by the test-side checker too; the Phase 3 checks I13 to I16 ignore compensation rows. | All pass; no false positive on any journal built by P5-28, P5-33 to P5-43. | All |

### 5.5 Interplay and release (steps 3 and 4)

| ID | Req | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- |
| P5-60 | P5-R7 | Resolve a call `CONFIRMED_APPLIED`, plan, then supersede the call with `CONFIRMED_NOT_APPLIED`. | The plan stays as history; `run` is refused (the call is no longer eligible); I17 reports nothing because eligibility is judged at plan time. | All |
| P5-61 | P5-R12 | `rewind proxy` starts on a journal holding a dispatched `PLANNED` compensation. | One line reports how many compensations became `IN_DOUBT`; the upstream of the proxy sees no compensating call; calls are classified as before. | All |
| P5-70 | P5-R6 | Release guards: version 0.5.0 in `pyproject.toml`, `rewind.__version__` and the description; `docs/PHASE_5_ACCEPTANCE.md` has one row for every P5 id in this plan; README, CHANGELOG, `operations.md`, `contract-format.md`, `schema.md`, `migration.md` and `traceability.md` describe the phase; new docs linked from the README. | All checks pass; an id without a row fails. | All |
| P5-71 | all | Banned-term grep over `src tests docs examples README.md CHANGELOG.md`; every UD row of spec section 13 carries the adopted status text; no doc says the owner reviewed an item. | No match; every row has the text. | All |
| P5-72 | P5-R4, P5-R6 | The Phase 3 and Phase 4 test files run against the Phase 5 tree. | Only the assertions that spec section 10 lists fail before the update, none after; the difference is recorded in the acceptance record. | All |

## 6. Acceptance gate for Phase 5

Phase 5 is accepted only when all of the following hold on the final commit, recorded in `docs/PHASE_5_ACCEPTANCE.md` from actual output:

1. Every test in section 5 passes on each platform listed for it, with no unexplained skip. Linux-only tests (P5-07 second part, P5-15, P5-39) are skipped on macOS with a stated reason, and the record says they are skips, not passes.
2. The Phase 3 and Phase 4 suites pass with only the changes of spec section 10 (P5-72).
3. `ruff check`, `ruff format --check` and `mypy` pass.
4. The record lists every requirement P5-R1 to P5-R20 with its tests and status, and every decision of spec section 13.
5. Anything not run (macOS and Python 3.11/3.13 until CI has run them, the wheel smoke test) is written as not run.

## 7. What these tests cannot prove

- **That a compensation undid anything.** `COMPLETE` means the upstream's reply matched the contract's rule, or an operator said so. No test can show that the world changed, and REWIND does not try (UD-50).
- **That `FAILED` means nothing changed.** It means the upstream reported failure (spec section 4).
- **Money movement.** REWIND records minor-unit integers; the fake upstream moves nothing.
- **Power loss and device honesty.** As in Phase 2: kill tests show atomicity across process death, not durability across power loss.
- **Injected versus real errors.** P5-14 and P5-43 inject chosen errors; real disk-full is exercised for the migration only (P5-15, Linux).
- **Direct writers.** Tests that insert rows by direct SQL (P5-16, P5-50 to P5-57) simulate damage; they do not show the library prevents it.
- **Real upstreams.** The upstream is a cooperative local fake. P5-30 and P5-36 show REWIND sends nothing extra; they cannot show what an upstream does by itself.
- **macOS and other Python versions** until CI has run them, and then only what the CI evidence lists.

## 8. Traceability (requirement → tests)

| Requirement | Tests |
| --- | --- |
| P5-R1 | P5-30, P5-49 |
| P5-R2 | P5-20, P5-21 |
| P5-R3 | P5-22, P5-23 |
| P5-R4 | P5-01 to P5-05, P5-08, P5-09, P5-72 |
| P5-R5 | P5-06, P5-07 |
| P5-R6 | P5-10 to P5-16, P5-70, P5-72 |
| P5-R7 | P5-24, P5-60 |
| P5-R8 | P5-25 |
| P5-R9 | P5-26, P5-31, P5-32 |
| P5-R10 | P5-28, P5-33, P5-37 to P5-39 |
| P5-R11 | P5-36 |
| P5-R12 | P5-29, P5-39, P5-45, P5-61 |
| P5-R13 | P5-27, P5-28, P5-34, P5-35 |
| P5-R14 | P5-40, P5-41 |
| P5-R15 | P5-42, P5-43 |
| P5-R16 | P5-44, P5-45, P5-49 |
| P5-R17 | P5-48 |
| P5-R18 | P5-31, P5-47 |
| P5-R19 | P5-46 |
| P5-R20 | P5-16, P5-50 to P5-58 |
