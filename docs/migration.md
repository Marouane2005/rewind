# Migrating a journal to version 4

Phase 1 journals are schema version 1, Phase 2 journals are version 2, and Phase 3 and Phase 4 journals are version 3. This build (0.5.0) creates version 4 and refuses to run `rewind proxy`, `rewind journal init`, `rewind journal in-doubt`, `rewind journal resolve`, `rewind report reconciliation`, `rewind report compensation` and every `rewind compensation` command on an older journal until you migrate it. Migration is an explicit command. It never happens as a side effect of opening a journal. `rewind journal verify` and `rewind report schema` still open a version 1, 2 or 3 journal and report `migration_required`.

## Version 3 to version 4

Version 4 adds the append-only `compensation_events` table with its index and two triggers, makes the compensation snapshot trigger set-once, and moves the `schema_meta` version check to 4 (see [schema.md](schema.md#version-4)). The steps, in one transaction: rebuild `schema_meta` from the version 4 text, create `compensation_events`, its index and its two triggers, drop `prevent_compensation_snapshot_update` and create the set-once version. No row of any other table changes, including compensation rows or operator resolutions that a direct SQL writer may have inserted (`journal verify` then reports what they break, I17 to I23). Example, on a version 3 journal:

```console
$ rewind compensation list --db ./rewind.sqlite
rewind: journal is at schema version 3 and must be migrated first: run 'rewind journal migrate --db rewind.sqlite'
$ rewind journal migrate --db ./rewind.sqlite
rewind: migrated journal schema version 3 -> 4 (lease epoch 3 -> 4, applied_at 2026-12-18T13:36:03Z)
migrated journal from schema version 3 to 4
schema_version: 4
lease_epoch: 4
backup: rewind.sqlite.v3-backup-20261218T133603Z-e3
$ rewind journal migrate --db ./rewind.sqlite
journal is already at schema version 4; nothing to migrate
schema_version: 4
lease_epoch: 5
```

This output was produced by the commands shown on a version 3 journal built by the frozen Phase 4 sources (the test fixture). A version 1 or 2 journal goes to version 4 in one command: one backup named after the source version, one transaction, no intermediate version visible to another connection.

## Version 2 to version 3 (Phase 3)

The step below also runs as part of a version 1 or 2 to 4 migration. Version 3 adds one event type, `OPERATOR_RESOLVED`, and moves the `schema_meta` version check to 3 (see [schema.md](schema.md#version-3)). No tool-call row, event, compensation row or operator resolution is changed. A version 2 journal has no resolutions, so the migration only rebuilds `journal_events` and `schema_meta`. Example, from the Phase 3 release (version 0.3.0, when version 3 was the latest), on a version 2 journal:

```console
$ rewind journal migrate --db ./rewind.sqlite
rewind: migrated journal schema version 2 -> 3 (lease epoch 3 -> 4, applied_at 2026-12-06T13:16:23Z)
migrated journal from schema version 2 to 3
schema_version: 3
lease_epoch: 4
backup: ./rewind.sqlite.v2-backup-20261206T131623Z-e3
$ rewind journal migrate --db ./rewind.sqlite
journal is already at schema version 3; nothing to migrate
schema_version: 3
lease_epoch: 5
```

The migration is a table of steps (1 to 2, 2 to 3, 3 to 4) and `migrate` runs every step from the source version to the latest in one transaction, with one backup (named `.v1-backup-`, `.v2-backup-` or `.v3-backup-`, verified as the source version).

## Version 1 to version 2 (Phase 2)

The step below also runs as the first step of a version 1 to 4 migration.

### What changes

Version 2 adds one event type, `RESTART_IN_DOUBT`, and moves the `schema_meta` version check to 2. The object inventory is the same (9 tables, 8 triggers, 4 indexes, 21 objects). No tool-call row, event, compensation row or operator resolution is changed. Only the lease row (new epoch, new token, lock identity, holder, time) and `schema_meta` (`schema_version`, `applied_at`) change. There is no migration history table: `applied_at` is overwritten and the step is reported on stderr.

## Procedure (any source version)

1. Stop every process that uses the journal. A running proxy holds the lock, and `migrate` fails at once with a busy-lock error (exit 2) instead of waiting.
2. Make sure the directory of the database has room for a second copy of the database. The backup is mandatory and is written next to the journal.
3. Run:

   ```bash
   rewind journal migrate --db ./rewind.sqlite
   ```

4. On success the command prints the old and new version, `schema_version: 4`, `lease_epoch: <E + 1>` and `backup: <path>`, and exits 0. Keep the backup file until you are satisfied with the new journal. REWIND never reads or deletes it again.
5. Start the proxy as usual. The first start also classifies calls that a crash left unfinished (see [operations.md](operations.md#restart-classification)).

Running `migrate` on a journal that is already at version 4 changes nothing except the epoch (every open adopts the journal). It prints that the journal is already at version 4, creates no backup and exits 0.

## The backup

The backup is named `<db>.v<source version>-backup-<UTC timestamp>-e<epoch before the command>` (`.v1-backup-`, `.v2-backup-` or `.v3-backup-`) in the same directory, mode `0600`. It is written with SQLite's online backup API to a temporary file created exclusively and without following links, flushed to stable storage, opened again read-only and compared with the journal (it must verify as the source version and contain the same preserved rows), and only then published with a hard link and a directory flush. It is a single self-contained file, so unlike the live journal it does not need a `-wal` file beside it.

- If anything already exists at the target name (file, directory or symbolic link, even a dangling one), `migrate` exits 2 with a migration error before writing anything. It never replaces or follows it.
- If the backup cannot be written or does not match, `migrate` exits 2 and the journal is untouched. Files that run created are removed.
- If a run is killed while writing, a `*.v<source version>-backup-*.tmp` file can remain. The next run names it on stderr. REWIND does not delete it.

## If migration fails

The whole migration is one transaction. Any failure (SQL error, verification failure, full disk, I/O error, a crash) rolls back, and the journal is a verified journal at its source version with its old epoch (including a version 1 or 2 journal whose combined migration to 4 failed). Fix the cause and run the command again. A journal that fails verification at its declared version before migration is reported as corruption and is not migrated: REWIND never repairs a journal.

| Situation | Result |
| --- | --- |
| Version 1, 2 or 3 journal, `rewind proxy`, `rewind journal init`, `journal in-doubt`, `journal resolve`, `report reconciliation`, `report compensation` or any `rewind compensation` command | Exit 2, `MigrationRequiredError`, the message names the migrate command, nothing is written |
| Version 1, 2 or 3 journal, `rewind journal verify` or `rewind report schema` | Opens (these adopt the journal and raise the epoch, as always) and reports that migration is required |
| Declared version newer than this build | Exit 2, unsupported schema version, journal not modified, no backup |
| Operational failure during backup or migration (disk full, I/O, permission) | Exit 2, migration error with the category `operational`; journal unchanged. A real full disk is tested on Linux for version 1, 2 and 3 sources (P2-66, P2-74, P3-12, P5-15) |
| Target exists, backup mismatch, any other failure | Exit 2, migration error with the category `migration`; journal unchanged |

## No downgrade

Migration is forward-only. There is no downgrade command. A Phase 4 build (0.4.0) opening a version 4 journal refuses it as an unsupported version without modifying it (P5-07). A Phase 2 build opening a version 3 journal refuses it, and a Phase 1 build reports it as damaged (a DDL fingerprint mismatch). To go back to an older build, restore the backup of that version. Anything the journal recorded after the migration, including operator resolutions and compensations, is not in the backup.

## Other files

`<db>`, `<db>-wal`, `<db>-shm` and `<db>.lock` form the journal. Read [durability.md](durability.md) before copying or moving them.
