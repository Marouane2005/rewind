# REWIND Phase 5 — Verified compensation: Specification

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Implemented in steps 2 to 4 (version 0.5.0); the results are in `docs/PHASE_5_ACCEPTANCE.md`.
Revision: 2026-12-09. Every decision in section 13 is adopted under its Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Baseline: `main` at `6395c2c` (Phase 4 merged, package version 0.4.0, schema version 3).
Companion document: `docs/PHASE_5_TEST_PLAN.md` (tests `P5-nn`).

This specification does not change Phase 1 to Phase 4 behaviour except where section 10 lists the change. Constraints C1 to C15 of `docs/PHASE_2_SPEC.md` section 1.2 bind this phase and are not repeated in full. Phase 5 does not implement what the phase map assigns to Phase 6 (section 3.2).

## 0. How to read this document

| Label | Meaning |
| --- | --- |
| **[SOURCE]** | Written in a document, cited as `file:line` or `file` heading. |
| **[CODE]** | Observed in the tree at `6395c2c`, cited as `file:line`. |
| **[MEASURED]** | Observed by running a probe against the v3 schema text on 2026-12-09 (section 1.4). Nothing else in this document is a result. |
| **[PROPOSED]** | A requirement this document adds. Where it rests on a decision, the `UD-n` is named. |
| **P5-Rn** | A numbered requirement of this phase. |
| **UD-n** | A decision in section 13. UD-24 is a Phase 3 decision that this phase uses. UD-45 and later are new (Phase 4 used UD-30 to UD-44). |

## 1. What the written record says about compensation

### 1.1 Baseline and phase map **[SOURCE]**

| Statement | Source |
| --- | --- |
| Monetary amounts are integer minor units; currency code and exponent are stored; monetary columns are all NULL or all non-NULL. | `docs/design-baseline/ARCHITECTURE_DECISIONS.md:179-181` (section K) |
| `COMPENSATION_PARTIAL` needs reversed > 0 and remaining > 0. `COMPENSATION_FAILED` is terminal only with dispatch, resolution and evidence `RESPONSE_CONFIRMED` or `EXTERNALLY_RECONCILED`; a failed monetary compensation has reversed 0 and remaining = target; non-monetary has all monetary columns NULL. | `ARCHITECTURE_DECISIONS.md:182-184` |
| `COMPENSATION_IN_DOUBT` "remains unresolved and must not be falsely classified as terminal." | `ARCHITECTURE_DECISIONS.md:185` |
| "Partial non-monetary compensation is deferred to Phase 5." "Runtime supplemental-compensation operation is deferred to Phase 5." | `ARCHITECTURE_DECISIONS.md:186`, `:191` |
| `compensation_adjustments` is an append-only ledger; its trigger validates parent state, currency, positive amount, cumulative within target and exact remaining-after. The parent's initial snapshot is immutable; the effective view takes the latest cumulative adjustment, else the snapshot. | `ARCHITECTURE_DECISIONS.md:187-189` |
| "No automatic compensation execution in Phase 1." "No automatic retry of ambiguous side effects." | `ARCHITECTURE_DECISIONS.md:195`, `:197` |
| Phase 5 owns "compensation execution runtime; runtime `RECORD_SUPPLEMENTAL_COMPENSATION`; partial non-monetary compensation." | `docs/PHASE_2_SPEC.md:85` (section 1.4) |
| The workflow ends: "If the outcome is ambiguous, preserve that ambiguity for later reconciliation." | `docs/design-baseline/PHASE_0.3_BASELINE.md:44-50` |

### 1.2 What earlier phases handed over

- Phase 3: `operator_resolutions.compensation_id` "NULL for a call resolution, used by a later phase" (`docs/schema.md` "Version 3"); the decision vocabulary is not a SQL `CHECK` so a later phase can add decisions without a rebuild (UD-24, `PHASE_3_SPEC.md` section 13); `verify` does not judge rows with a `compensation_id` (`docs/schema.md` "Integrity"); a resolved call is still `IN_DOUBT`, with `CONFIRMED_APPLIED` as the operator's statement that the side effect happened.
- Phase 2/3: one fenced write path `Journal.write()` (`store.py:199`); restart classification `classify_orphans` (`store.py:359`, called at `cli.py:151`); the lease taken by every command and the epoch raised by each open (P3-R16); the migration step table keyed by source version with a mandatory verified backup (`migrate.py:77-131`).

### 1.3 What already exists in the tree **[CODE]**

- `compensation_calls`, `compensation_adjustments` and their triggers are in `schema.sql:91-205`, `:220-310`, schema-only. Nothing in `src/` writes them (`grep -rn compensation src` finds only SQL and docs).
- A call's request and response are not stored. `tool_calls` keeps `arguments_sha256` (`schema.sql:50`), the `RESPONSE_OBSERVED` event keeps `payload_sha256` of the response's `result` or `error` object (`session.py:606-610`), both computed as SHA-256 of `json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)` (`session.py:851-853`).
- The contract model has no compensation field (`contracts/models.py:35-46`), is `extra=forbid`, and the loader validates rules with the bounded JSON logic evaluator (`jsonlogic.py`, depth 8, 64 nodes). The path parser (`jsonpath.py:26`) is redaction-only: roots `$.input` and `$.output`, no wildcards.
- The proxy performs the MCP handshake and discovery (`session.py:373-436`) and writes `FORWARDED` before the upstream write; nothing outside the proxy starts an upstream.
- Exit codes today: 0 success, 2 usage error, refusal or classified error, 1 for an interrupted run (`cli.py:55-66`). The report `guarantees` block says `compensation_execution: false` (`store.py:501`, `reporting.py:77`, `:126`, `:326`), and the `rewind` help text says it does not execute compensation (`cli.py:500`).

### 1.4 What the v3 schema cannot do **[MEASURED]**

A probe (a throwaway script that builds `schema.sql` in memory and attempts updates, not committed) gave these results on SQLite as shipped with the local Python:

| Attempt | Result |
| --- | --- |
| Insert a monetary row `PLANNED` with reversed 0, remaining = target, then set `COMPLETE` and reversed = target | refused: `compensation snapshot columns are immutable` |
| The same, changing only `state` and `resolved_at` | refused by the `COMPENSATION_COMPLETE` CHECK (reversed must equal target) |
| The same row to `COMPENSATION_PARTIAL`, state only | refused by the `PARTIAL` CHECK (reversed must be > 0) |
| Insert a row `PLANNED` with all monetary columns NULL, then set a snapshot | refused: `compensation snapshot columns are immutable` (the trigger fires on any `UPDATE OF` the five columns) |
| Insert a non-monetary row directly as `COMPENSATION_PARTIAL` | refused by the `PARTIAL` CHECK (monetary columns required) |
| Non-monetary row `PLANNED` to `COMPLETE` with evidence | accepted |

So a monetary compensation can never leave `PLANNED` under v3: the snapshot is fixed at insert, before any outcome exists. This, and the lack of any place to keep a compensation's intent and history (the only event table, `journal_events`, is keyed to `tool_calls` and has seven call event types), is why schema v4 is needed (UD-45). Test P5-04 repeats the probe so the claim stays checked.

## 2. Product statement

Compensation in Phase 5 means: **an operator plans and explicitly runs one compensating `tools/call` for a call whose outcome is established, and REWIND records, write-ahead, what it is about to send and, afterwards, only what it observed or what an operator recorded with evidence.** REWIND never compensates by itself, never retries, never decides an outcome it did not observe, and never claims exactly-once. "Verified" is narrow: a terminal compensation state exists only with evidence `RESPONSE_CONFIRMED` (REWIND observed the upstream's response to the compensating call) or `EXTERNALLY_RECONCILED` (an operator recorded it). REWIND does not move money; the upstream tool does, and REWIND records the amount the upstream reported (UD-50). A compensation whose outcome REWIND did not observe is `COMPENSATION_IN_DOUBT` until an operator records evidence.

## 3. Scope

### 3.1 In scope **[PROPOSED]**

1. A backward-compatible optional `compensation` block in the contract (P5-R1 to P5-R3).
2. Schema v4 (additive), migration from v1 to v3 to v4 (P5-R4 to P5-R6).
3. Eligibility, plan, run, restart classification, operator resolution and supplemental adjustments (P5-R7 to P5-R17).
4. `rewind compensation plan|run|resolve|supplement|list` and `rewind report compensation` (P5-R18, P5-R19).
5. Verify invariants for compensation (P5-R20).

### 3.2 Out of scope

| Excluded | Why | Where it belongs |
| --- | --- | --- |
| Automatic compensation, compensation on failure, any trigger other than an explicit operator command | C2, C12, UD-46; ADR L | Not scheduled |
| Retry or re-send of a compensating call, including after `COMPENSATION_IN_DOUBT` | C2, C12 | Never automatic; a new plan is an explicit operator act (P5-R9) |
| Sagas, ordering or dependency across calls, servers or transactions | one call, one compensating call | Not scheduled |
| Moving money outside the upstream tool; any payment-provider API | REWIND is a proxy | Never |
| Compensation of a compensation | UD-47 | Not adopted |
| HTTP or SSE transports, dashboards, multi-tenancy | `PHASE_2_SPEC.md` section 1.4 | Later track |
| Release engineering beyond the version bump and acceptance record of step 4 | Phase map: 6 | Phase 6 |
| A read-only open path | UD-13 | Known gap |

## 4. State model **[PROPOSED]**

Stored states are the five in `compensation_calls.state`. The write path adds the transitions, and `compensation_events` (section 8) records every one.

```text
                    run: intent + dispatch recorded (one txn)
  PLANNED ───────────────────────────────────────────────► PLANNED(dispatched)
     │                                                           │
     │ (never run: stays PLANNED)        response observed ──────┼──► COMPLETE | PARTIAL | FAILED   (RESPONSE_CONFIRMED)
                                          no response / crash ───┴──► IN_DOUBT
  IN_DOUBT ──operator resolve──► COMPLETE | PARTIAL | FAILED (EXTERNALLY_RECONCILED) | stays IN_DOUBT (ACCEPTED_UNKNOWN)
  PARTIAL (monetary) ──supplement──► PARTIAL with a larger cumulative (effective status derived)
```

`PLANNED(dispatched)` is `state = 'COMPENSATION_PLANNED'` with `dispatch_recorded = 1`. It has no outgoing transition except through an observed response (same process) or `IN_DOUBT` (restart classification, a lost transport, or a timeout). It is never re-sent.

Outcome mapping (UD-50). The compensating response is the `result` object of the upstream's reply. Outcome rules come from the contract (P5-R2):

| Observed | Non-monetary | Monetary |
| --- | --- | --- |
| JSON-RPC `error`, or `result.isError` true | `FAILED`, `RESPONSE_CONFIRMED` | `FAILED`, reversed 0, remaining = target |
| `result` where `success_rule` is true | `COMPLETE` | reported reversed = target: `COMPLETE`; 0 < reported < target: `PARTIAL`; reported = 0: `FAILED` |
| `result` where `success_rule` is false, or the monetary value is missing, not an integer, negative, or above target | `IN_DOUBT` | `IN_DOUBT` |
| `result` where `partial_rule` is true (only when declared, non-monetary) | derived `PARTIAL (non-monetary)`, stored `FAILED` + event (UD-48) | not applicable |
| Anything REWIND cannot classify | `IN_DOUBT` | `IN_DOUBT` |

`FAILED` from an error response means the upstream said it failed. It does not prove that nothing was changed (C11 applies by analogy), and every output says "reported by the upstream". An unclassifiable response is never guessed.

Effective status (derived in Python, never stored, like effective totals in `docs/schema.md`): `COMPLETE`, `PARTIAL` (with effective reversed and remaining), `EFFECTIVELY_COMPLETE` (monetary `PARTIAL` whose adjustments bring the cumulative to the target; the stored state stays `PARTIAL` because the v3 `COMPLETE` CHECK requires the immutable snapshot's reversed to equal target), `PARTIAL_NON_MONETARY`, `FAILED`, `IN_DOUBT`, `PLANNED`, `DISPATCHED_UNOBSERVED` (dispatched with no outcome: a dead run left it; a report cannot classify it, because reports write nothing, so it is shown under this name until the next `run` or `resolve` classifies it, P5-R12).

## 5. Requirements

### 5.1 Principle

**P5-R1. Nothing runs by itself.** No code path added by this phase plans, runs, retries or resolves a compensation except one explicit command of section 6. `rewind proxy` never reads `compensation` contract blocks to act on them. A test upstream's receipt log shows no `tools/call` that is not one `compensation run` (P5-30). *Sources: C1, C2, C12, UD-46, `ARCHITECTURE_DECISIONS.md:195`.*

### 5.2 Contract extension

**P5-R2. Optional `compensation` block on a tool** (UD-47, UD-49). A contract without it loads unchanged and keeps contract version 1:

```yaml
tools:
  - name: create_order
    ...
    compensation:
      tool: cancel_order            # another tool declared in this contract
      arguments:                    # every value is exactly one of path | const | logic
        order_id: {path: "$.output.structuredContent.order_id"}
        reason:   {const: "operator compensation"}
      success_rule: {"==": [{"var": "output.structuredContent.status"}, "cancelled"]}
      partial_rule: null            # optional; non-monetary only (UD-48)
      monetary:                     # optional; absent means non-monetary
        currency_code: EUR          # three upper-case letters
        minor_unit_exponent: 2      # 0 to 18
        target_amount_path: "$.input.amount_minor"
        reversed_amount_path: "$.output.structuredContent.refunded_minor"
```

Rules, all enforced at load with the existing messages style (one error, no partial load): `tool` exists in the same contract, is not the tool itself and has no `compensation` block of its own (no chains, UD-47); both tools are `effect: mutating`; the compensated tool is not `verification: unverifiable` unless its `mutating_unverifiable` is true (as today); `arguments` has at least one key unless the compensating tool's schema accepts an empty object; each `path` uses the bounded path grammar with roots `$.input` and `$.output` and no wildcards, `logic` and `success_rule` use the bounded JSON logic limits (depth 8, 64 nodes, 16384 bytes) with `var` roots `input` and `output`; `monetary` forbids `partial_rule`; `target_amount_path` must start at `$.input` or `$.output`, `reversed_amount_path` at `$.output`; `currency_code` matches `[A-Z]{3}`. `extra=forbid` and strict types apply.

**P5-R3. Mapping is evaluated by a pure function** `derive_compensation_request(contract, call, source)` that returns `{name, arguments}` and the target amount, or an error. It reads only `source = {input, output}`; it has no clock, randomness, environment or I/O. The result must pass the compensating tool's own `input_schema` and `rules` (the same validation a client call gets, `loader.py:197`); a failure is a refusal at plan time. `output` paths are readable only when the plan supplied an output (P5-R8). *Sources: `docs/contract-format.md` "JSON logic" and "Redaction paths"; C4 (deterministic).*

### 5.3 Schema and migration

**P5-R4. Schema v4 differs from v3 as follows** (UD-45), and in nothing else:

1. `schema_meta.schema_version` has `CHECK (schema_version = 4)`.
2. New table `compensation_events` (section 8) with an index on `(compensation_id, seq)` and two triggers rejecting `UPDATE` and `DELETE` (C10).
3. `prevent_compensation_snapshot_update` is replaced by a set-once version: an update of any of the five snapshot columns is refused unless the old row has all five NULL and the new values satisfy the existing CHECKs. A set snapshot stays immutable. Insert-time snapshots (monetary rows inserted complete) keep working.

Nothing else changes: `compensation_calls` keeps its text and CHECKs (no rebuild; it is the parent of two foreign keys), `compensation_adjustments`, `operator_resolutions`, `tool_calls` and `journal_events` are untouched. The inventory goes from 21 to 25 objects (10 tables, 10 triggers, 5 indexes). `schema.sql` becomes version 4, the current text is kept as frozen `schema_v3.sql`, `LATEST_SCHEMA_VERSION` is 4. *Sources: section 1.4; C5, C6, C10; the Phase 3 pattern.*

**P5-R5. Version gate.** A v4 journal opens normally. `rewind proxy`, `rewind journal init|in-doubt|resolve`, every `rewind compensation` command and every `rewind report` except `schema` refuse v1 to v3 with `MigrationRequiredError` (exit 2, one `rewind:` line naming `rewind journal migrate`, nothing written). A version above 4 raises `UnsupportedSchemaVersionError`. `verify` and `report schema` keep reading older versions. A Phase 4 build refuses a v4 journal without modifying it (P5-07). *Sources: C6, `PHASE_3_SPEC.md` P3-R3.*

**P5-R6. Migration reuses the Phase 2/3 machinery.** `rewind journal migrate` upgrades v1, v2 and v3 to v4 in one transaction under the existing rules (UD-6 to UD-8, UD-25): mandatory backup of the journal as found, named `<db>.v<from>-backup-<UTC>-e<epoch>`, online backup API, exclusive temporary file, flush, verified as the source version, hard-link publish, never over an existing name; result verified against the v4 reference before `COMMIT`; any failure rolls back to a verified source-version journal. From v3 the steps are: rebuild `schema_meta` (rename away, create from v4 text, copy with version 4), `CREATE TABLE compensation_events`, create its index and two triggers, `DROP TRIGGER prevent_compensation_snapshot_update` and create the new one. No row of any other table changes. Existing `compensation_*` rows (none are written by any build before this phase; a non-empty table can only come from direct SQL) are preserved and judged by P5-R20. The v1 to v3 steps run first when the source is older. A journal already at v4 is only adopted. *Sources: `PHASE_3_SPEC.md` P3-R4, `docs/migration.md`, C5, C8.*

### 5.4 Eligibility and planning

**P5-R7. Eligible calls.** A call can be compensated only when its outcome is established **[PROPOSED]**: `state = 'RESPONSE_OBSERVED'` with an observed `result` (evidence `RESPONSE_CONFIRMED`), or `state = 'IN_DOUBT'` whose current resolution (highest `resolution_id`, `compensation_id` NULL) is `CONFIRMED_APPLIED`. Never: `INTENT_RECORDED`, `FORWARDED`, `CANCEL_REQUESTED`; `IN_DOUBT` with no resolution, `CONFIRMED_NOT_APPLIED` or `ACCEPTED_UNKNOWN`; a call whose observed payload is an `error` object (nothing was reported applied; only the hash is stored, so this is decided from the source file, P5-R8); a call whose tool has no `compensation` block; a call whose tool is `effect: read`. A superseding resolution changes eligibility at once. *Sources: C2, C3, `PHASE_3_SPEC.md` section 4.*

**P5-R8. Source data is operator-supplied and checked against the journal** (UD-51). REWIND stores neither arguments nor responses, so `plan` takes `--source FILE`, a JSON object `{"input": {...}, "result": {...}}` (or `"error"` instead of `"result"`; `result` may be omitted only for an `IN_DOUBT` call whose mapping reads no `$.output` path; a `RESPONSE_OBSERVED` call always needs it, because the hash check is what tells a result from an error). Checks, all before any write: the file is at most 256 KiB UTF-8 JSON with the contract's nesting limit; `sha256(input)` equals the call's `arguments_sha256`; for a `RESPONSE_OBSERVED` call, `sha256(result or error)` equals the `RESPONSE_OBSERVED` event's `payload_sha256` (`session.py:610`); a mismatch is a refusal naming which hash differed, never printing the content. For an `IN_DOUBT` call no response exists to compare, so a supplied `result` is operator-attested: the plan event is marked `output_attested` and the command requires `--attest-output`. An `error` source is refused for plan. The file is read once, hashed, used, and not stored.

**P5-R9. `plan` is one fenced transaction:** insert one `compensation_calls` row (`COMPENSATION_PLANNED`, `dispatch_recorded` 0, monetary columns NULL, `compensation_id` a UUID4) and one `COMPENSATION_PLANNED` event whose `payload_sha256` is the hash of the compensating `params` (`{name, arguments}`, canonical JSON as in P5-R8), whose `amount_minor` and `currency_code` are the target for a monetary plan, and whose `detail` records `output_attested` and the contract's compensation-block hash. A plan is refused when: the call is not eligible; another compensation of the same call is `PLANNED(dispatched)`, `IN_DOUBT`, `COMPLETE` or `PARTIAL` (so a new plan needs every earlier one to be `FAILED`; an undispatched `PLANNED` row does not block, because `run` re-checks P5-R10); the target amount is not a non-negative integer (a float, string, bool or negative is a refusal); the derived request fails validation (P5-R3). A plan sends nothing and contacts no upstream. It prints `planned compensation_id=... call_id=... tool=... request_sha256=...` and, for a monetary plan, `target=<minor> <currency>`. *Sources: C3, ADR K.*

### 5.5 Running

**P5-R10. `run` is write-ahead, once, and explicit.** `rewind compensation run COMPENSATION_ID --db PATH --contract PATH --source FILE [--attest-output] [--timeout-ms N] [proxy environment options] --upstream COMMAND...`:

1. Open the journal (lease, `quick_check`, v4), then run compensation restart classification (P5-R12) so a leftover dispatched row is `IN_DOUBT` before anything is sent.
2. Re-derive the request with P5-R3 and P5-R8 from the same contract and source. Its hash must equal the plan event's `payload_sha256`, the contract's compensation-block hash (SHA-256 of its canonical JSON, as in P5-R8) must equal the recorded one, and a monetary target must equal the plan event's `amount_minor`; otherwise refuse (the contract or source changed since the plan).
3. Start the upstream with the proxy's environment rules, perform `initialize`, `notifications/initialized` and discovery, and require the compensating tool to be discovered. A failure here is a refusal, nothing recorded, nothing sent.
4. **One fenced transaction (intent before forward):** require `state = 'COMPENSATION_PLANNED'` and `dispatch_recorded = 0` on this row and no other compensation of the call in a non-`FAILED` state; set `dispatch_recorded = 1`; append `COMPENSATION_INTENT_RECORDED` (hash of the request). If the conditional update changes no row, refuse and send nothing.
5. A second fenced write appends `COMPENSATION_FORWARDED` immediately before the bytes are written. A failure here is `IN_DOUBT` handling (P5-R11), not a refusal.
6. Send exactly one `tools/call` with a fresh JSON-RPC id and no `_rewind` metadata. Wait for its response until `--timeout-ms` (default 30000, at most 600000).
7. On a response, classify it (section 4) and write the outcome in one fenced transaction (P5-R13). On a timeout, an upstream exit, EOF, a malformed reply, or a failed evidence write: P5-R11.
8. Close the upstream. Print the outcome.

Nothing in `run` repeats step 6. There is no loop and no second attempt in any branch. *Sources: C2, C3, C12, `PHASE_0.3_BASELINE.md:44-50`.*

**P5-R11. Unobserved means in doubt.** If the response was not observed and durably recorded, the row becomes `COMPENSATION_IN_DOUBT` with a `COMPENSATION_TRANSPORT_LOST` event (evidence kind `TRANSPORT_LOST`, which the existing `evidence_kind` vocabulary already has) in one fenced write, `terminal_evidence` and `resolved_at` NULL, `resolution_recorded` 0. If that write itself fails, the process exits 1 and restart classification (P5-R12) classifies the row next time. A late response after the transport was marked lost is not recorded (as UD-15 for calls). The exit code is 1 with one `rewind:` line saying the outcome is unknown. *Sources: ADR K, C2.*

**P5-R12. Restart classification of compensations.** Wherever `classify_orphans` runs and at the start of `compensation run` and `compensation resolve`, any `compensation_calls` row with `state = 'COMPENSATION_PLANNED'` and `dispatch_recorded = 1` left by a previous lease holder becomes `COMPENSATION_IN_DOUBT` with one `COMPENSATION_RESTART_IN_DOUBT` event (evidence kind NULL). An undispatched `PLANNED` row is left alone. Nothing is sent, retried or resolved. *Source: `PHASE_2_SPEC.md` S3, P2-R16.*

**P5-R13. The outcome write** is one `Journal.write()` transaction that: updates `compensation_calls` (`state`, `resolution_recorded` 1, `terminal_evidence` `RESPONSE_CONFIRMED`, `resolved_at`; for a monetary result also the five snapshot columns, once, with reversed and remaining from the reported amount); appends one `COMPENSATION_RESPONSE_OBSERVED` event with `payload_sha256` of the response object, `evidence_kind` `RESPONSE_CONFIRMED`, `outcome` equal to the new state, and `amount_minor` for the reported reversed amount; appends nothing else. `COMPLETE` and `PARTIAL` always carry `RESPONSE_CONFIRMED` or, from an operator, `EXTERNALLY_RECONCILED`; the write path refuses any other terminal write, and `verify` reports one (P5-R20). `IN_DOUBT` is never written with `resolved_at`.

### 5.6 Operator resolution and supplemental compensation

**P5-R14. `rewind compensation resolve COMPENSATION_ID --db PATH --decision {COMP_CONFIRMED_COMPLETE,COMP_CONFIRMED_PARTIAL,COMP_CONFIRMED_FAILED,COMP_ACCEPTED_UNKNOWN} [--reversed-minor N] --evidence {EXTERNALLY_RECONCILED,RESPONSE_CONFIRMED} --note TEXT [--supersede]`** (UD-52) records an operator's evidence for a `COMPENSATION_IN_DOUBT` row (never for any other state). One fenced transaction: one `operator_resolutions` row with `compensation_id` set (decision as given, evidence as given, the note rules of UD-27), one `COMPENSATION_RESOLVED` event, and for the three confirmed decisions the matching `compensation_calls` update with `terminal_evidence` as given (`dispatch_recorded` and `resolution_recorded` 1, `resolved_at` set, the snapshot once). `COMP_CONFIRMED_PARTIAL` needs `--reversed-minor` with 0 < N < target for a monetary row and is refused for a non-monetary one unless the contract declared `partial_rule` (UD-48), in which case it stores `FAILED` and the event outcome `PARTIAL_NON_MONETARY`. `COMP_ACCEPTED_UNKNOWN` has NULL evidence, leaves the row `IN_DOUBT` and says so. A resolution on an already-terminal row is refused: terminal states are not edited. Resolutions are append-only; a monetary target for an `IN_DOUBT` row comes from the plan event.

**P5-R15. `rewind compensation supplement COMPENSATION_ID --db PATH --amount-minor N --evidence {EXTERNALLY_RECONCILED,RESPONSE_CONFIRMED} --note TEXT`** is the runtime `RECORD_SUPPLEMENTAL_COMPENSATION` (ADR K). It is allowed only on a monetary row in state `COMPENSATION_PARTIAL`. One fenced transaction: one `compensation_adjustments` row (currency from the parent, `adjustment_amount_minor` N, cumulative and remaining-after computed by the write path from the effective total; the existing trigger re-validates them) and one `COMPENSATION_ADJUSTED` event carrying the evidence kind, the amount and the note. The parent row and its snapshot are never rewritten. An amount that would exceed the target, zero, negative, or a non-integer is refused. The command records money the operator established was reversed; it does not move money and does not contact the upstream.

### 5.7 Reports and verify

**P5-R16. `rewind compensation list --db PATH [--format text|json|markdown] [--call CALL_ID --tx TX_ID]`** and **`rewind report compensation`** (same options) print, per compensation: id, call, tx, compensating tool name, effective status (section 4), stored state, `dispatch_recorded`, evidence, monetary target, effective reversed and remaining with currency and exponent, adjustment count, the event history in `seq` order, and the operator resolutions. Totals: by effective status; monetary totals per currency in minor units (never summed across currencies). They carry `verified_by_rewind: false`, the `guarantees` block of P5-R17 and, for every outcome that came from a response, the words "reported by the upstream". `PLANNED` and in-doubt rows are listed first. Output escaping follows P3-R13; no argument, response or note is printed unescaped; no payload is printed at all (only hashes).

**P5-R17. Existing reports and the guarantees block.** `rewind report reconciliation` and `journal in-doubt` keep their Phase 3 shape and continue to leave out resolution rows that name a compensation (`PHASE_3_SPEC.md` P3-R11). `compensation_execution: false` would be untrue once `run` exists, so every `guarantees` block (`report schema` in text, markdown and JSON, `report reconciliation`, the new reports) becomes `exactly_once: false`, `automatic_retry: false`, `automatic_compensation: false`, `compensation_execution: "operator-run"`. `report schema` otherwise changes only `schema_version`. The help text of `cli.py:500` is updated to say compensation runs only on an explicit command.

**P5-R18. Commands share one preamble.** Each command opens with the lease and the epoch rule of P3-R16 and fails at once with a busy-lock error while a proxy or another command holds the journal. `plan`, `resolve` and `supplement` do not start an upstream. Only `run` does.

**P5-R19. Output safety.** Escaping, no payload printing and `0600` database behaviour follow P3-R13 and `docs/threat-model.md`. Error text for a refused source never echoes the source.

**P5-R20. Verify invariants** (report-only, as UD-12). `verify` reports, from v4:

| ID | Invariant |
| --- | --- |
| I17 | Every `compensation_calls` row has a `PLANNED` event as `seq` 1 and its `call_id, tx_id` references an eligible call at plan time (state `RESPONSE_OBSERVED`, or `IN_DOUBT` with a `CONFIRMED_APPLIED` resolution). |
| I18 | Events are numbered 1 to n per compensation, and the path is valid: `PLANNED`, then optionally `INTENT_RECORDED`, `FORWARDED`, then at most one of `RESPONSE_OBSERVED`, `TRANSPORT_LOST`, `RESTART_IN_DOUBT`; later `RESOLVED` only after an in-doubt event, `ADJUSTED` only after a partial outcome. |
| I19 | `dispatch_recorded = 1` iff an `INTENT_RECORDED` event exists; the intent precedes any `FORWARDED` and any outcome (write-ahead). At most one `INTENT_RECORDED` per compensation. |
| I20 | A row in `COMPLETE`, `PARTIAL` or `FAILED` has `terminal_evidence` `RESPONSE_CONFIRMED` or `EXTERNALLY_RECONCILED`, `resolved_at` set, `resolution_recorded` 1, and a matching outcome event or resolution carrying the same evidence kind. A row in `IN_DOUBT` or `PLANNED` has no `resolved_at`. |
| I21 | Monetary rows: the snapshot satisfies reversed + remaining = target, the target equals the plan event's `amount_minor`, and the currency equals the plan event's. Non-monetary rows have all five columns NULL. |
| I22 | Adjustments and `COMPENSATION_ADJUSTED` events pair one to one in order (equal count, amount and evidence); cumulative never exceeds target; the parent is `COMPENSATION_PARTIAL` when any adjustment exists. |
| I23 | Operator resolutions with a `compensation_id` pair one to one with `COMPENSATION_RESOLVED` events, use the Phase 5 vocabulary and the evidence rule of P5-R14, and belong to an in-doubt compensation at that point. |
| I24 | At most one compensation of a call is not `FAILED` at any time after the first dispatch (no double compensation). |

I13 to I16 (call resolutions) stay as they are and skip rows with a `compensation_id`, as today. The test-side checker covers all of them and runs strictly after every valid-state test.

## 6. Command summary

| Command | Writes | Upstream | Needs v4 | Exit 2 when |
| --- | --- | --- | --- | --- |
| `rewind compensation plan` | one row, one event, epoch | no | yes | ineligible call, source mismatch, validation, version, damage, busy lock |
| `rewind compensation run` | dispatch, events, outcome, epoch | one `tools/call` | yes | refusals before step 4 (P5-R10); exit 1 after intent when the outcome is not `COMPLETE` |
| `rewind compensation resolve` | one resolution, one event, maybe the row | no | yes | not in doubt, evidence rule, note rules |
| `rewind compensation supplement` | one adjustment, one event | no | yes | not `PARTIAL`, amount rules |
| `rewind compensation list`, `rewind report compensation` | epoch only | no | yes | version, damage, busy lock |
| `rewind journal migrate` | schema, epoch, backup | no | no | unchanged plus P5-R6 |

`run` exit codes: 0 `COMPLETE`; 1 `PARTIAL`, `FAILED`, `IN_DOUBT` or a failed evidence write after the intent was recorded; 2 any refusal before the intent was recorded.

Syntax chosen during implementation (step 3), where this section left it open: `rewind compensation plan CALL_ID --db PATH --tx TX_ID --contract PATH --source FILE [--attest-output] [--format text|json]`; `rewind compensation resolve` takes an optional `--contract PATH`, read only to learn whether the block declares `partial_rule` (UD-48), so without it `COMP_CONFIRMED_PARTIAL` on a non-monetary compensation is refused. `--reversed-minor`, `--amount-minor` and `--timeout-ms` are parsed as text, so a float, a sign or a word gives one `rewind:` line and exit 2. `run` discards the upstream's stderr. An observed reply whose outcome write fails is treated as lost: one `COMPENSATION_TRANSPORT_LOST` write is attempted (the request is never sent again), and if that fails too, `run` exits 1 and the next open classifies the row.

Added at the end of step 4 after review (P5-R7, P5-R8, P5-R10 and P5-R14 made precise, no new state): because the proxy hashes a result and an error object with the same encoding, `plan` refuses a source `result` shaped like a JSON-RPC error object (`code`, `message`, optional `data`) and a result with `isError: true`; `run` refuses with exit 2, before the intent, a request that does not fit in `--max-frame-bytes`; a reply nested too deeply to decode is a malformed reply (`COMPENSATION_IN_DOUBT`); `resolve --contract` refuses a block whose hash differs from the plan's.

## 7. Invariants **[PROPOSED]**

I1 to I16 stay. I3 and I4 are unchanged because no compensation event is written to `journal_events` (the parent call is never touched by plan, run or resolve). I17 to I24 are in P5-R20.

## 8. Schema v4 in detail

```sql
CREATE TABLE compensation_events (
    event_id INTEGER PRIMARY KEY,
    compensation_id TEXT NOT NULL,
    seq INTEGER NOT NULL CHECK (seq >= 1),
    event_type TEXT NOT NULL CHECK (event_type IN (
        'COMPENSATION_PLANNED', 'COMPENSATION_INTENT_RECORDED', 'COMPENSATION_FORWARDED',
        'COMPENSATION_RESPONSE_OBSERVED', 'COMPENSATION_TRANSPORT_LOST',
        'COMPENSATION_RESTART_IN_DOUBT', 'COMPENSATION_RESOLVED', 'COMPENSATION_ADJUSTED')),
    evidence_kind TEXT CHECK (evidence_kind IS NULL OR evidence_kind IN
        ('RESPONSE_CONFIRMED', 'EXTERNALLY_RECONCILED', 'TRANSPORT_LOST')),
    outcome TEXT,
    payload_sha256 TEXT CHECK (payload_sha256 IS NULL OR length(payload_sha256) = 64),
    amount_minor INTEGER CHECK (amount_minor IS NULL OR amount_minor >= 0),
    currency_code TEXT CHECK (currency_code IS NULL OR currency_code GLOB '[A-Z][A-Z][A-Z]'),
    detail TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (compensation_id, seq),
    FOREIGN KEY (compensation_id) REFERENCES compensation_calls (compensation_id)
);
```

The exact text is fixed by test P5-01. `outcome` and `detail` are write-path vocabularies, reported by `verify` (UD-24 reasoning), not CHECKs. Triggers: `prevent_compensation_events_update` and `..._delete`. The replaced trigger:

```sql
CREATE TRIGGER prevent_compensation_snapshot_update
BEFORE UPDATE OF target_amount_minor, reversed_amount_minor, remaining_amount_minor,
    currency_code, minor_unit_exponent
ON compensation_calls
WHEN OLD.target_amount_minor IS NOT NULL OR OLD.reversed_amount_minor IS NOT NULL
  OR OLD.remaining_amount_minor IS NOT NULL OR OLD.currency_code IS NOT NULL
  OR OLD.minor_unit_exponent IS NOT NULL
BEGIN SELECT RAISE(ABORT, 'compensation snapshot columns are immutable'); END;
```

| | v3 | v4 |
| --- | --- | --- |
| `schema_meta.schema_version` check | `= 3` | `= 4` |
| Tables / triggers / indexes | 9 / 8 / 4 | 10 / 10 / 5 |
| `compensation_calls` text and CHECKs | | identical |
| snapshot trigger | any `UPDATE OF` refused | refused once any snapshot column is set |

A monetary snapshot is set once, at the first established outcome (observed or operator-recorded), as the "initial compensation monetary snapshot" of ADR K; the plan's target lives in the `PLANNED` event until then. Adjustments extend it. `COMPLETE` by adjustments cannot be stored (section 4), so it is derived.

## 9. Failure semantics

| Failure | Result |
| --- | --- |
| Crash or error before the intent transaction of `run` | Nothing sent; the row is still undispatched `PLANNED`. |
| Crash after the intent transaction, before or after the bytes are written | Unknown whether it was sent. Next open: `COMPENSATION_IN_DOUBT` (P5-R12). Never re-sent. |
| Upstream exits, times out, sends garbage, or the evidence write fails | `COMPENSATION_IN_DOUBT`, exit 1 (P5-R11). Never re-sent. |
| Response observed, outcome write fails | The write is retried zero times; the row is classified at the next open; the observed response is not stored (only its hash would have been). |
| Fencing or lock failure | `FencingError`, `LeaseError` or lease busy, exit 2 or 1 as in P5-R10, nothing written after the failure point. |
| Damaged journal, `SQLITE_FULL`, I/O | Classified as in Phase 2, one `rewind:` line, refused and never repaired (C5). |
| Two operators run or resolve the same compensation | The lock serialises them; the second finds `dispatch_recorded = 1` or a terminal state and is refused. |
| The upstream applied the compensation but the proxy was killed | Same as a call (UD-19): `IN_DOUBT`; an operator records what they established. REWIND never reconciles it itself. |

## 10. Observable changes to earlier behaviour

| Change | Reason |
| --- | --- |
| New journals are schema version 4; `proxy` and `journal init` refuse v1 to v3 until `migrate`. | P5-R4, P5-R5 |
| `migrate` reaches v4 from v1, v2 and v3. | P5-R6 |
| Contracts may carry `compensation`; contracts without it are unchanged. | P5-R2 |
| `verify` prints I17 to I24 for v4. | P5-R20 |
| `report schema` prints `schema_version: 4`; every `guarantees` block replaces `compensation_execution: false` with `"operator-run"` and adds `automatic_compensation: false`; `phase` is left alone. | P5-R17 |
| A Phase 4 build refuses a v4 journal. | C6 |
| Phase 3 and Phase 4 tests that assert "a new journal is version 3" or "migrate ends at version 3" are updated to 4 or parametrised by source version, as Phase 3 did. | P5-R6 |

No change to the proxy session, JSON-RPC behaviour, restart classification of calls, the exit codes of `rewind proxy`, or the benchmark outputs apart from the schema version string.

## 11. Error types and exit codes

No new exit code. New error types: `CompensationRefusedError(JournalError)` for the refusals of P5-R7 to P5-R9, P5-R14, P5-R15 (CLI: one `rewind:` line, exit 2) and `CompensationContractError(ContractError)` for load-time failures of P5-R2. Everything else reuses the Phase 2 and Phase 3 classes and the `docs/operations.md` table.

## 12. Risks

| # | Risk | Mitigation |
| --- | --- | --- |
| 1 | A compensation is read as proof that the original effect was undone. | Statuses say "reported by the upstream"; `verified_by_rewind: false` everywhere; docs (P5-R16). |
| 2 | `FAILED` from an error response is read as "nothing changed". | Section 4 wording; output wording; the state means "the upstream reported failure". |
| 3 | A second compensating call double-reverses money. | One non-`FAILED` compensation per call (P5-R9, P5-R10 step 4, I24); the intent transaction is conditional; no retry path exists. |
| 4 | Operator supplies a wrong source file. | Hash checks against the journal (P5-R8); the request hash is recorded and re-checked at `run`. The attested output of an `IN_DOUBT` call is the operator's statement and is marked as such. |
| 5 | Contract changes between plan and run. | Request hash and block hash compared at `run` (P5-R10 step 2). |
| 6 | Schema v4 is a second forward-only migration in two phases. | Same machinery, same backup, per-statement fault tests for every source version (P5-10 to P5-16). |
| 7 | Derived `EFFECTIVELY_COMPLETE` and `PARTIAL_NON_MONETARY` are not the stored state, so a raw SQL reader sees `PARTIAL` or `FAILED`. | Every report derives them; docs and `docs/schema.md` say so; stored states never claim more than the CHECKs allow (UD-48). |
| 8 | A direct SQL writer bypasses the write path. | `verify` I17 to I24; the threat model is unchanged. |
| 9 | The upstream may not be idempotent for the compensating call, and a lost response leaves the amount unknown. | That is `IN_DOUBT` by design; no retry; operator evidence. |
| 10 | Timeouts differ per host. | `--timeout-ms`; tests use event-driven fake upstream hooks, not wall-clock races. |
| 11 | Fixed-point amounts: floats in a response are rejected rather than rounded. | P5-R9, section 4 (non-integer is `IN_DOUBT`). |
| 12 | The note can hold secrets. | As Phase 3 risk 7. |

## 13. Decisions

Status of every row: **Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review.**

| ID | Decision | Options | Recommendation (adopted) | Trade-off | Status |
| --- | --- | --- | --- | --- | --- |
| UD-45 | Where compensation intent and history live, and how a monetary row can leave `PLANNED`. | (a) no schema change; (b) additive v4: `compensation_events` plus a set-once snapshot trigger; (c) v4 rebuilding `compensation_calls` with new columns and CHECKs | (b) | (a) is impossible for money (section 1.4) and records no hash of what was sent, so C3 would hold only as a flag. (c) rebuilds the parent of two foreign keys and of the triggers that name it, with the fingerprint trap of `PHASE_2_SPEC.md` 5.3. (b) is additive: one table, two triggers, one replaced trigger. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-46 | Trigger for a compensation. | (a) explicit operator `plan` and `run` only; (b) automatic on failure or timeout; (c) automatic after `CONFIRMED_APPLIED` | (a) | (b) and (c) execute side effects nobody asked for and break C2 and ADR L. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-47 | Contract shape. | (a) optional `compensation` block, same contract version 1, same file, no chains; (b) separate compensation contract file; (c) contract version 2 | (a) | (b) splits one tool's meaning across files. (c) breaks "contracts without it load unchanged". Chains are refused because a compensation of a compensation has no written basis. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-48 | Partial non-monetary compensation. | (a) not supported; (b) derived status: stored `FAILED` plus a `PARTIAL_NON_MONETARY` outcome event, only where the contract declares `partial_rule`; (c) rebuild `compensation_calls` so `PARTIAL` can be non-monetary | (b) | The v3 `PARTIAL` CHECK needs monetary columns (section 1.4), so (c) is a table rebuild (UD-45 (c)). (a) leaves a named Phase 5 item undone. (b) keeps every stored state truthful and puts the partial fact in append-only evidence. Cost: readers must use the report, not the raw column (risk 7). | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-49 | Argument mapping language. | (a) per argument exactly one of `path`, `const`, `logic` using the existing bounded path and JSON logic; (b) a new templating language; (c) free-form code | (a) | The evaluator and its limits exist and are tested; (b) and (c) add an attack surface. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-50 | How an outcome is derived from the response. | (a) contract rules over the observed `result` (error/`isError` → `FAILED`, `success_rule`, monetary reported amount, else `IN_DOUBT`); (b) any non-error response is `COMPLETE`; (c) operator always decides | (a) | (b) claims success from silence about content. (c) makes `RESPONSE_CONFIRMED` unreachable. (a) records what the upstream reported and leaves the rest in doubt. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-51 | Where mapping inputs come from. | (a) operator `--source FILE`, hash-checked against the journal; (b) store arguments and responses in the journal; (c) mapping from the hash only | (a) | (b) stores payloads REWIND deliberately does not keep (risk of secrets). (c) cannot build a request. (a) costs an operator step and gives no hash check for an `IN_DOUBT` call's output (marked `output_attested`). | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-52 | Operator resolution vocabulary for compensations. | (a) four `COMP_*` decisions, write path and `verify`; (b) reuse the call vocabulary; (c) SQL `CHECK` | (a) | (b) would conflate "call applied" with "compensation complete". (c) forces a rebuild of `operator_resolutions` (UD-24). | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-53 | Supplemental compensation is a CLI command and an event pair. | (a) `compensation supplement` writing an adjustment plus a `COMPENSATION_ADJUSTED` event; (b) adjustment row only | (a) | The adjustment table has no evidence column; (b) would make the evidence unrecordable. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-54 | Timeout and exit codes of `run`. | fixed table in section 6 / reuse 0, 1, 2 differently | the table in section 6 | One new meaning of 1 ("ran, not complete") that scripts can rely on; no new code. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |

UD-1 to UD-44 not listed keep their earlier status. UD-24 (vocabulary not a SQL `CHECK`) is used by UD-52.

## 14. Implementation sequence

Every step ends with `pytest -q -rs`, `ruff check src tests examples`, `ruff format --check src tests examples` and `mypy` all green, small conventional commits on `phase-5`, a hand-off note, and no result claimed that was not obtained.

1. **Step 1 (this step): documentation only.** This spec and the test plan.
2. **Step 2: contract model, storage, state machine, migration.** Tests first: P5-01 to P5-09 (schema v4, gate, probe), P5-10 to P5-16 (migration), P5-20 to P5-29 (contract block, mapping, eligibility, plan, outcome classification, intent write, restart classification, resolve, supplement, as library calls). Files: `contracts/models.py`, `contracts/loader.py`, `contracts/jsonpath.py` (read), new `compensation/` package (derivation, classification), `journal/schema.sql` (v4), new `schema_v3.sql`, `integrity.py`, `migrate.py`, `backup.py`, `store.py`, `errors.py`; Phase 3/4 tests that pin version 3 updated as section 10 says; `tests/support/invariants.py` learns I17 to I24.
3. **Step 3: CLI, reports, verify.** Tests first: P5-30 to P5-49 (plan/run/resolve/supplement commands with real subprocesses against the fake upstream, kill points, reports), P5-50 to P5-58 (invariants), P5-60 and P5-61 (interplay). Files: `cli.py`, `reporting.py`, `invariants.py`, a small upstream runner for `run`, `tests/support/fake_upstream.py` (compensation behaviours).
4. **Step 4: docs and release.** `docs/PHASE_5_ACCEPTANCE.md` from actual output, `CHANGELOG.md` 0.5.0, README, `docs/operations.md`, `docs/contract-format.md`, `docs/schema.md`, `docs/migration.md`, `docs/threat-model.md` if needed, `docs/traceability.md`, version 0.5.0 in `pyproject.toml` and `rewind.__version__`, release-doc tests (P5-70 to P5-72). Record what ran and what did not (macOS and other Python versions by the PR's CI only).

## Appendix A. Requirement-to-test index

The full table is in `docs/PHASE_5_TEST_PLAN.md` section 8.
