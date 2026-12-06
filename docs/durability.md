# Durability

This page says what the journal protects and what it does not. It is the user-facing form of section 6 of the Phase 2 specification.

## What REWIND guarantees about execution

REWIND makes no exactly-once claim. A proxy cannot give one when the upstream has no idempotency, lookup or reconciliation support, and this build implements none of them. What it does state is narrower:

1. **At most one forward per accepted request.** The proxy writes each accepted `tools/call` to the upstream at most once. It never retries and never re-sends a stored request, including after a restart. That says nothing about how often the upstream executes the operation, and a client that sends the same intent again under a new id has sent a new request.
2. **Zero or one delivery, never more.** A request lost before it was written (for example a crash right after the intent was recorded) is never sent. After a restart its row is `IN_DOUBT`.
3. **Forwarded implies recorded.** The intent is committed and flushed before the request is written upstream. This holds across a process crash on every platform. Across power loss it holds only where the storage stack honors flushes (see below).
4. **A delivered result implies recorded evidence.** The proxy writes a result to the client only after `RESPONSE_OBSERVED` has committed. The converse is false: `RESPONSE_OBSERVED` does not mean the client received the result.
5. **Restart produces no false certainty.** After a restart every row is `RESPONSE_OBSERVED` or `IN_DOUBT`. `IN_DOUBT` can include a call that never reached the upstream, because the journal cannot tell. Deciding what happened is Phase 3. This build resolves nothing.

A killed proxy does not stop its upstream. The upstream may finish the side effect after the restart, so an `IN_DOUBT` row does not mean the call stopped.

## Settings

Every connection uses `journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON` and `busy_timeout=5000`, each read back after it is set. A value that does not read back refuses the connection. `synchronous=FULL` is a correctness requirement. With `NORMAL` in WAL mode a committed transaction can be lost in a power failure after the request was already forwarded, which would leave a side effect with no record. A tool call makes three commits (intent, forwarded, response), each with a WAL flush.

`rewind report schema` has a `durability` section with the values read from the open connection, the SQLite version, whether `--allow-tmpfs` was given and whether the database is on tmpfs. `power_loss_durable` is `false` on tmpfs and `null` (unknown) everywhere else. REWIND cannot see whether the device honors flushes, so it never reports `true`.

## Platforms

- **Linux.** SQLite flushes the WAL with `fsync` or `fdatasync` after each commit. Whether the data is on stable storage depends on the filesystem and device. Mount options that disable barriers or flushes, and virtual disks with unsafe cache modes, void the guarantee. REWIND does not detect them. The tests show the order in which the proxy issues its calls (WAL flush before the request is written upstream, WAL flush before the result is written to the client). They cannot show what the device did.
- **macOS.** `fsync` does not guarantee stable storage there; `F_FULLFSYNC` does. On Darwin the connection sets `PRAGMA fullfsync=ON` and refuses to open if it does not read back as 1. The cost per commit is measured by a macOS-only test and reported, not asserted or claimed. The macOS CI jobs (arm64 and x86_64, Python 3.12) passed in run 47568194616 on `main` at 540d05b, and the Darwin-only tests were not skipped there. That shows the setting reads back as 1 on those runners. It does not show what the device did, and the measured cost is not recorded in the CI evidence.
- **tmpfs.** Allowed only with `--allow-tmpfs`. Never durable across a reboot.
- **Network and overlay filesystems.** Rejected by the filesystem allowlist.

## Files that form the journal

| File | Role |
| --- | --- |
| `<db>` | The main database |
| `<db>-wal` | Committed transactions that are not yet checkpointed into `<db>` |
| `<db>-shm` | Shared-memory index of the WAL |
| `<db>.lock` | Single-writer lock |

**Do not copy `<db>` alone** while a process has the journal open or after a crash. Committed transactions can exist only in `<db>-wal`, and a copy without it silently loses them. Copy `<db>` and `<db>-wal` together from a quiet journal (no process holds the lock), and keep them together when you restore. REWIND refuses to create a new journal beside a non-empty `<db>-wal` with a missing or empty database, because that WAL can hold the only copy of committed records. It never deletes, truncates or repairs any of these files.

## What the tests cannot prove

- **Power loss.** A process kill leaves every completed write in the kernel's page cache, so the crash tests show atomicity and consistency across process death, not durability across power loss. The optional manual power-loss harness (P2-54) has not been run.
- **Hardware honesty.** Nothing here can show that a device persisted data it reported as flushed.
- **Real upstreams.** The upstream in the tests is a local cooperative fake.
