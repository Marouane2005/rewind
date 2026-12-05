# Migrating a journal from version 1 to version 2

Phase 1 journals are schema version 1. This build creates version 2 and refuses to run `rewind proxy` on a version 1 journal until you migrate it. Migration is an explicit command. It never happens as a side effect of opening a journal.

## What changes

Version 2 adds one event type, `RESTART_IN_DOUBT`, and moves the `schema_meta` version check to 2. The object inventory is the same (9 tables, 8 triggers, 4 indexes, 21 objects). No tool-call row, event, compensation row or operator resolution is changed. Only the lease row (new epoch, new token, lock identity, holder, time) and `schema_meta` (`schema_version`, `applied_at`) change. There is no migration history table: `applied_at` is overwritten and the step is reported on stderr.

## Procedure

1. Stop every process that uses the journal. A running proxy holds the lock, and `migrate` fails at once with a busy-lock error (exit 2) instead of waiting.
2. Make sure the directory of the database has room for a second copy of the database. The backup is mandatory and is written next to the journal.
3. Run:

   ```bash
   rewind journal migrate --db ./rewind.sqlite
   ```

4. On success the command prints the old and new version, `schema_version: 2`, `lease_epoch: <E + 1>` and `backup: <path>`, and exits 0. Keep the backup file until you are satisfied with the new journal. REWIND never reads or deletes it again.
5. Start the proxy as usual. The first start also classifies calls that a crash left unfinished (see [operations.md](operations.md#restart-classification)).

Running `migrate` on a journal that is already at version 2 changes nothing except the epoch (every open adopts the journal). It prints that the journal is already at version 2, creates no backup and exits 0.

## The backup

The backup is named `<db>.v1-backup-<UTC timestamp>-e<epoch before the command>` in the same directory, mode `0600`. It is written with SQLite's online backup API to a temporary file created exclusively and without following links, flushed to stable storage, opened again read-only and compared with the journal (it must verify as version 1 and contain the same preserved rows), and only then published with a hard link and a directory flush. It is a single self-contained file, so unlike the live journal it does not need a `-wal` file beside it.

- If anything already exists at the target name (file, directory or symbolic link, even a dangling one), `migrate` exits 2 with a migration error before writing anything. It never replaces or follows it.
- If the backup cannot be written or does not match, `migrate` exits 2 and the journal is untouched. Files that run created are removed.
- If a run is killed while writing, a `*.v1-backup-*.tmp` file can remain. The next run names it on stderr. REWIND does not delete it.

## If migration fails

The whole migration is one transaction. Any failure (SQL error, verification failure, full disk, I/O error, a crash) rolls back, and the journal is a verified version 1 journal with its old epoch. Fix the cause and run the command again. A journal that fails version 1 verification before migration is reported as corruption and is not migrated: REWIND never repairs a journal.

| Situation | Result |
| --- | --- |
| Version 1 journal, `rewind proxy` or `rewind journal init` | Exit 2, `MigrationRequiredError`, the message names the migrate command, nothing is written |
| Version 1 journal, `rewind journal verify` or `rewind report schema` | Opens (these adopt the journal and raise the epoch, as always) and reports that migration is required |
| Declared version newer than this build | Exit 2, unsupported schema version, journal not modified, no backup |
| Operational failure during backup or migration (disk full, I/O, permission) | Exit 2, migration error with the category `operational`; journal unchanged |
| Target exists, backup mismatch, any other failure | Exit 2, migration error with the category `migration`; journal unchanged |

## No downgrade

Migration is forward-only. There is no downgrade command. A Phase 1 build opening a version 2 journal reports it as damaged (a DDL fingerprint mismatch) and does not modify it. To go back to a Phase 1 build, restore the backup. Anything the journal recorded after the migration is not in the backup.

## Other files

`<db>`, `<db>-wal`, `<db>-shm` and `<db>.lock` form the journal. Read [durability.md](durability.md) before copying or moving them.
