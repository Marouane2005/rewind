# Operations

## Files

| Path | Purpose |
| --- | --- |
| `<db>` | SQLite database, created mode `0600` |
| `<db>.lock` | Single-writer lock file, created mode `0600` |
| `<db>-wal`, `<db>-shm` | SQLite WAL files. `<db>-wal` can hold committed records that are not yet in `<db>` |
| `<db>.v1-backup-<UTC>-e<epoch>` | Backup written by `rewind journal migrate`. Never read or deleted by REWIND |

`<db>`, `<db>-wal`, `<db>-shm` and `<db>.lock` together form the journal. **Never copy `<db>` without `<db>-wal`** while a process has it open or after a crash: committed transactions can exist only in the WAL, and a copy without it silently loses them. See [durability.md](durability.md).

The parent directory must already exist. REWIND does not create it. The filesystem of the deepest existing ancestor must be on the allowlist in [platform-support.md](platform-support.md).

## Startup

`rewind proxy` validates the filesystem, takes the lock, creates or verifies the schema, and only then starts the upstream process. A failure before the pumps leaves stdout without a JSON-RPC frame. A protocol or upstream failure exits 1.

| Exit | Meaning |
| --- | --- |
| 0 | Clean shutdown; every forwarded client request completed |
| 1 | Protocol or upstream failure, the upstream command could not be started, or requests were still pending at shutdown |
| 2 | Usage error, bad contract, busy lock, unreadable or damaged journal, journal that needs migration or has an unsupported version, failed migration, unsupported platform, or unsupported filesystem |

Every exit-2 journal failure prints one `rewind:` line on stderr and no traceback, before any JSON-RPC frame. The error types behind it:

| Error | Exit | When |
| --- | --- | --- |
| `LeaseBusyError` | 2 | Another process holds `<db>.lock` |
| `MigrationRequiredError` | 2 | `rewind proxy` or `rewind journal init` on a version 1 journal. The message names `rewind journal migrate` |
| `UnsupportedSchemaVersionError` | 2 | The journal declares a version newer than this build supports. Nothing is modified |
| `MigrationError` | 2 | Backup or migration failed. Category `operational` for disk, I/O or permission failures, `migration` for everything else. The journal is unchanged |
| `JournalOperationalError` | 2 | Busy, full, I/O, permission, read-only or similar SQLite failure outside migration |
| `JournalCorruptionError` | 2 | Damaged pages, a file that is not a database, a schema mismatch, a failed `quick_check`, an orphan WAL, or a version 1 journal that fails verification before migration |
| `JournalError` | 2 | Any other SQLite error (`unclassified SQLite error`) |

Stdin and stdout may be pipes, sockets, terminals, or regular files (`rewind proxy ... > replies.jsonl`). The proxy forwards frames as they arrive and does not wait for the initialize reply before reading the next line, so a client must wait for that reply before it sends `notifications/initialized`, as the MCP lifecycle requires. A pre-recorded request file is therefore only suitable for requests that do not need the handshake, such as `ping`.

## Restart classification

When the proxy starts on an existing journal it takes the lock, adopts the journal (new epoch, new fencing token) and then, in a separate fenced write, classifies every tool call a previous lease holder left unfinished. Rows in `INTENT_RECORDED`, `FORWARDED` or `CANCEL_REQUESTED` become `IN_DOUBT`, and each gets exactly one appended `RESTART_IN_DOUBT` event with no evidence kind and no payload hash. Rows in `RESPONSE_OBSERVED` or `IN_DOUBT` are not touched. This runs before the upstream is started and before the new session records its own transaction, so no live writer can own an older unfinished row.

The proxy prints one line, for example `rewind: restart classification: 2 row(s) set to IN_DOUBT`, with no payloads or arguments. A second start prints `0`. A crash or error inside the classification transaction rolls it back, so the next start classifies the same rows and no row gets more than one `RESTART_IN_DOUBT` event. If the classification write fails (a fencing error, a full disk, corruption), the proxy exits 2 and does not start the upstream.

Classification only relabels. It sends nothing to any upstream, never re-sends a stored request, never retries, and never writes a resolution. REWIND makes no exactly-once claim: a row that was `INTENT_RECORDED` may never have reached the upstream, but the journal cannot tell, so it is `IN_DOUBT` like the rest. Deciding what happened is reconciliation, which is Phase 3. `rewind journal verify`, `rewind report schema` and `rewind journal init` never classify.

A killed proxy does not stop its upstream (UD-19, documented, not changed): the upstream process may still be running after the proxy dies, and a new proxy can take the lease immediately. That is one more reason a restarted row stays `IN_DOUBT` rather than being resolved. Stop an orphaned upstream yourself.

`rewind journal verify` also reads the data invariants that one journal can show on its own and prints `invariants: ok` or `invariants: N violation(s)` followed by one `invariant_violation: I3 call_id=... tx_id=...` line per finding. They are I1 (events numbered 1..n), I2 (first event is `INTENT_RECORDED`), I3 (state matches the last event), I4 (events form a valid path), I5 (evidence fields) and I8 (at most one `RESTART_IN_DOUBT`). The check is report-only (UD-12): it never changes an exit code or a row. Unfinished rows left by a crash are valid input and are not reported.

## Epoch

The first successful creation stores lease epoch 1. Every later open increments the epoch and installs a new token while holding the lock. `journal verify` and `report schema` are opens, so they increment the epoch. Do not treat them as read-only.

If a process still holds the lock, the next open fails immediately. It does not wait.

## Reports

`rewind report schema --format text|json|markdown` prints schema version, epoch, object counts, filesystem type, the guarantee flags, and a `durability` section. It does not print the fence token.

The `durability` section lists the effective `journal_mode`, `synchronous`, `foreign_keys`, `busy_timeout` and `fullfsync` values read from the open connection, the SQLite library version, whether `--allow-tmpfs` is in effect, and whether the database is on tmpfs. `power_loss_durable` is `false` on tmpfs. Anywhere else it is `null` (shown as `unknown` in text and markdown): REWIND cannot see whether the storage stack honors flushes, so it never reports `true`.

## Damaged journals

Any SQLite error while opening, verifying or adopting a journal is classified and printed as one `rewind:` line with exit 2 and no traceback:

| Line starts with | Cause |
| --- | --- |
| `rewind: journal corruption (SQLITE_CORRUPT)` or `(SQLITE_NOTADB)` | A damaged page, or a file that is not a database |
| `rewind: journal corruption: PRAGMA quick_check reported` | `quick_check` found damage in pages that schema verification does not read |
| `rewind: journal corruption: orphan write-ahead log` | `<db>-wal` has content but the database file is missing or empty |
| `rewind: journal operational failure (SQLITE_BUSY)` and other busy, full, I/O or permission codes | Not corruption. Retry after fixing the cause |
| `rewind: unclassified SQLite error` | Any other SQLite error |

REWIND does not repair, delete, truncate or recreate a database, WAL or lock file. A refused journal is not modified. Restore the database file next to its `-wal`, or restore a backup, then start again.

`rewind proxy` and `rewind journal verify` run `PRAGMA quick_check` inside the adoption transaction, before the epoch changes. It reads the whole database, so the cost grows with its size. `init`, `migrate` and `report schema` do not run it.

Copy `<db>` and `<db>-wal` together. A `-wal` file with content and no database is never bootstrapped over, because it can hold the only copy of committed records.

## Durability

`synchronous=FULL` is mandatory, not a tuning choice. With `NORMAL` in WAL mode a committed transaction can be lost in a power failure after REWIND has already forwarded the request. A read-back that differs from the requested value refuses the connection. On macOS REWIND also sets `PRAGMA fullfsync=ON` and refuses the connection if it does not read back as 1. The cost on macOS is measured by a test and reported, not claimed.

## Shutdown

Closing the client stdin asks the proxy to close the upstream stdin and wait up to `--shutdown-grace-ms` (default 2000) for outstanding replies. The upstream is then terminated if it is still running: `SIGTERM`, then `SIGKILL` after one second, then the process is reaped.

A pending call that never receives a durable `RESPONSE_OBSERVED` is not completed by shutdown. The proxy tries to move it to `IN_DOUBT`. If that write fails, the client still receives `-32014` and the row is left as it was.

## Upgrades and migration

A new journal is created at schema version 2. Version 1 (Phase 1) is the only older version. `rewind proxy` and `rewind journal init` refuse it with `MigrationRequiredError`. A newer version fails closed with `UnsupportedSchemaVersionError` and is never modified. Migration is the explicit, forward-only command `rewind journal migrate --db PATH`.

Procedure (details and failure table in [migration.md](migration.md)):

1. Stop every process that uses the journal. A held lock makes `migrate` fail at once with exit 2.
2. Leave room next to the database for a full copy.
3. Run `rewind journal migrate --db PATH`. It takes the lock, writes and verifies the mandatory backup `<db>.v1-backup-<UTC>-e<epoch>` (mode `0600`, refused if the name exists, never replaced), migrates in one transaction, verifies the result as version 2, and prints the new version, the epoch and the backup path.
4. Keep the backup until the new journal has been checked. REWIND never reads or deletes it.

Any failure rolls back and leaves a verified version 1 journal with its old epoch. A journal that already is version 2 is only adopted (epoch + 1): no DDL, no backup. There is no downgrade: a Phase 1 build reports a version 2 journal as damaged. Restore the backup to go back; later records are not in it.

## State transitions

A tool-call row changes state only inside `BEGIN IMMEDIATE`, after the fencing epoch and token have been checked in that same transaction. The update is conditional (`WHERE state` is the expected state). The journal event is inserted in that transaction only when the update changes exactly one row. A mismatched state raises `StateTransitionError`, rolls back, and appends nothing.

The proxy records `FORWARDED` before it will record `RESPONSE_OBSERVED` for that call. An upstream response that arrives while the dispatch write is still in progress waits for that write. If the dispatch write does not commit, the response is not stored as `RESPONSE_OBSERVED` and is not forwarded as a successful result.

## Cancellation

`notifications/cancelled` is always forwarded upstream. When it names a pending `tools/call`, the row moves to `CANCEL_REQUESTED`. If the upstream replies anyway, that reply is not recorded as `RESPONSE_OBSERVED`: the client receives `-32603` / `EVIDENCE_NOT_RECORDED` and the row moves to `IN_DOUBT`, because a cancelled call is not treated as a confirmed completion.

## Evidence write failures

Seeing an upstream response and durably recording it are different. If the write that would store `RESPONSE_OBSERVED` with `RESPONSE_CONFIRMED` fails — disk full, `SQLITE_BUSY`, a constraint error, or any other `sqlite3.Error` — that transaction rolls back. The row is not left marked completed. The proxy then tries one conditional transition to `IN_DOUBT` with `TRANSPORT_LOST`. The client receives JSON-RPC `-32603` with `rewind_code` `EVIDENCE_NOT_RECORDED` and does not receive the upstream result. If the `IN_DOUBT` write also fails, the process still does not forward the result; it logs the second failure and stops the session. The same error is used when the post-dispatch `FORWARDED` write fails after the bytes were handed to the operating system: the call may have left the process, and it is not reported as completed.

## Diagnostics

Proxy messages are prefixed `rewind:` on stderr. Upstream stderr lines are prefixed `rewind: upstream stderr:`. Do not put secrets in contract files or in upstream arguments that would be copied into a process listing.
