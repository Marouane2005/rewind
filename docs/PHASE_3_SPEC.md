# REWIND Phase 3 — Reconciliation: Specification

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Implemented in steps 2 to 4; the results are in `docs/PHASE_3_ACCEPTANCE.md`.
Revision: 2026-12-06. Every decision in section 13 is adopted under its Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Baseline: `main` at `540d05b` (Phase 2 merged, package version 0.2.0, schema version 2) plus the documentation commit that records its CI results.
Companion document: `docs/PHASE_3_TEST_PLAN.md` (tests `P3-nn`).

This specification does not change Phase 1 or Phase 2 behaviour except where section 10 lists the change. Constraints C1 to C15 of `docs/PHASE_2_SPEC.md` section 1.2 bind this phase and are not repeated in full. Phase 3 does not implement anything the phase map assigns to a later phase (section 3.2).

## 0. How to read this document

| Label | Meaning |
| --- | --- |
| **[SOURCE]** | Written in a document, cited as `file:line` or `file` heading. |
| **[CODE]** | Observed in the tree at `540d05b`, cited as `file:line`. |
| **[PROPOSED]** | A requirement this document adds. Where it rests on a decision, the `UD-n` is named. |
| **P3-Rn** | A numbered requirement of this phase. |
| **UD-n** | A decision in section 13. UD-2, UD-13, UD-14 and UD-15 are Phase 2 decisions that this phase revisits. UD-23 and later are new. |

## 1. What the written record says about reconciliation

### 1.1 The words are in the baseline, the mechanism is not

The phase map in `README.md` names Phase 3 "reconciliation" and nothing else. The design baseline fixes the direction and the limits **[SOURCE]**:

| Statement | Source |
| --- | --- |
| The workflow ends: "If the outcome is ambiguous, preserve that ambiguity for later reconciliation." and "Never automatically repeat a potentially completed side effect without a defensible idempotency/reconciliation basis." | `docs/design-baseline/PHASE_0.3_BASELINE.md:44-50` |
| "Preserve evidence; do not silently rewrite history." "Use durable, transactionally protected state." "Prefer deterministic behavior over heuristic recovery." "Make uncertain outcomes explicit." | `PHASE_0.3_BASELINE.md:57-60` and the lines around it |
| "No automatic retry of ambiguous side effects." "An uncertain external outcome remains uncertain until supported evidence resolves it." | `docs/design-baseline/ARCHITECTURE_DECISIONS.md:195`, `:199` |
| "A cancellation message does not prove that the external operation was cancelled." | `ARCHITECTURE_DECISIONS.md:198` |
| `CALL_ID_FALLBACK` "does not justify retrying an `IN_DOUBT` operation." | `ARCHITECTURE_DECISIONS.md:175` |
| Allowed evidence kinds are `RESPONSE_CONFIRMED` and `EXTERNALLY_RECONCILED`. "Append-only protection applies to journal events, compensation adjustments, and operator resolutions." | `ARCHITECTURE_DECISIONS.md:183`, `:190` |
| `COMPENSATION_IN_DOUBT` "remains unresolved and must not be falsely classified as terminal." (the same care applies to a call that is `IN_DOUBT`) | `ARCHITECTURE_DECISIONS.md:185` |

### 1.2 What Phase 2 handed over

| Hand-over | Source |
| --- | --- |
| Phase 2 classifies and stops: "any recovery action belongs to Phase 3 or later" (UD-2). Classification "never writes a resolution". | `docs/PHASE_2_SPEC.md` section 12 (UD-2), section 3.3; `docs/operations.md` "Restart classification" |
| `IN_DOUBT` "is unresolved, not terminal in the business sense; resolving it is reconciliation (Phase 3)". It has no outgoing transition. | `docs/PHASE_2_SPEC.md:185` |
| UD-15: a response that arrives after `CANCEL_REQUESTED` makes the call `IN_DOUBT` and is withheld. Revisit in Phase 3. | `docs/PHASE_2_SPEC.md:187-189`, section 12 (UD-15) |
| UD-14: `transactions.state = 'CLOSED'` is never written. | `docs/PHASE_2_SPEC.md` section 12 (UD-14) |
| UD-13 and the known gap: every open, including `verify` and `report schema`, raises the fencing epoch. Read-only inspection is deferred. | `docs/PHASE_2_ACCEPTANCE.md` decisions table; `CHANGELOG.md` 0.2.0 known gaps |
| "Deciding what happened is reconciliation, which is Phase 3." | `docs/operations.md` "Restart classification" |

### 1.3 What already exists in the tree **[CODE]**

- `operator_resolutions` exists in schema v1 and v2 (`src/rewind/journal/schema.sql:193-205`): `resolution_id INTEGER PRIMARY KEY`, `call_id`, `tx_id`, nullable `compensation_id`, `decision TEXT NOT NULL CHECK (length(decision) > 0)`, `evidence` null or `RESPONSE_CONFIRMED` or `EXTERNALLY_RECONCILED`, `note`, `created_at`, a composite foreign key to `tool_calls`, and an index on `(call_id, tx_id)`. Triggers reject `UPDATE` and `DELETE` (`schema.sql:301-310`). **Nothing in `src/` writes it.**
- `journal_events.evidence_kind` already accepts `EXTERNALLY_RECONCILED`; no code writes it. `journal_events.event_type` has no event for a resolution (`schema.sql`, six types).
- `tool_calls.state` has five values. Restart classification and the proxy move rows into `IN_DOUBT`; nothing moves a row out (`store.py:316-355`, `:356-382`).
- Every journal write goes through `Journal.write()` (`store.py:196-221`): `BEGIN IMMEDIATE`, lock-inode check, fence row check, then the body, then `COMMIT`.
- `rewind journal verify` reports I1 to I5 and I8 (`src/rewind/journal/invariants.py`), report-only.
- The migration is written for one step. `migrate.py:100` rejects anything but 1 to 2, `backup.py:46` names the backup `.v1-backup-`, `backup.py:129` verifies the copy as version 1, and `integrity.py:17` maps versions to `schema_v1.sql` and `schema.sql` **[CODE]**.
- `rewind report` has one action, `schema` (`cli.py:315-318`). `rewind journal` has `init|verify|migrate` (`cli.py:265`).

## 2. Product statement

Reconciliation in Phase 3 means one thing: **an operator records what they have established about an `IN_DOUBT` call, with the kind of evidence, and REWIND preserves that record next to the call forever.** REWIND does not look anything up, does not contact the upstream, does not compute an outcome, does not re-send or retry, and does not change what the call's own history says. REWIND makes no exactly-once claim: a recorded `CONFIRMED_APPLIED` is the operator's statement, not a measurement by REWIND, and the call keeps its `IN_DOUBT` state (UD-23).

## 3. Scope

### 3.1 In scope **[PROPOSED]**

1. Schema v3 (two small changes) and a forward-only migration to it from v1 and v2 (P3-R2 to P3-R4).
2. A closed decision vocabulary and the fenced write path that appends a resolution row and a journal event in one transaction (P3-R5 to P3-R8).
3. `rewind journal in-doubt` and `rewind journal resolve` (P3-R9, P3-R10).
4. `rewind report reconciliation` (P3-R11).
5. Verify invariants for resolutions (P3-R12).
6. Documentation of the UD-15 behaviour, the epoch behaviour and the output safety rules (P3-R13 to P3-R16).

### 3.2 Out of scope

| Excluded | Why | Where it belongs |
| --- | --- | --- |
| Probes, lookups or any contact with the upstream; "check whether it happened" | C1, C2, C12; the baseline allows reconciliation only on "supported evidence". No source defines a lookup protocol. | Not scheduled. A later phase needs its own spec. |
| Re-send, retry, replay, "re-issue from the journal" | C2, C12, UD-21 | Never automatic. A client may send a new request outside REWIND. |
| Duplicate suppression by business key | UD-21 | Not scheduled |
| Compensation execution, `compensation_id` on resolutions, compensation tables | Phase map: 5 | Phase 5 |
| Benchmarks, metric values | Phase map: 4 | Phase 4 |
| HTTP or SSE transports, dashboards, hosted features, billing, multi-tenancy | `PHASE_2_SPEC.md` section 1.4 | Later track |
| A read-only open path that does not take the lease or raise the epoch | UD-13, revisited and deferred | Known gap |
| A new terminal state for `tool_calls` | UD-23 | Not adopted |
| Writing `transactions.state = 'CLOSED'` | UD-14, revisited and kept | Not adopted |

## 4. State model **[PROPOSED]**

`tool_calls.state` is unchanged: five values, `IN_DOUBT` has no outgoing transition (UD-23). Reconciliation status is derived from `operator_resolutions` and is never stored on the row:

| Derived status | Condition | Shown as |
| --- | --- | --- |
| `UNRESOLVED` | state `IN_DOUBT` and no resolution row | the call is waiting for an operator |
| `RESOLVED` | state `IN_DOUBT` and at least one resolution row; the row with the highest `resolution_id` is the *current* resolution | the decision and evidence of the current resolution, plus the number of earlier ones |

`IN_DOUBT` therefore means "REWIND's own evidence did not establish the outcome" for every call, resolved or not. The resolution says what an operator then recorded.

Decision vocabulary (closed, UD-24). The column "evidence" is the value of `operator_resolutions.evidence`:

| Decision | Meaning (the operator's statement) | evidence |
| --- | --- | --- |
| `CONFIRMED_APPLIED` | The operator established that the side effect took place. | required: `EXTERNALLY_RECONCILED` (found outside REWIND, for example in the target system) or `RESPONSE_CONFIRMED` (the operator holds the upstream's own response) |
| `CONFIRMED_NOT_APPLIED` | The operator established that the side effect did not take place. This is a record. It does not cause, schedule or allow a re-send by REWIND. | required, same two values |
| `ACCEPTED_UNKNOWN` | The operator closed the question without establishing the outcome. | must be NULL (UD-29) |

Free text belongs in `--note`. It is required, stored verbatim and never interpreted.

```text
UNRESOLVED ──resolve──► RESOLVED(d1) ──resolve --supersede──► RESOLVED(d2) ──► ...
   (state IN_DOUBT throughout; every step appends one row and one OPERATOR_RESOLVED event; nothing is edited)
```

## 5. Requirements

### 5.1 Principle

**P3-R1. Operator-recorded evidence only.** No code path added by this phase contacts an upstream, spawns one, reads a stored request in order to send it, retries, or decides an outcome. `rewind journal resolve` has no upstream or contract option. After any Phase 3 command, the receipt log of a test upstream shows no new `tools/call` for any call (P3-31). *Sources: C1, C2, C3, C12, `PHASE_0.3_BASELINE.md:44-50`; UD-2.*

### 5.2 Schema and migration

**P3-R2. Schema v3 differs from v2 in exactly two places** (UD-23): (1) `schema_meta.schema_version` has `CHECK (schema_version = 3)`; (2) `journal_events.event_type` also accepts `OPERATOR_RESOLVED`. Nothing else changes: `tool_calls`, `operator_resolutions`, every trigger and every index keep their text, and the inventory stays at 21 objects (9 tables, 8 triggers, 4 indexes). `schema.sql` becomes version 3; the current v2 text is kept as the frozen `schema_v2.sql` (as `schema_v1.sql` was kept). `LATEST_SCHEMA_VERSION` is 3. *Source: the Phase 2 pattern in `docs/schema.md` "Version 2"; C5, C6.*

**P3-R3. Version gate.** A version 3 journal opens normally. `rewind proxy`, `rewind journal init`, `rewind journal in-doubt`, `rewind journal resolve` and `rewind report reconciliation` refuse a version 1 or 2 journal with `MigrationRequiredError` (exit 2, one `rewind:` line naming `rewind journal migrate`, nothing written). A version above 3 raises `UnsupportedSchemaVersionError` and is never modified. `rewind journal verify` and `rewind report schema` keep opening older supported versions (`allow_older`) and report `migration_required`. A Phase 2 build must refuse a version 3 journal without modifying it (tested, P3-06). *Sources: C6; `docs/PHASE_2_SPEC.md` section 4.1 (S1) and UD-6.*

**P3-R4. Migration to v3 reuses the Phase 2 machinery.** `rewind journal migrate` upgrades v1 and v2 to v3 under the rules of Phase 2 (UD-6, UD-7, UD-8) with these additions:

1. The migration is a table of steps keyed by source version. From v2 it runs the v2 to v3 steps. From v1 it runs the v1 to v2 steps and then the v2 to v3 steps **in the same transaction**, so one command always reaches the latest version (UD-25).
2. The mandatory backup is of the journal as found. It is named `<db>.v<from>-backup-<UTC>-e<epoch>` (`.v1-backup-` for a v1 source, `.v2-backup-` for a v2 source), is written with the online backup API to an exclusive temporary file, flushed (`F_FULLFSYNC` on macOS), verified **as the source version**, published with a hard link, and refused if the target name exists. Nothing is created over an existing name.
3. The two rebuilt tables, `journal_events` and `schema_meta`, are renamed away and recreated from the exact v3 text (P2 section 5.3). Neither is a foreign key parent.
4. The result is verified against the v3 reference in the same transaction before `COMMIT`. Any failure rolls back and leaves a verified journal at the source version with its old epoch (C8).
5. No row of any table other than the lease row and `schema_meta` changes. Existing `operator_resolutions` rows (none are written by any build before this phase, so a non-empty table can only come from direct SQL) are preserved byte for byte and then judged by the verify invariants of P3-R12.
6. A journal already at v3 is only adopted. No DDL, no backup.

*Sources: `docs/PHASE_2_SPEC.md` section 4.2 (S2); `docs/migration.md`; C5, C8, C9.*

### 5.3 Resolution

**P3-R5. Closed vocabulary.** The decisions and their evidence rules are the table in section 4. `Journal` and the CLI accept only those three decisions. The evidence rule is checked before any write. The vocabulary is enforced by the write path and reported by `verify` (I14, I15); it is not a SQL `CHECK`, so a later phase can add a decision without rebuilding `operator_resolutions` (UD-24).

**P3-R6. The resolve write path** is one method, `Journal.resolve_in_doubt(call_id, tx_id, decision, evidence, note, supersede)`, and one `Journal.write()` transaction:

1. Read the row. It must exist and be in state `IN_DOUBT`.
2. Read the current resolution count. If it is above zero, `supersede` must be true.
3. `INSERT` one `operator_resolutions` row: `compensation_id` NULL, `evidence` as given, `note` as given, `created_at` from one `utc_now()` call.
4. Append one `journal_events` row through `_append_event`: type `OPERATOR_RESOLVED`, `evidence_kind` equal to the row's `evidence` (NULL for `ACCEPTED_UNKNOWN`), `payload_sha256` NULL, the same `created_at`.
5. Do not touch `tool_calls`. Commit.

All steps commit together or not at all. The write goes through the fenced path (C9): a stale token or epoch raises `FencingError`, and a lock file that was replaced raises `LeaseError` (the Phase 2 behaviour of `Journal.write()`, unchanged); both write nothing. The CLI opens the journal with `quick_check` (UD-26), so damage that schema verification does not read is refused before the write. *Sources: C3, C4, C9, C10; `docs/PHASE_2_SPEC.md` section 2.5.*

**P3-R7. Refusals.** Each of these ends in exit 2, one `rewind:` line on stderr, no traceback, and no row, event or state change:

- the call does not exist, or exists only under a different `--tx`;
- the call is not `IN_DOUBT` (any of the four other states);
- a resolution already exists and `--supersede` was not given;
- the evidence rule of section 4 is violated;
- the note is empty after trimming, longer than 2000 characters, or contains a control character (U+0000 to U+001F, U+007F) (UD-27);
- a lease, version, damage or SQLite error (the existing Phase 2 classification, P2-R25).

An unknown `--decision` value or a missing required option is an argparse usage error, exit 2, as for the other commands.

**P3-R8. Append-only, supersession.** A resolution is never edited or deleted (the existing triggers plus the write path). A later resolution is a new row and a new event. Reports and `in-doubt` use the highest `resolution_id` as the current resolution and keep every earlier one visible. Ordering uses `resolution_id`, never `created_at`, because the clock is the host's (risk 9). A resolution changes nothing about the call's own events, evidence or `tool_calls` row.

### 5.4 Commands and reports

**P3-R9. `rewind journal in-doubt --db PATH [--allow-tmpfs] [--format text|json|markdown] [--include-resolved]`** lists calls in state `IN_DOUBT`. By default only `UNRESOLVED` ones. With `--include-resolved`, every `IN_DOUBT` call with its current resolution. Per call: `call_id`, `tx_id`, `tool_name`, `jsonrpc_id`, `business_key`, `business_key_trust`, `arguments_sha256` (the hash, never an argument), `created_at`, the last event (`seq`, `event_type`, `created_at`), `cancel_requested` (true when a `CANCEL_REQUESTED` event exists, UD-15), the resolution count and the current resolution (decision, evidence, note, `created_at`) when there is one. Order: `created_at`, then row order. An empty list is exit 0 with a plain line. The text and markdown forms state the trust level next to the key, and for `CALL_ID_FALLBACK` say that the key identifies the JSON-RPC call only and says nothing about the business operation (C12). The output ends with the line `REWIND has not verified any outcome.` in text form, and the same fact is a JSON field (`"verified_by_rewind": false`). *Sources: C12, `ARCHITECTURE_DECISIONS.md:175`, `:195`.*

**P3-R10. `rewind journal resolve`** is `rewind journal resolve CALL_ID --db PATH --tx TX_ID --decision {CONFIRMED_APPLIED,CONFIRMED_NOT_APPLIED,ACCEPTED_UNKNOWN} [--evidence {EXTERNALLY_RECONCILED,RESPONSE_CONFIRMED}] --note TEXT [--supersede] [--allow-tmpfs]`. `--tx` is required because `call_id` is unique only within a transaction (`PRIMARY KEY (call_id, tx_id)`). On success it prints `resolved call_id=... tx_id=... decision=... evidence=... resolution_id=N` and, on stderr, nothing else. Exit 0.

**P3-R11. `rewind report reconciliation --db PATH [--allow-tmpfs] [--format text|json|markdown]`** (UD-28) prints: the `IN_DOUBT` total; `unresolved`; `resolved` split by current decision (`CONFIRMED_APPLIED`, `CONFIRMED_NOT_APPLIED`, `ACCEPTED_UNKNOWN`); the number of superseded resolutions; the same totals per `tx_id`; the full resolution history in `resolution_id` order with the current one marked, each with `call_id`, `tx_id`, `decision`, `evidence`, `note` and `created_at`; the `guarantees` block of `report schema` (`exactly_once: false`, `automatic_retry: false`, `compensation_execution: false`) and `verified_by_rewind: false`. `unresolved + resolved = in_doubt_total` always holds, and `ACCEPTED_UNKNOWN` is counted as resolved-without-an-established-outcome, never as reconciled. `rewind report schema` output is unchanged except for `schema_version`.

**Implemented output shape (step 3).** `in-doubt --format json` is `{"report": "in-doubt", "include_resolved", "count", "calls": [...], "verified_by_rewind": false}`; each call carries the P3-R9 fields plus `resolution_status` (`UNRESOLVED` or the current decision). `report reconciliation --format json` carries `report`, `schema_version`, `lease_epoch`, `in_doubt_total`, `unresolved`, `resolved`, `resolved_by_decision`, `superseded_resolutions`, `transactions`, `history` (each entry has `current` and `outcome_established`, false for `ACCEPTED_UNKNOWN`), `guarantees` and `verified_by_rewind`. A resolution row that names a compensation is left out of both views (Phase 5). `resolve` also refuses a note, call id or transaction id that is not valid UTF-8 text (a command-line argument can carry bytes that are not), as one `rewind:` line. Text, markdown and JSON are all produced from the same data; only text and markdown escape (P3-R13).

**P3-R12. Verify invariants.** `rewind journal verify` keeps its report-only behaviour (UD-12): it prints `invariants: ok` or `invariants: N violation(s)` and one `invariant_violation: I13 call_id=... tx_id=...` line per finding, and never changes an exit code or a row. See section 7 for the two amended invariants and the four new ones.

### 5.5 Safety and behaviour that does not change

**P3-R13. Output safety.** Everything an operator or an upstream can influence (`note`, `tool_name`, `business_key`, `jsonrpc_id`) is escaped in text and markdown output: control characters and the escape character are rendered as `\xNN`, `|` and backticks are escaped in markdown tables, and a value is never printed raw into a terminal. JSON output uses the JSON encoder and round-trips the exact string. No command prints the fence token, an argument value or a response payload (REWIND stores only hashes).

**P3-R14. Nothing else moves.** Restart classification, the proxy session and the contract path do not read `operator_resolutions` and behave as before. Classification does not touch a resolved call (it is `IN_DOUBT`, not pending). A resolved call is never forwarded, completed or reclassified. After `CONFIRMED_NOT_APPLIED` the only way to repeat the operation is a new client request with a new JSON-RPC id, outside REWIND, and REWIND treats it as a new call (C12).

**P3-R15. UD-15 stays and is documented.** A response that arrives after `CANCEL_REQUESTED` is not recorded as `RESPONSE_OBSERVED`; the call becomes `IN_DOUBT` with a `TRANSPORT_LOST` event after the `CANCEL_REQUESTED` event, and the client receives `-32603` / `EVIDENCE_NOT_RECORDED` **[CODE]** (`src/rewind/proxy/session.py:700-726`; `docs/operations.md` "Cancellation"). Phase 3 adds only visibility: `in-doubt` shows `cancel_requested`, and `docs/operations.md` states that the withheld response is not stored, so the operator must establish the outcome elsewhere. The same applies to a cancellation committed between the intent write and the dispatch write. *Source: C11, UD-15.*

**P3-R16. The lease and the epoch.** `in-doubt`, `resolve` and `report reconciliation` take the single-writer lease like every open (C9). They fail at once with a busy-lock error while a proxy is running on the journal, and each successful open raises the epoch by exactly one (UD-13, deferred). Read commands write nothing except the epoch adoption. Documentation says so next to the commands.

**P3-R17. Platforms.** No platform-specific code is added. Every test runs on Linux, macOS arm64 and macOS x86_64 unless the test plan marks it Linux-only (a real disk-full namespace test and a frozen-build test), and a skipped test says why. Nothing is claimed for macOS that CI did not show (C15).

**P3-R18. Release.** Package and description version 0.3.0 and the Phase 3 acceptance record are written in the last step (section 14).

**P3-R19. Honest records.** `docs/PHASE_3_ACCEPTANCE.md` is written from actual output. A test or platform that did not run is written as not run (C15).

## 6. Command summary

| Command | Writes | Needs v3 | Lease | Exit 2 when |
| --- | --- | --- | --- | --- |
| `rewind journal in-doubt` | epoch only | yes | yes | a version refusal (P3-R3), a busy lock, damage |
| `rewind journal resolve` | one row, one event, epoch | yes | yes | the refusals of P3-R7 and the same as above |
| `rewind report reconciliation` | epoch only | yes | yes | as `in-doubt` |
| `rewind journal verify` | epoch only | no (v1 to v3) | yes | unchanged |
| `rewind journal migrate` | schema, epoch, backup | no | yes | unchanged, plus the v3 rules of P3-R4 |
| `rewind proxy` | unchanged | yes | yes | v1 and v2 now need `migrate` |

## 7. Invariants **[PROPOSED]**

I1 to I12 of `docs/PHASE_2_SPEC.md` section 6.1 stay. Two change and four are added. `verify` reports I1 to I5, I8 and I13 to I16 (the ones one journal shows by itself); the test-side checker covers all of them and runs strictly after every valid-state test.

| ID | Invariant |
| --- | --- |
| I3 (amended) | The state implied by the last event includes `OPERATOR_RESOLVED → IN_DOUBT`. |
| I4 (amended) | An `OPERATOR_RESOLVED` event is valid only when the implied state before it is `IN_DOUBT`, and it keeps the state `IN_DOUBT`. It is the only event allowed to repeat a state. |
| I13 | Every `operator_resolutions` row belongs to a `tool_calls` row whose state is `IN_DOUBT`. |
| I14 | Every resolution `decision` is one of the three in section 4. |
| I15 | The evidence rule holds: `CONFIRMED_APPLIED` and `CONFIRMED_NOT_APPLIED` have `EXTERNALLY_RECONCILED` or `RESPONSE_CONFIRMED`; `ACCEPTED_UNKNOWN` has NULL. |
| I16 | For every call the resolution rows and the `OPERATOR_RESOLVED` events pair up one to one in order: equal counts, equal evidence per position, and `payload_sha256` NULL on every such event. |

I5 gains: an `OPERATOR_RESOLVED` event has a NULL `payload_sha256`. Append-only protection of resolutions is part of I10 (the triggers are in the schema fingerprint) and of I6 for events. A resolution row with a non-NULL `compensation_id` is not judged in Phase 3 (Phase 5 owns it).

## 8. Schema v3 and the migration in detail

| | v2 | v3 |
| --- | --- | --- |
| `schema_meta.schema_version` check | `= 2` | `= 3` |
| `journal_events.event_type` | 6 types | 7 types, adds `OPERATOR_RESOLVED` |
| Everything else | | identical, including `tool_calls` and `operator_resolutions` |

Migration statements from v2, following `version_1_to_2_steps` (`migrate.py:70-92`): rename `journal_events` to `journal_events_v2`, drop its two triggers and its index, create `journal_events` from the v3 text, copy every column, drop the old table, recreate the index and the two triggers from the v3 text, then rename `schema_meta` away, create it from the v3 text, copy the row with `schema_version` 3 and a fresh `applied_at`, and drop the old one. Then verify as v3 and update the lease row. The exact list is fixed by test (P3-09 compares the result with a freshly created journal). From v1 the v1 to v2 statements run first inside the same transaction.

Not changed: connection settings (C7), the fence, the filesystem allowlist (C14), `report schema` fields other than `schema_version` and `migration_required`.

## 9. Failure semantics

| Failure | Result |
| --- | --- |
| Crash or error before `COMMIT` of a resolve | Neither the row nor the event exists. The call is exactly as before. |
| Crash after `COMMIT` | Both exist (one transaction, WAL). |
| Fencing or lock failure | `FencingError`, `LeaseError` or lease-busy, exit 2, nothing written. |
| `SQLITE_FULL`, I/O, busy, corruption | Classified as in Phase 2, one `rewind:` line, exit 2. A damaged journal is refused and never repaired (C5). |
| Two operators resolve the same call | The lock serialises them. The second needs `--supersede` if the first committed. |
| Resolution of a call whose upstream later completes | The upstream may still complete after a proxy was killed (UD-19). The resolution records the operator's knowledge at that time. A superseding resolution can correct it. REWIND never reconciles it by itself. |

## 10. Observable changes to Phase 1 and Phase 2 behaviour

| Change | Reason |
| --- | --- |
| New journals are schema version 3 (`rewind journal init`). | P3-R2 |
| `rewind proxy` and `rewind journal init` refuse v2 until `rewind journal migrate` has run. | P3-R3, as for v1 in Phase 2 |
| `rewind journal migrate` reaches v3 from v1 and v2, and names its backup after the source version. | P3-R4 |
| `rewind journal verify` prints findings for I13 to I16 and the amended I3, I4. | P3-R12 |
| `report schema` prints `schema_version: 3` for a new journal; its other fields do not change. `phase: 1` is left alone (as in Phase 2). | P3-R11 |
| A Phase 2 build refuses a v3 journal. A Phase 1 build treats it as damaged. Neither modifies it. | C6 |
| Phase 2 tests that assert "a new journal is version 2" or "migrate ends at version 2" are updated to 3 or parametrised by source version. Their intent (each statement index, kill points, backup rules) is kept for both source versions. | P3-R4 |

No change to the proxy session, the contract path, restart classification, the JSON-RPC behaviour or the exit codes of `rewind proxy`.

## 11. Error types and exit codes

No new exit code. New error type: `ResolutionRefusedError(JournalError)`, raised by `Journal.resolve_in_doubt` for the refusals of P3-R7 that are about the call or the arguments; the CLI maps it to one `rewind:` line and exit 2. Everything else reuses `MigrationRequiredError`, `UnsupportedSchemaVersionError`, `LeaseBusyError`, `LeaseError`, `FencingError`, `JournalOperationalError`, `JournalCorruptionError` and `MigrationError` with the table in `docs/operations.md`.

## 12. Risks

| # | Risk | Mitigation |
| --- | --- | --- |
| 1 | A resolution is read as REWIND having verified the outcome. | Every output carries `verified_by_rewind: false` or the sentence; the state stays `IN_DOUBT`; docs and README say it; C1 text in tests (P3-49). |
| 2 | `CONFIRMED_NOT_APPLIED` is read as permission to re-send. | No replay command exists; the meaning is spelled out in section 4 and operations.md; P3-31 and P3-32 show nothing is sent or reclassified (C12). |
| 3 | A wrong resolution cannot be deleted. | By design (C10). It can be superseded with `--supersede`; both rows stay. |
| 4 | Generalising the one-step migration regresses v1 to v2. | Every Phase 2 migration case runs for both source versions, including a fault at every statement index and a real kill; v1 to v3 is a separate test (P3-08, P3-11). |
| 5 | The vocabulary is not a SQL `CHECK`, so direct SQL can insert a bad row. | `verify` reports it (I14, I15). The fence protects only processes that use the library, as in `docs/threat-model.md`. |
| 6 | Read commands raise the epoch and cannot run while a proxy runs. | Documented (P3-R16); read-only inspection stays a known gap (UD-13). |
| 7 | Notes can hold secrets or terminal escapes. | Stored verbatim; the database is mode `0600`; docs warn; output is escaped (P3-R13). |
| 8 | `ACCEPTED_UNKNOWN` is used to empty the queue. | Counted separately and never as reconciled (P3-R11). |
| 9 | The host clock can step backwards. | Order is by `resolution_id`, never by `created_at`. |
| 10 | Late upstream completion after a resolution. | Section 9; a later resolution can record it. |
| 11 | A v3 journal cannot be opened by a Phase 2 build. | Intended (C6). Restore the mandatory backup to go back; later records are not in it. |

## 13. Decisions

Status of every row: **Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review.**

| ID | Decision | Options | Recommendation (adopted) | Trade-off |
| --- | --- | --- | --- | --- |
| UD-2 (revisited) | What reconciliation is. | (a) operator-recorded evidence only; (b) also automatic probes or lookups; (c) also assisted replay | (a) | (b) needs an upstream protocol no source defines and risks C2; (c) is C12. (a) is the only option the written record supports. |
| UD-13 (revisited) | Read-only inspection. | (a) add an open that takes no lease and keeps the epoch; (b) defer | (b) | (a) is a new open path with its own version dispatch, orphan-WAL, filesystem, `quick_check` and error-mapping rules, a live-writer consistency analysis, and a test matrix on all platforms. The test checker's `mode=ro` read shows it can be done, not that it is small. Deferred as a known gap. |
| UD-14 (revisited) | `transactions.state = 'CLOSED'`. | write on clean exit / leave | Leave unwritten | Reconciliation is per call and needs no transaction state. |
| UD-15 (revisited) | Response after `CANCEL_REQUESTED`. | keep / record the response as evidence / forward it | Keep, document | Recording it would claim an outcome the cancel makes ambiguous (C11). Cost: the response is lost and the operator must find the outcome elsewhere. Visibility only is added (P3-R15). |
| UD-23 | How a resolution is represented. | (a) state stays `IN_DOUBT`; resolution row plus `OPERATOR_RESOLVED` event; schema v3. (b) state stays `IN_DOUBT`; row only, no event; no schema change. (c) new terminal state(s) on `tool_calls`; schema v3 with a `tool_calls` rebuild. | (a) | (b) needs no migration, but the call's own history would not show the decision and I3/I4 could not cover it. (c) rebuilds the foreign key parent of events, resolutions and compensation, makes `IN_DOUBT` mean "resolved by someone", and would let `ACCEPTED_UNKNOWN` turn an unknown into a terminal state, against C2. (a) weakens no invariant and keeps the event history complete; the cost is one migration of the same size as v1 to v2. |
| UD-24 | Where the decision vocabulary and the evidence rule are enforced. | (a) write path plus `verify` (I14, I15); (b) SQL `CHECK` on `decision` (rebuild `operator_resolutions`) | (a) | (b) is stronger against direct SQL but forces another migration for every new decision (Phase 5 likely adds some). |
| UD-25 | Migration shape. | (a) `migrate` chains to the latest version in one transaction with one backup of the source; (b) one step per run | (a) | (b) leaves the operator with two runs and two backups and the proxy refusing the intermediate version. (a) costs a step table and re-pointing Phase 2 migration tests to a v3 end state. |
| UD-26 | `quick_check` at the new commands. | `resolve` only / all three / none | `resolve` only | It reads the whole file. A write that records an operator's evidence should not land in a damaged file; listing should stay cheap, as for `report schema`. |
| UD-27 | Note rules and the supersede flag. | note optional / required, with limits; supersede free / flagged / forbidden | Note required, 1 to 2000 characters, no control characters; supersede needs `--supersede` | The flag prevents resolving the same call twice by accident. The note makes every decision explainable later. |
| UD-28 | Where the counts and history appear. | (a) new `report reconciliation`; (b) extend `report schema` | (a) | `report schema` output is pinned by Phase 2 tests and by users. |
| UD-29 | Evidence for `ACCEPTED_UNKNOWN`. | NULL / `EXTERNALLY_RECONCILED` | NULL, and `--evidence` is refused with it | Recording an evidence kind for an unknown outcome would be false. |

UD-1 to UD-22 not listed here keep their Phase 2 status. UD-10 (`quick_check` at `verify` and `proxy`) is extended only by UD-26.

## 14. Implementation sequence

Every step ends with `pytest -q -rs`, `ruff check src tests examples`, `ruff format --check src tests examples` and `mypy` all green, small conventional commits on `phase-3`, a hand-off note, and no test claimed that was not run.

1. **Step 1 (this step): documentation only.** The Phase 2 CI results, this spec and the test plan.
2. **Step 2: schema, storage, resolve write path.** Tests first: P3-01 to P3-15 (schema, gate, migration), P3-20 to P3-32 (resolve, atomicity, fencing, no re-send). Files: `schema.sql` (v3), new `schema_v2.sql`, `integrity.py` (`SCHEMA_FILES`), `migrate.py` and `backup.py` (step table, source-version naming and verification), `store.py` (`resolve_in_doubt`, `_append_event` reuse, `classify` untouched), `errors.py` (`ResolutionRefusedError`), `inventory.py` only if the inventory test requires it; the Phase 2 migration, gate and schema tests are updated as section 10 says; the test checker in `tests/support/invariants.py` learns I13 to I16 and the amended I3 and I4. No CLI yet beyond what existing commands need (`migrate` and the version gate).
3. **Step 3: commands, reports, verify.** Tests first: P3-40 to P3-49 (commands and reports), P3-50 to P3-58 (invariants), P3-60 and P3-61 (UD-15). Files: `cli.py` (`journal in-doubt|resolve`, `report reconciliation`), `reporting.py` (renderers, escaping), `invariants.py` (I13 to I16, amended I3 and I4), `store.py` (read queries for the listing and the report).
4. **Step 4: docs and release.** `docs/PHASE_3_ACCEPTANCE.md` from actual output, `CHANGELOG.md` 0.3.0, README (phase statement, commands, limitations), `docs/operations.md` (reconciliation, supersession, UD-15, epoch), `docs/schema.md`, `docs/migration.md`, `docs/threat-model.md` if needed, `docs/traceability.md`, version 0.3.0 in `pyproject.toml` and `rewind.__version__`, `tests/unit/test_release_docs.py` (P3-70, P3-71). Run the whole matrix in CI and record what ran and what was skipped. Write the result as not run where it was not.

## Appendix A. Requirement-to-test index

The full table is in `docs/PHASE_3_TEST_PLAN.md` section 8.
