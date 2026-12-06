# REWIND Phase 3 — Acceptance and Test Plan

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Nothing here is a claim that a test passed: the results are in `docs/PHASE_3_ACCEPTANCE.md`.
Revision: 2026-12-06. Decisions are adopted under their Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Specification: `docs/PHASE_3_SPEC.md` (requirements `P3-R<n>`, invariants `I<n>`, constraints `C<n>`, decisions `UD-<n>`).
Baseline: `main` at `540d05b` plus the documentation commit that records its CI results.

Decisions the tests depend on (spec section 13): UD-2 operator-recorded evidence only; UD-13 read-only inspection deferred (every open raises the epoch); UD-14 `CLOSED` stays unwritten; UD-15 response after `CANCEL_REQUESTED` kept; UD-23 state stays `IN_DOUBT`, resolution row plus `OPERATOR_RESOLVED` event, schema v3; UD-24 vocabulary enforced by the write path and `verify`; UD-25 `migrate` chains to the latest version; UD-26 `quick_check` at `resolve`; UD-27 note and `--supersede` rules; UD-28 `report reconciliation`; UD-29 `ACCEPTED_UNKNOWN` has NULL evidence.

## 1. Principles

- Tests come first: each test is written failing, then the behaviour is added. A test names its ID in the function name or docstring.
- Phase 2 tests that pin "version 2" are updated to version 3 or parametrised by source version (spec section 10). The intent of each is kept, and no Phase 2 assertion about refusal, rollback, backup or fencing is weakened.
- No exactly-once claim is made by any test or document. P3-49 checks the denial is present.
- Real subprocesses only where a row says so (kill points, concurrency, the frozen build, real disk-full). Everything else is in-process or a single CLI call.
- A test that is skipped says why. A Linux-only test skips on macOS with a reason. Nothing is reported as passed that did not run (C15).
- "Resolution is written" means exactly: one `operator_resolutions` row, one `OPERATOR_RESOLVED` event, `tool_calls` row byte-identical to before.
- "Nothing written" for a refusal means: no new resolution row, no new event, `tool_calls` and `journal_events` content digests equal; the epoch is allowed to have risen by one when the journal was opened, and not otherwise.

## 2. Platforms

| Code | Runner | Architecture |
| --- | --- | --- |
| L | `ubuntu-latest` (Python 3.11, 3.12, 3.13) | x86_64 |
| MA | `macos-15` (Python 3.12) | arm64 |
| MI | `macos-15-intel` (Python 3.12) | x86_64 |
| All | L, MA, MI | |

These are the CI jobs of `.github/workflows/ci.yml`. Step 1 has no code and ran no new test.

## 3. Test harness (test code only)

Phase 2 components H1 (launcher with kill/raise at named points), H2 (receipt-logging fake upstream), H3 (invariant checker through a `mode=ro` connection), H4 (snapshot utilities), H5 (frozen v1 builder) and H7 (client transcript) are reused. No production test hook is added. New:

| ID | Component | Purpose |
| --- | --- | --- |
| H8 | `IN_DOUBT` fixture builder | Journals holding `IN_DOUBT` rows of every origin: CP2, CP3, CP4, CP5 and CP8 from real killed sessions (Phase 2 crash helpers), `TRANSPORT_LOST` from an upstream exit, and rows in every other state built through the `Journal` API. |
| H9 | v2 fixture builder | Builds a v2 journal from the frozen `schema_v2.sql` with the same rows as H8, so migration starts from v2 as well as from v1 (H5). |
| H3+ | Checker extension | Adds I13 to I16 and the amended I3 and I4 (spec section 7). Strict mode runs after every valid-state test. Self-test: P3-58. |
| H10 | Output corpus | Strings with control characters, ANSI escape sequences, newlines, `|`, backticks, NUL and long text used in notes, tool names and business keys. |

## 4. Crash points

Phase 2 crash points CP1 to CP8 (`docs/PHASE_2_TEST_PLAN.md` section 4) are unchanged. Phase 3 adds two points on the resolve path, driven by H1 **kill** and **raise**:

| Point | Location | Required state after restart |
| --- | --- | --- |
| RP1 | Inside the resolve transaction, after the `operator_resolutions` INSERT, before the event INSERT | Neither row nor event; call unchanged |
| RP2 | After the event INSERT, before `COMMIT` | Neither row nor event; call unchanged |
| RP3 | After `COMMIT`, before the CLI prints | Row and event both present |

## 5. Tests

### 5.1 Schema, version gate, migration (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P3-01 | P3-R2 | UD-23 | `rewind journal init` on a new path. | Exit 0; `schema_version = 3`; 9 tables, 8 triggers, 4 indexes, 21 objects; v3 verification passes; epoch 1; H3 strict. | All |
| P3-02 | P3-R2 | UD-23 | Compare the text of `schema.sql` (v3) with `schema_v2.sql`. | The only differences are the `schema_meta` CHECK and the `event_type` list; `tool_calls`, `operator_resolutions`, indexes and triggers are identical. | All |
| P3-03 | P3-R3 | | A v2 journal (H9) is given to `proxy`, `journal init`, `journal in-doubt`, `journal resolve`, `report reconciliation`. | Each exits 2 with one `rewind:` line that names `rewind journal migrate`; no traceback; nothing written; for `proxy`, no upstream is started. | All |
| P3-04 | P3-R3 | | The same five commands on a v1 journal (H5). Then `journal verify` and `report schema` on v1 and v2. | The five refuse as in P3-03. The last two open, report `migration_required: true` and exit 0 (they adopt and raise the epoch as before). | All |
| P3-05 | P3-R3 | | A "version 4" journal built in test code. Every command above and `migrate`. | Exit 2, `UnsupportedSchemaVersionError` text, journal not modified, no backup. | All |
| P3-06 | P3-R3 | UD-17 pattern | Install the Phase 2 build (`540d05b`) in a separate virtual environment. Run its `journal verify`, `report schema` and `proxy` on a v3 journal copy. | It refuses (unsupported schema version, exit 2) and the copy's SHA-256 is unchanged. | L |
| P3-07 | P3-R4 | UD-25 | `migrate` on the H9 v2 fixture. | Exit 0; backup `<db>.v2-backup-<UTC>-e<E>` exists, mode `0600`, verifies as v2 and holds the same rows; result verifies as v3; epoch E+1; unchanged-table digests equal; `applied_at` overwritten; H3 strict. | All |
| P3-08 | P3-R4 | UD-25 | `migrate` once on the H5 v1 fixture. | One backup named `.v1-backup-`, verified as v1; the journal ends at v3 in a single command; no intermediate v2 state is ever visible to a second connection; H3 strict. | All |
| P3-09 | P3-R2, P3-R4 | | Compare the journals migrated in P3-07 and P3-08 with a freshly created v3 journal. | Identical fingerprints, columns, foreign keys and indexes for every object. | All |
| P3-10 | P3-R4 | UD-7 | `migrate` with a file, a directory and a dangling link at the backup name. | Exit 2 before any write, nothing replaced or followed; for a leftover `*.tmp` the next run names it on stderr and deletes nothing. | All |
| P3-11 | P3-R4 | | For every statement index k of the v2 to v3 transaction, and again of the combined v1 to v3 transaction: H1 **raise** `OperationalError`, **raise** a constraint error, and **kill**. | Journal is a verified journal at the source version, old epoch, rows unchanged; a rerun succeeds; the backup, if it exists, is intact; H3 strict. | All |
| P3-12 | P3-R4 | | Real disk full inside an unprivileged user and mount namespace during the backup and during the migration transaction (as P2-66, P2-74). | Exit 2, migration error with category `operational`; journal unchanged; no partial backup published. | L |
| P3-13 | P3-R4 | | Two `migrate` processes on the same v2 fixture, synchronised. | One succeeds; the other exits 2 with a busy-lock error; one backup. | All |
| P3-14 | P3-R4 | | `migrate` on a v3 journal. | Exit 0, "already at schema version 3", no backup, epoch + 1. | All |
| P3-15 | P3-R4, P3-R12 | | A v2 fixture whose `operator_resolutions` holds rows inserted by direct SQL; migrate; `verify`. | Rows byte-identical after migration. `verify` reports exactly the invariants those rows break (I13 to I16) and exits 0. | All |

### 5.2 Resolve (step 2)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P3-20 | P3-R5, P3-R6, P3-R8 | UD-23 | A real killed session leaves a CP4 row; restart classifies it; `resolve` with `CONFIRMED_APPLIED`, `EXTERNALLY_RECONCILED` and a note. | Exit 0, printed line has the `resolution_id`; one row (decision, evidence, note, `compensation_id` NULL); one `OPERATOR_RESOLVED` event at `seq` = previous + 1 with the same `evidence_kind`, `payload_sha256` NULL, same `created_at`; `tool_calls` row byte-identical; the earlier events unchanged; H3+ strict. | All |
| P3-21 | P3-R5 | UD-24, UD-29 | All valid decision and evidence combinations: the two confirmed decisions with each evidence value; `ACCEPTED_UNKNOWN` without evidence. | Each writes one row and one event. For `ACCEPTED_UNKNOWN` the row and the event evidence are NULL. | All |
| P3-22 | P3-R5, P3-R7 | UD-27, UD-29 | `ACCEPTED_UNKNOWN` with `--evidence`; each confirmed decision without `--evidence`; an unknown decision; empty and whitespace-only note; a note of 2001 characters; each control character U+0000 to U+001F and U+007F in a note; a note of exactly 2000 characters. | The invalid ones: exit 2, one `rewind:` line (argparse usage error for the unknown decision), nothing written. The 2000-character note succeeds. | All |
| P3-23 | P3-R7 | | `resolve` on a call in each non-`IN_DOUBT` state: `RESPONSE_OBSERVED` (real session) and `INTENT_RECORDED`, `FORWARDED`, `CANCEL_REQUESTED` (Journal API, live transaction). | Each exit 2, one `rewind:` line that names the state, nothing written. | All |
| P3-24 | P3-R7 | | An unknown `call_id`; a `call_id` that exists under another `--tx`; a missing `--tx`. | Exit 2, one line (usage error for the missing option), nothing written. | All |
| P3-25 | P3-R8 | UD-27 | `resolve` twice: without and with `--supersede`; then a third resolution. | The second without the flag is refused (exit 2, nothing written). With it, a new row and event are appended, earlier rows byte-identical, `resolution_id` ascending; the current resolution is the highest id in `in-doubt` and in the report. | All |
| P3-26 | P3-R8 | | Direct SQL `UPDATE` and `DELETE` on `operator_resolutions` and `journal_events` from a raw connection. | Each is rejected by the triggers (`append-only`); row counts unchanged. | All |
| P3-27 | P3-R6 | | H1 **raise** and **kill** at RP1, RP2 and **kill** at RP3. | RP1 and RP2: after restart neither row nor event, call unchanged, a retry of `resolve` succeeds; RP3: both present; H3+ strict in all three. | All |
| P3-28 | P3-R6, P3-R16 | | (a) In-process: another writer takes over the lease row (new epoch and token) before the write; `after_fence` records whether the body ran. (b) A proxy holds the lease; run `resolve`. (c) Replace `<db>.lock` between open and write. | (a) `FencingError` before the body, nothing written. (c) `LeaseError` (lock identity), nothing written. (b) exit 2 with the busy-lock error at once, nothing written. | All |
| P3-29 | P3-R6 | UD-26 | Corrupt a leaf page that schema verification does not read (as P2-32), then `resolve`. | Exit 2 with `journal corruption: PRAGMA quick_check`, nothing written. `in-doubt` and `report reconciliation` do not run `quick_check` (UD-26); the test asserts that none of the three repairs or writes anything beyond the epoch. | All |
| P3-30 | P3-R7 | | H1 **raise** SQLite errors (busy, full, I/O, constraint, corrupt, not-a-database) inside `resolve`, `in-doubt` and `report reconciliation` (as P2-81 to P2-84). | Each ends in one classified `rewind:` line, exit 2, no traceback; `resolve` leaves nothing written. | All |
| P3-31 | P3-R1, P3-R14 | UD-2 | Resolve a CP3 row and a CP4 row with an H2 upstream receipt log; then run `in-doubt`, the report and a new proxy session. Inspect the CLI's options and imports. | The receipt log gains no `tools/call` for either call at any point; `resolve` accepts no upstream, contract or command option; the resolve path does not import the proxy transport. | All |
| P3-32 | P3-R14 | UD-15 | After resolving some rows, start a proxy twice with other pending rows present. | Classification counts only the other rows; resolved rows get no event and no state change; no row gets a second `RESTART_IN_DOUBT`; H3+ strict. | All |

### 5.3 Commands and reports (step 3)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P3-40 | P3-R9 | UD-23 | `in-doubt` in text, json and markdown on an H8 journal with resolved and unresolved calls; then with `--include-resolved`. | Default lists only unresolved. Every field of P3-R9 is present and correct; order is by `created_at` then row order; `--include-resolved` adds the current resolution and the count. JSON parses and has the documented keys. | All |
| P3-41 | P3-R9 | | `in-doubt` when nothing is unresolved, and on a journal with no calls. | Exit 0 and one plain line in text; empty list in json. | All |
| P3-42 | P3-R9, P3-R13 | | Read the three formats for a `CALL_ID_FALLBACK` call and for each other trust level. | The trust is printed next to the key. For `CALL_ID_FALLBACK` the text says the key identifies the JSON-RPC call only. The closing sentence and `verified_by_rewind: false` are present. No argument value, payload or fence token appears. | All |
| P3-43 | P3-R9, P3-R15 | UD-15 | `in-doubt` over each origin in H8, including a response after `CANCEL_REQUESTED`. | `last_event` and `cancel_requested` are correct for CP2, CP3, CP4, CP5, CP8, upstream exit and evidence-write failure. | All |
| P3-44 | P3-R11 | UD-28 | `report reconciliation` over a journal with unresolved calls, each decision, and superseded rows. | Counts by decision use the current resolution; `unresolved + resolved = in_doubt_total`; superseded count is the number of non-current rows; per-transaction totals add up to the overall totals. | All |
| P3-45 | P3-R11 | | The history section in three formats. | Every row appears in `resolution_id` order with the current one marked; notes are shown; `ACCEPTED_UNKNOWN` is listed as resolved without an established outcome. | All |
| P3-46 | P3-R13 | H10 | Notes, tool names and business keys from the corpus through `in-doubt` and `report reconciliation`. Notes with control characters are planted by direct SQL, because the write path refuses them. | Text and markdown contain no raw control character, no escape character and no unescaped `|` in a table cell; JSON round-trips the exact string. | All |
| P3-47 | P3-R16 | UD-13 | Run each of `in-doubt`, `resolve`, `report reconciliation` on a journal; compare H4 digests and the epoch. | Epoch rises by exactly 1 per command; no other row changes except the resolution row and event for `resolve`; each fails at once with a busy-lock error while a proxy holds the lease. | All |
| P3-48 | P3-R11 | UD-28 | Golden comparison of `report schema` in all formats before and after Phase 3. | Identical except the `schema_version` value (`phase: 1` is unchanged). | All |
| P3-49 | P3-R1 | | Read `guarantees` in every report format, and scan the new documents. | `exactly_once`, `automatic_retry` and `compensation_execution` are false; every line of the new documents that names the exactly-once phrase says REWIND does not provide it (the Phase 2 scan, extended). | All |

### 5.4 Verify invariants (step 3)

Each test builds a journal with exactly one violation through direct SQL and asserts that the set from H3+ **equals** the expected set (as P2-37), and that `rewind journal verify` prints the same findings.

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P3-50 | P3-R12 | UD-12 | `verify` on a healthy v3 journal that has resolutions and supersessions. | `invariants: ok`, exit 0. | All |
| P3-51 | P3-R12 | | An `OPERATOR_RESOLVED` as the last event after an `IN_DOUBT` history while the row says `RESPONSE_OBSERVED`, with its resolution row. | `{I3, I13}` for that call (the row on a call that is not `IN_DOUBT` is I13; the event alone would be I3). | All |
| P3-52 | P3-R12 | | `OPERATOR_RESOLVED` after `FORWARDED` with no `IN_DOUBT` event before it; and two `FORWARDED` events in a row (the repeat is still illegal). | `{I4}` for the first; `{I4}` for the second. | All |
| P3-53 | P3-R12 | | A resolution row whose call is in each of the four non-`IN_DOUBT` states (no event can pair with it without also breaking I3 or I4). | `{I13, I16}` per call. | All |
| P3-54 | P3-R12 | UD-24 | A resolution row with `decision = 'MAYBE'` and a paired event on an `IN_DOUBT` call. | `{I14}`. | All |
| P3-55 | P3-R12 | UD-24, UD-29 | `ACCEPTED_UNKNOWN` with evidence; each confirmed decision with NULL evidence; each with a paired event on an `IN_DOUBT` call. | `{I15}` per row. | All |
| P3-56 | P3-R12 | | A resolution without its event; an event without its row; mismatched evidence between the pair; an event with a payload hash. | `{I16}` for each of the first three; `{I5}` and `{I16}` for the last. | All |
| P3-57 | P3-R12 | UD-12 | `verify` on each journal of P3-51 to P3-56. | Exit 0 every time; no row changed except the epoch; the finding lines are printed. | All |
| P3-58 | P3-R12 | | H3+ self-test over a journal built for each invariant, and over journals of P3-20 to P3-25. | Strict mode passes on the valid ones and fails on each invalid one with the expected id. | All |

### 5.5 UD-15, documentation and release

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P3-60 | P3-R15 | UD-15 | `notifications/cancelled` for a forwarded call, then the upstream replies. | The client receives `-32603` `EVIDENCE_NOT_RECORDED`; the call is `IN_DOUBT` with events `INTENT_RECORDED, FORWARDED, CANCEL_REQUESTED, TRANSPORT_LOST`; no `RESPONSE_OBSERVED`; `in-doubt` shows `cancel_requested`; `resolve` works on it. | All |
| P3-61 | P3-R15 | UD-15 | A cancellation that commits between the intent write and the dispatch write. | Same journal state and client error as P3-60. The test asserts only the journal and the client outcome. Whether the request reached the upstream is read from the receipt log and is not assumed. | All |
| P3-70 | P3-R18, P3-R19 | | Release guards: version 0.3.0 in `pyproject.toml`, `rewind.__version__` and the description; `docs/PHASE_3_ACCEPTANCE.md` has one row for every P3 id in this plan; README and CHANGELOG describe the commands, UD-15 and the known gaps; new docs are linked from the README. | All assertions hold; the acceptance record has no `pass` for a test that did not run. | All |
| P3-71 | P3-R3, P3-R19 | | The Phase 2 test files run against the Phase 3 tree. | Only the assertions that spec section 10 lists fail before the update. After it, none fails. The difference is recorded in the acceptance record (as note 1 of Phase 2). | All |

## 6. Acceptance gate for Phase 3

Phase 3 is accepted only when all of the following hold on the final commit, recorded in `docs/PHASE_3_ACCEPTANCE.md` from actual CI output:

1. Every test in section 5 passes on each platform listed for it, with no unexplained skip. Linux-only tests (P3-06, P3-12) are skipped on macOS with a stated reason, and the record says they are skips, not passes.
2. The Phase 2 suite passes with only the changes of spec section 10 (P3-71).
3. `ruff check`, `ruff format --check` and `mypy` pass.
4. The record lists every requirement P3-R1 to P3-R19 with its tests and status, and every decision of spec section 13.
5. Anything not run is written as not run.

## 7. What these tests cannot prove

- **That an outcome is true.** A resolution is an operator's statement. No test can show that `CONFIRMED_APPLIED` matches the world, and REWIND does not try (UD-2).
- **Power loss and device honesty.** As in Phase 2: process kills show atomicity and consistency across process death, not durability across power loss.
- **Injected versus real errors.** P3-11, P3-27 and P3-30 inject chosen errors. Real disk-full is exercised for the migration (P3-12, Linux). Real I/O errors are not.
- **Direct writers.** A process that writes the SQLite file without the library bypasses the fence. Tests that insert rows by direct SQL (P3-15, P3-50 to P3-56) simulate damage and do not show the library prevents it.
- **Real upstreams.** The upstream is a cooperative local fake. P3-31 shows REWIND sends nothing; it cannot show what an upstream does by itself.
- **macOS and other Python versions** until CI has run them, and then only what the CI evidence lists.
- **Terminal behaviour.** P3-46 checks the bytes written, not how a given terminal renders them.

## 8. Traceability (requirement → tests)

| Requirement | Tests |
| --- | --- |
| P3-R1 | P3-31, P3-49 |
| P3-R2 | P3-01, P3-02, P3-09, P3-15 |
| P3-R3 | P3-03, P3-04, P3-05, P3-06, P3-71 |
| P3-R4 | P3-07 to P3-15 |
| P3-R5 | P3-20, P3-21, P3-22 |
| P3-R6 | P3-20, P3-27, P3-28, P3-29 |
| P3-R7 | P3-22, P3-23, P3-24, P3-30 |
| P3-R8 | P3-20, P3-25, P3-26 |
| P3-R9 | P3-40, P3-41, P3-42, P3-43 |
| P3-R10 | P3-20 to P3-25 (the command is the unit under test) |
| P3-R11 | P3-44, P3-45, P3-48 |
| P3-R12 | P3-15, P3-50 to P3-58 |
| P3-R13 | P3-42, P3-46 |
| P3-R14 | P3-31, P3-32 |
| P3-R15 | P3-43, P3-60, P3-61 |
| P3-R16 | P3-28, P3-47 |
| P3-R17 | every test marked All; P3-06 and P3-12 are L only |
| P3-R18 | P3-70 |
| P3-R19 | P3-70, P3-71 |
