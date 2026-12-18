# Journal schema

`src/rewind/journal/schema.sql` is schema version 4, the current version (Phase 5). `src/rewind/journal/schema_v3.sql`, `schema_v2.sql` and `schema_v1.sql` are the frozen Phase 3/4, Phase 2 and Phase 1 texts. They are kept only so older journals can be verified before migration and so tests can build them.

## Version 4

Version 4 differs from version 3 in exactly three places (UD-45):

1. `schema_meta.schema_version` has `CHECK (schema_version = 4)`.
2. A new append-only table `compensation_events` holds the history of every compensation, with the index `idx_compensation_events_parent` on `(compensation_id, seq)` and the triggers `prevent_compensation_events_update` and `prevent_compensation_events_delete`.
3. `prevent_compensation_snapshot_update` is replaced by a set-once version: the five monetary snapshot columns of `compensation_calls` can be set once, while all five are still NULL, and are immutable afterwards. A snapshot inserted complete still works.

Nothing else changed. `compensation_calls` keeps its text and CHECKs (it is the parent of two foreign keys and is not rebuilt), and `compensation_adjustments`, `operator_resolutions`, `tool_calls` and `journal_events` are byte-identical to version 3. The inventory goes from 21 to 25 objects (10 tables, 10 triggers, 5 indexes).

`compensation_events` columns: `event_id`, `compensation_id` (foreign key to `compensation_calls`), `seq` (1 to n per compensation, unique with the id), `event_type`, `evidence_kind` (NULL, `RESPONSE_CONFIRMED`, `EXTERNALLY_RECONCILED` or `TRANSPORT_LOST`), `outcome`, `payload_sha256` (64 hex characters or NULL), `amount_minor` (NULL or at least 0), `currency_code` (NULL or three upper-case letters), `detail` and `created_at`. The eight event types are `COMPENSATION_PLANNED`, `COMPENSATION_INTENT_RECORDED`, `COMPENSATION_FORWARDED`, `COMPENSATION_RESPONSE_OBSERVED`, `COMPENSATION_TRANSPORT_LOST`, `COMPENSATION_RESTART_IN_DOUBT`, `COMPENSATION_RESOLVED` and `COMPENSATION_ADJUSTED`. `outcome` and `detail` are write-path vocabularies that `verify` reports, not CHECKs (UD-24 reasoning).

What a row means:

- **Plan.** One `compensation_calls` row in `COMPENSATION_PLANNED` with `dispatch_recorded = 0` and the five snapshot columns NULL, plus a `COMPENSATION_PLANNED` event holding the hash of the compensating request and, for a monetary plan, the target in `amount_minor` and `currency_code`. The target lives in that event until an outcome is established.
- **Intent.** `dispatch_recorded = 1` and `COMPENSATION_INTENT_RECORDED` in one transaction, then `COMPENSATION_FORWARDED` just before the request is written. A row that is `COMPENSATION_PLANNED` with `dispatch_recorded = 1` is dispatched with no outcome.
- **Outcome.** The state, `resolution_recorded = 1`, `terminal_evidence`, `resolved_at` and, for a monetary outcome, the snapshot (set once) are written with one `COMPENSATION_RESPONSE_OBSERVED` event. A lost reply is `COMPENSATION_IN_DOUBT` with `COMPENSATION_TRANSPORT_LOST`; a dispatched row found at restart is `COMPENSATION_IN_DOUBT` with `COMPENSATION_RESTART_IN_DOUBT`.
- **Operator.** A compensation resolution is one `operator_resolutions` row with `compensation_id` set (decisions `COMP_CONFIRMED_COMPLETE`, `COMP_CONFIRMED_PARTIAL`, `COMP_CONFIRMED_FAILED`, `COMP_ACCEPTED_UNKNOWN`; UD-52) and one `COMPENSATION_RESOLVED` event. A supplemental reversal is one `compensation_adjustments` row and one `COMPENSATION_ADJUSTED` event.

Effective status (`COMPLETE`, `EFFECTIVELY_COMPLETE`, `PARTIAL`, `PARTIAL_NON_MONETARY`, `FAILED`, `IN_DOUBT`, `PLANNED`, `DISPATCHED_UNOBSERVED`) is derived in Python for reports and never stored.

## Version 3

Version 3 differs from version 2 in exactly two places:

1. `schema_meta.schema_version` has `CHECK (schema_version = 3)`.
2. The `journal_events.event_type` check also accepts `OPERATOR_RESOLVED`, the event that `rewind journal resolve` appends (seven event types now).

Nothing else changed: no new table, index or trigger (still 9 tables, 8 triggers, 4 indexes, 21 objects), and `tool_calls` and `operator_resolutions` are untouched. `operator_resolutions` has existed since version 1 and was empty until this release; its columns are `resolution_id`, `call_id`, `tx_id`, `compensation_id` (NULL for a call resolution; set by a compensation resolution from version 4), `decision`, `evidence`, `note` and `created_at`. It rejects `UPDATE` and `DELETE`.

The decision vocabulary (`CONFIRMED_APPLIED`, `CONFIRMED_NOT_APPLIED`, `ACCEPTED_UNKNOWN`) and the evidence rule are not SQL `CHECK`s (UD-24). The write path enforces them and `rewind journal verify` reports a violation (I14, I15), so a later phase can add a decision without rebuilding the table. A direct SQL writer can bypass the write path; that is why `verify` exists.

A resolution is two rows in one transaction: one `operator_resolutions` row and one `OPERATOR_RESOLVED` event whose `evidence_kind` equals the row's `evidence` (NULL for `ACCEPTED_UNKNOWN`) and whose payload hash is NULL. The call's `tool_calls.state` stays `IN_DOUBT`. The current resolution of a call is the row with the highest `resolution_id`; earlier rows stay as history.

## Version 2

Version 2 differs from version 1 in exactly two places:

1. `schema_meta.schema_version` has `CHECK (schema_version = 2)`.
2. The `journal_events.event_type` check also accepts `RESTART_IN_DOUBT`, the event that restart classification appends.

Nothing else changed: no new table, index or trigger, and `tool_calls` is untouched (its state check already contains `IN_DOUBT`). The inventory stays at 21 objects. The version lives in `schema_meta` only. `PRAGMA user_version` is not used. A migration overwrites `schema_meta.applied_at` and keeps no history table.

Verification dispatches on the declared version. Version 4 is checked against `schema.sql`, version 3 against `schema_v3.sql`, version 2 against `schema_v2.sql`, version 1 against `schema_v1.sql`. A version below 1 or an unreadable value is corruption. A version above 4 raises `UnsupportedSchemaVersionError`, and a version 1, 2 or 3 journal raises `MigrationRequiredError` where migration is required (see [migration.md](migration.md)). A Phase 3 or Phase 4 build refuses a version 4 journal as an unsupported version, a Phase 2 build refuses a version 3 journal, and a Phase 1 build sees a version 3 journal as a DDL fingerprint mismatch. None of them modifies it (a Phase 1 or Phase 2 build was not run against version 4).

Each migration step rebuilds `journal_events` and `schema_meta` by renaming the old table away and creating the new one from the exact text of the target version. From version 1 the two steps run in one transaction. It never renames a new table into place, because `ALTER TABLE ... RENAME` writes a quoted name that would not match the canonical fingerprint. Neither table is a foreign key parent, so foreign keys stay on. A test compares a migrated journal with a freshly created one (identical fingerprints, columns, foreign keys and indexes).

Connection settings, applied before `BEGIN IMMEDIATE`:

- `journal_mode=WAL`
- `synchronous=FULL` (2)
- `foreign_keys=ON` (1)
- `busy_timeout=5000`
- `fullfsync=ON` on macOS only

## Inventory

Explicit objects, excluding SQLite's internal `sqlite_%` rows: 10 tables, 10 triggers, 5 indexes, 25 total in version 4 (versions 1 to 3: 9 tables, 8 triggers, 4 indexes, 21 total).

### Tables named by the baseline

- `schema_meta`
- `proxy_leases`
- `tool_calls`
- `journal_events`
- `compensation_calls`
- `compensation_adjustments`
- `operator_resolutions`

### Proposed tables

The baseline requires nine tables and does not name the other two. These names are a proposal:

- `transactions` — the `tx_id` that the composite parent key is scoped to
- `proxy_sessions` — the proxy process that opened that transaction

### Proposed indexes

The baseline requires four explicit indexes and does not name them:

- `idx_journal_events_call` on `(call_id, tx_id)`
- `idx_compensation_adjustments_parent` on `(compensation_id, cumulative_reversed_minor)`
- `idx_operator_resolutions_call` on `(call_id, tx_id)`
- `idx_tool_calls_business_key` on `(business_key, tx_id) WHERE business_key IS NOT NULL`

The partial index exists so a changed `WHERE` clause is visible to the integrity check.

## Parent calls

```sql
FOREIGN KEY (parent_call_id, tx_id) REFERENCES tool_calls(call_id, tx_id)
CHECK (parent_call_id IS NULL OR parent_call_id != call_id)
```

A parent in another transaction does not match the composite key. A row cannot parent itself.

## Compensation

Monetary amounts are integer minor units. `target_amount_minor`, `reversed_amount_minor`, `remaining_amount_minor`, `currency_code`, and `minor_unit_exponent` are all null or all non-null. For a monetary row, reversed plus remaining equals target.

- `COMPENSATION_PARTIAL` requires reversed > 0 and remaining > 0.
- `COMPENSATION_FAILED` requires dispatch, resolution, `resolved_at`, and evidence `RESPONSE_CONFIRMED` or `EXTERNALLY_RECONCILED`. A monetary failure has reversed 0 and remaining equal to target.
- `COMPENSATION_IN_DOUBT` requires `resolved_at` to be null. It is not terminal.
- `COMPENSATION_COMPLETE` is terminal. A non-monetary completion leaves the monetary columns null.

`validate_comp_adjustment_insert` allows an adjustment only when the parent is `COMPENSATION_PARTIAL`, the currency matches, the amount is positive, the cumulative equals the prior cumulative plus the adjustment, the cumulative does not exceed the target, and remaining-after equals target minus cumulative.

`prevent_compensation_snapshot_update` is an `UPDATE OF` trigger on the five snapshot columns. In version 4 it fires only when the old row already has a snapshot column set: the first outcome sets the snapshot once, and any later change, even to the current value, is rejected. In versions 1 to 3 any update of those columns was rejected. An update that omits those columns can still change state.

Journal events, compensation events, adjustments, and operator resolutions reject `UPDATE` and `DELETE`.

Effective totals, computed in Python rather than a view (a view would be a 26th object):

```text
effective_reversed = COALESCE(MAX(adjustments.cumulative_reversed_minor),
                              compensation_calls.reversed_amount_minor)
effective_remaining = target_amount_minor - effective_reversed
```

## Integrity

Verification compares the live database with a reference built from `schema.sql`:

- object names and types
- SHA-256 of canonical DDL text
- `PRAGMA table_info`
- `PRAGMA foreign_key_list`
- `PRAGMA index_list` and `PRAGMA index_info`
- `PRAGMA foreign_key_check`
- the declared schema version (4, or 1 to 3 only before migration) and a lease row

The canonical form preserves string literals and quoted identifiers, drops comments outside them, and rejoins tokens with single spaces. It does not reorder expressions. A formatting-only edit matches. A changed token does not.

Any mismatch raises `JournalCorruptionError`.

`rewind journal verify` and `rewind proxy` also run `PRAGMA quick_check` in the adoption transaction, which reads pages that the schema comparison does not. `rewind journal verify` additionally reports data invariants that one journal can show by itself: I1 (events numbered 1 to n), I2 (first event is `INTENT_RECORDED`), I3 (state matches the last event), I4 (events form a valid path), I5 (evidence fields), I8 (at most one `RESTART_IN_DOUBT`) and, from version 3, I13 (a resolution row only on an `IN_DOUBT` call), I14 (decision in the vocabulary), I15 (`ACCEPTED_UNKNOWN` has no evidence, each confirmed decision has evidence) and I16 (each resolution row has one matching `OPERATOR_RESOLVED` event, and the reverse). I3 and I4 accept `OPERATOR_RESOLVED` after `IN_DOUBT`; a repeated `IN_DOUBT` without a resolution between is still a violation. I13 to I16 skip rows with a `compensation_id`. From version 4, compensations are judged by I17 (a `COMPENSATION_PLANNED` event first, on a call that was eligible at plan time), I18 (events numbered 1 to n on a valid path), I19 (`dispatch_recorded = 1` exactly when one `COMPENSATION_INTENT_RECORDED` exists, and it precedes any forward and outcome), I20 (terminal states carry `RESPONSE_CONFIRMED` or `EXTERNALLY_RECONCILED`, `resolved_at` and a matching event or resolution; `IN_DOUBT` and `PLANNED` have no `resolved_at`), I21 (a monetary snapshot adds up and matches the plan's target and currency; non-monetary rows have none), I22 (adjustments pair with `COMPENSATION_ADJUSTED` events by count and amount, each event carries `EXTERNALLY_RECONCILED` or `RESPONSE_CONFIRMED` because the adjustment row has no evidence column, and the cumulative stays within the target), I23 (compensation resolutions pair with `COMPENSATION_RESOLVED` events, use the Phase 5 vocabulary and evidence rule, and each follows an event that left the compensation in doubt) and I24 (at most one compensation of a call is not `FAILED` after the first dispatch). The report does not change an exit code or a row.

## Tool-call states and restart

`INTENT_RECORDED`, `FORWARDED` and `CANCEL_REQUESTED` are non-terminal. When `rewind proxy` starts on an existing journal, rows that a previous lease holder left in one of those states become `IN_DOUBT`, each with one `RESTART_IN_DOUBT` event whose evidence kind and payload hash are NULL. Nothing is sent upstream, retried or resolved.

A call that has been resolved is still `IN_DOUBT`. Nothing moves a call out of that state: a resolution records an operator's evidence next to it, see [operations.md](operations.md#reconciling-an-in_doubt-call).
