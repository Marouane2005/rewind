# Journal schema

`src/rewind/journal/schema.sql` is schema version 2, the current version. `src/rewind/journal/schema_v1.sql` is the frozen Phase 1 text. It is kept only so a version 1 journal can be verified before migration and so tests can build one. A new database is one with no user objects in `sqlite_master`. Bootstrap creates version 2 directly (it never goes through version 1) and seeds `schema_meta.schema_version = 2` and `proxy_leases.epoch = 1` in one transaction. An existing database is verified and is never rebuilt over.

## Version 2

Version 2 differs from version 1 in exactly two places:

1. `schema_meta.schema_version` has `CHECK (schema_version = 2)`.
2. The `journal_events.event_type` check also accepts `RESTART_IN_DOUBT`, the event that restart classification appends.

Nothing else changed: no new table, index or trigger, and `tool_calls` is untouched (its state check already contains `IN_DOUBT`). The inventory stays at 21 objects. The version lives in `schema_meta` only. `PRAGMA user_version` is not used. A migration overwrites `schema_meta.applied_at` and keeps no history table.

Verification dispatches on the declared version. Version 2 is checked against `schema.sql`, version 1 against `schema_v1.sql`. A version below 1 or an unreadable value is corruption. A version above 2 raises `UnsupportedSchemaVersionError`, and a version 1 journal raises `MigrationRequiredError` where migration is required (see [migration.md](migration.md)). A Phase 1 build sees a version 2 journal as a DDL fingerprint mismatch and does not modify it.

The migration rebuilds `journal_events` and `schema_meta` by renaming the old table away and creating the new one from the exact version 2 text. It never renames a new table into place, because `ALTER TABLE ... RENAME` writes a quoted name that would not match the canonical fingerprint. Neither table is a foreign key parent, so foreign keys stay on. A test compares a migrated journal with a freshly created one (identical fingerprints, columns, foreign keys and indexes).

Connection settings, applied before `BEGIN IMMEDIATE`:

- `journal_mode=WAL`
- `synchronous=FULL` (2)
- `foreign_keys=ON` (1)
- `busy_timeout=5000`
- `fullfsync=ON` on macOS only

## Inventory

Explicit objects, excluding SQLite's internal `sqlite_%` rows: 9 tables, 8 triggers, 4 indexes, 21 total.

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

`prevent_compensation_snapshot_update` is an `UPDATE OF` trigger on the five snapshot columns. Setting a snapshot column, even to its current value, is rejected. An update that omits those columns can still change state.

Journal events, adjustments, and operator resolutions reject `UPDATE` and `DELETE`.

Effective totals, computed in Python rather than a view (a view would be a 22nd object):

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
- the declared schema version (2, or 1 only before migration) and a lease row

The canonical form preserves string literals and quoted identifiers, drops comments outside them, and rejoins tokens with single spaces. It does not reorder expressions. A formatting-only edit matches. A changed token does not.

Any mismatch raises `JournalCorruptionError`.

`rewind journal verify` and `rewind proxy` also run `PRAGMA quick_check` in the adoption transaction, which reads pages that the schema comparison does not. `rewind journal verify` additionally reports data invariants that one journal can show by itself: I1 (events numbered 1 to n), I2 (first event is `INTENT_RECORDED`), I3 (state matches the last event), I4 (events form a valid path), I5 (evidence fields) and I8 (at most one `RESTART_IN_DOUBT`). The report does not change an exit code or a row.

## Tool-call states and restart

`INTENT_RECORDED`, `FORWARDED` and `CANCEL_REQUESTED` are non-terminal. When `rewind proxy` starts on an existing journal, rows that a previous lease holder left in one of those states become `IN_DOUBT`, each with one `RESTART_IN_DOUBT` event whose evidence kind and payload hash are NULL. Nothing is sent upstream, retried or resolved.
