# REWIND Phase 2 — Acceptance and Test Plan (Approved)

Status: APPROVED. Test implementation is staged across five phases and nothing here is a claim that a test passed.
Revision: 2026-12-05, reconciled with `docs/PHASE_2_SPEC.md`. All decisions UD-1 through UD-22 are approved (see the lists below and spec section 12).
Specification: `docs/PHASE_2_SPEC.md` (requirements `P2-R<n>`, invariants `I<n>`, constraints `C<n>`, decisions `UD-<n>`).
Baseline: `main` at `8a803843663e7c8c24c60e6bc6298df504710789`.

Owner-approved decisions (2026-11-26 and 2026-12-05), treated here as unconditional requirements:

- **Second review (2026-11-26):**
  - UD-5: `CANCEL_REQUESTED` rows are classified at restart.
  - UD-7: a pre-migration backup is mandatory (spec P2-R14).
  - UD-9: on Darwin, `PRAGMA fullfsync=ON` is set and read back.
  - UD-17: the frozen Phase 1 refusal test is required on Linux.
- **Third review (owner instruction 2026-11-26; recommended option assumed because the approval named each decision without specifying an option, plus UD-7 and UD-9 reaffirmed):**
  - UD-1: Phase 2 scope is section 3 of `docs/PHASE_2_SPEC.md`.
  - UD-2: Phase 2 performs restart classification only; recovery actions belong to Phase 3 or later.
  - UD-3: option `(a)` — classification runs at `rewind proxy` start only as a separate fenced write.
  - UD-4: option `(a)` — classification appends `RESTART_IN_DOUBT` and requires schema version 2.
  - UD-6: option `(a)` — explicit `rewind journal migrate` (lifecycle in spec P2-R6); `rewind proxy` refuses version 1.
  - UD-8: overwrite `schema_meta.applied_at` only; no migration history table is added; the 21-object inventory is kept.

- **Fourth review (owner instruction 2026-12-05):** `UD-10` through `UD-16` and `UD-18` through `UD-22` are approved under the Recommendation column of spec section 12:
  - UD-10: `quick_check` at `verify` and `proxy` open. UD-11: refuse bootstrap next to an orphan WAL. UD-12: invariants are checked by tests and reported (not enforced) by `verify`.
  - UD-13: Defer (no read-only open; every open increments the epoch). UD-14: `transactions.state = 'CLOSED'` stays unwritten. UD-15: keep the post-`CANCEL_REQUESTED` response handling.
  - UD-16: power-loss harness optional, not a gate. UD-18: undefined P/D items stay unresolved. UD-19: document upstream survival only. UD-20: keep Phase 1 WAL switching. UD-21: duplicate suppression not in Phase 2. UD-22: report `durability` section is added.

No decision is pending.

## 1. Principles

1. **Observable guarantees.** Each pass condition is stated in terms of what an operator, a client, or an upstream server can observe: database contents read through a separate connection, exit status, stderr, the client's JSON-RPC transcript, the fake upstream's receipt log, file bytes, and system calls. Where a test must reach inside the process (fault injection), the injection point is named, and the assertion is still made on observable state.
2. **Real processes for crash tests.** Crash tests run `python -m rewind` (through the launcher H1) as a real subprocess and end it with a real `SIGKILL`. No cleanup handler, `finally` block, or `atexit` hook runs. In-memory simulations are not accepted as crash evidence.
3. **Deterministic.** No sleeps to "wait for" a state. Synchronization uses the receipt log and bounded polling with a timeout that fails the test. Kill and fault points are chosen by name, not by timing. Every randomized input uses a fixed, recorded seed. Where a test depends on wall-clock time (backup names), H1 fixes the clock.
4. **No weakening.** The Phase 1 suite runs unchanged and must keep passing. No Phase 1 test is skipped, removed, or loosened to make Phase 2 pass. Skips are allowed only for platform reasons and are printed with `-rs`. A test that is required on a platform fails, not skips, there if its precondition is missing (as `REWIND_REQUIRE_LIVE_OVERMOUNT` does in Phase 1, `.github/workflows/ci.yml:19`, `:51`).
5. **Strict by default, explicit when negative.** Every test that leaves a journal in a state the specification calls valid runs the invariant checker in strict mode. Tests that create invalid state on purpose declare how they use the checker (section 3.2).
6. **Honest limits.** Section 7 lists what these tests cannot prove. In particular, `SIGKILL` is not power loss.

## 2. Platforms

| Code | Runner | Architecture |
| --- | --- | --- |
| L | `ubuntu-latest` | x86_64 |
| MA | `macos-15` | arm64 |
| MI | `macos-15-intel` | x86_64 |
| All | L, MA, MI | |
| Manual | Outside CI | |

These are the three Phase 1 CI jobs (`.github/workflows/ci.yml:15-27`). Every CI job prints `sqlite3.sqlite_version` and the Python version so that results can be tied to the SQLite library actually used.

## 3. Test harness (test code only)

### 3.1 Components

No production test hook is added unless the owner approves it. Phase 1 already exposes `Journal.after_fence`, `Journal.fail_next_mutation`, and `ddl_failure_at` (`src/rewind/journal/store.py:91`, `:179-190`, `:100`); the harness may use them.

| ID | Component | Purpose |
| --- | --- | --- |
| H1 | Launcher (`tests/support/`) | Starts `rewind.cli.main()` in a fresh interpreter after wrapping named functions in test code. At a named point it performs one configured action: **kill** (send itself `SIGKILL`), **raise** (raise a configured exception instance; SQLite exceptions are given explicit `sqlite_errorcode` and `sqlite_errorname` attributes, non-integer/invalid values, or deliberately none, see section 5.7), or **tamper** (run one configured SQL statement through a separate raw `sqlite3` connection, then continue). It also writes a **spawn log**: every call to `asyncio.create_subprocess_exec` is appended to a file, with the command, before the call is delegated. It can fix the clock used for backup names. Production code is unchanged. |
| H2 | Receipt-logging fake upstream | Extends `tests/support/fake_upstream.py`. As its first action at start it appends a `started` line with its PID. Then, for **every** JSON-RPC message it reads from stdin, before acting on it, it appends one line and calls `fsync`: `kind` (`request`, `notification`, or `response`), `method` (for requests and notifications), `id` (canonical JSON, for requests and responses), and for `tools/call` also `tool` and `args_sha256` (SHA-256 of the canonical JSON of `params.arguments` as received). A frame it cannot parse is logged as `kind = invalid` with its byte length. The log is therefore an exact, ordered record of every message that reached the upstream. Modes: reply immediately; never reply; reply after a release file appears; ignore stdin EOF and keep running. |
| H3 | Invariant checker | Reads a journal through a separate read-only connection (`mode=ro` URI), never through `Journal`, so it takes no lease and does not change the epoch. Checks invariants I1–I10 (spec section 6.1). For I9 it compares with a previously recorded epoch when the test supplies one. Modes in section 3.2. |
| H4 | Snapshot utilities | (a) SHA-256 of the main database file. (b) Per-table content digests, rows ordered by primary key, for the seven unchanged tables of spec P2-R11. (c) The full `proxy_leases` and `schema_meta` rows. (d) **Read-only version verification**: verify a journal against the reference DDL of a given version (spec P2-R2) through a `mode=ro` connection, without adoption. |
| H5 | Version 1 fixture builder | Builds version 1 journals with the frozen Phase 1 build installed from `8a80384` in a separate virtual environment, driving real proxy sessions so that every Phase 1 state and event type appears, plus compensation and adjustment rows inserted through fenced writes. The fixture contains at least one row in each of `INTENT_RECORDED`, `FORWARDED`, `RESPONSE_OBSERVED`, `IN_DOUBT`, `CANCEL_REQUESTED`. Fixtures are closed cleanly (no `<db>-wal` remains). Its epoch is recorded as E. |
| H6 | Syscall tracer (Linux) | Runs the proxy under `strace -f -tt -e trace=openat,write,pwrite64,fsync,fdatasync` and parses the descriptor-to-path mapping. |
| H7 | Client transcript | Records every JSON-RPC frame the proxy writes to its stdout, flushed per line, so that results delivered before a kill are known. |

### 3.2 How tests use H3

| Mode | Used by | Behavior |
| --- | --- | --- |
| **Strict** (`assert_valid`) | Every test that ends with a journal the specification calls valid: normal operation, crash recovery after restart, WAL recovery after REWIND reopens, migration success, migration rollback, lease tests. | Fails the test on any violation. Also fails the test if H3 itself gets any `sqlite3.Error` while reading: strict mode never treats an unreadable journal as passing. |
| **Expected violation** (`violations()`) | Tests that create invalid data on purpose (P2-37) or tampered schemas (P2-36, P2-67). | Returns the set of violated invariants with row keys. The test asserts that the set **equals** the expected set exactly (for example `{I3 on (c1, t1)}` or `{I10}`). Any additional violation, or a missing one, fails the test. H3 is never run in strict mode on these journals. |
| **Excluded, with a separate negative assertion** | Tests on corrupted pages or non-database files (P2-30, P2-31, P2-32, P2-35, P2-62, P2-80 to P2-84). | H3 is not run on the damaged journal, because reading damaged pages has no defined result. The exclusion is recorded in the test's metadata with its reason. Instead the test asserts REWIND's expected refusal (exception type or exit status and stderr category) and runs H3 in strict mode on the pristine copy taken before the damage, proving that the damage came only from the test. |

H3 self-test: P2-08.

### 3.3 "Unchanged", defined

| Term | Meaning | When it can be asserted |
| --- | --- | --- |
| **Byte-unchanged** | Main database file SHA-256 equal before and after; no `<db>-wal` with content remains. | Only when the test starts from a cleanly closed journal (no `<db>-wal`) and the operation is a refusal or rollback with no committed write. |
| **Logically unchanged** | Seven unchanged-table digests equal; `proxy_leases` and `schema_meta` rows equal in every column; H4(d) verification passes for the same version. | Always, including after a crash, where SQLite's own WAL recovery may rewrite file bytes without changing content. |

## 4. Crash points on the tool-call path

Used by section 5.2 (and P2-42). T-steps and commits C1–C3 are defined in spec section 2.5. Event histories reflect **UD-3** (option (a): classification at `rewind proxy` start), **UD-4** (option (a): `RESTART_IN_DOUBT` event), and **UD-5** (CP8: `CANCEL_REQUESTED` classified). Event histories list `event_type` in `seq` order; every listed history is exact (no other events). Every `RESTART_IN_DOUBT` event has `evidence_kind` NULL and `payload_sha256` NULL.

| Point | Location | Required state after restart | Exact event history after restart | Upstream `tools/call` receipts for the call | Covered by |
| --- | --- | --- | --- | --- | --- |
| CP1 | Inside the T1 transaction, after the INSERTs, before `COMMIT` | No row | None | 0 | P2-10 |
| CP2 | After C1, before the upstream write | `IN_DOUBT` | `INTENT_RECORDED, RESTART_IN_DOUBT` | 0 | P2-11, P2-17 |
| CP3 | After the upstream write, before C2 | `IN_DOUBT` | `INTENT_RECORDED, RESTART_IN_DOUBT` | 1 | P2-12 |
| CP4 | After C2, upstream not replying | `IN_DOUBT` | `INTENT_RECORDED, FORWARDED, RESTART_IN_DOUBT` | 1 | P2-13, P2-17, P2-18, P2-42 |
| CP5 | Inside the C3 transaction, before `COMMIT` | `IN_DOUBT` | `INTENT_RECORDED, FORWARDED, RESTART_IN_DOUBT` (seq 1, 2, 3; no `RESPONSE_OBSERVED`, no `TRANSPORT_LOST`) | 1 | P2-14 |
| CP6 | After C3, before the client write | `RESPONSE_OBSERVED` | `INTENT_RECORDED, FORWARDED, RESPONSE_OBSERVED` | 1 | P2-15 |
| CP7 | After the client write | `RESPONSE_OBSERVED` | `INTENT_RECORDED, FORWARDED, RESPONSE_OBSERVED` | 1 | P2-03, P2-22 (clean completion after T6) |
| CP8 | After `CANCEL_REQUESTED` commits (call already forwarded) | `IN_DOUBT` | `INTENT_RECORDED, FORWARDED, CANCEL_REQUESTED, RESTART_IN_DOUBT` | 1 | P2-16, P2-17, P2-18 |

## 5. Tests

Each test lists the requirement(s) it supports, the decision(s) it depends on (marking the approved branch where a decision selects between behaviours), the procedure, the exact pass condition, and platforms. "H3 strict" at the end of a pass condition means section 3.2 strict mode.

### 5.1 Normal operation

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-01 | P2-R5 | UD-1, UD-4 (a), UD-8 | `rewind journal init` on a new path. | Exit 0; `schema_meta.schema_version = 2`; 9 tables, 8 triggers, 4 indexes, 21 objects (UD-8 overwrite-only); H4(d) version 2 verification passes; epoch 1; H3 strict. | All |
| P2-02 | P2-R2, I9 | UD-1, UD-4 (a), UD-13 (approved: Defer) | Reopen a v2 journal three times with `rewind journal verify`. | Each exits 0; preserved tables logically unchanged; H3 strict. Under UD-13 `Defer` (Phase 1 behavior), epoch increases by exactly 1 per open and H3 strict checks against the previous epoch. | All |
| P2-03 | I1–I5, I11, I12 | UD-1, UD-4 (a) | One proxy session, H2 reply-immediately, three `tools/call`, clean EOF. | Each call has the exact history `INTENT_RECORDED, FORWARDED, RESPONSE_OBSERVED`; `RESPONSE_OBSERVED` has `RESPONSE_CONFIRMED` and the SHA-256 of the result; every `tools/call` receipt has a row with the same `args_sha256`; every result in the transcript has a `RESPONSE_OBSERVED` row; H3 strict. | All |
| P2-04 | P2-R17, P2-R21 | UD-1, UD-2, UD-3 (a) | Clean session with no pending calls; start a second session. | Second start logs a classification count of 0; no event is appended to any earlier row; H3 strict. | All |
| P2-05 | P2-R22, P2-R23 | UD-1, UD-9 | Open a journal and read effective PRAGMAs through the journal connection. | `journal_mode = wal`, `synchronous = 2`, `foreign_keys = 1`, `busy_timeout = 5000` on all platforms; on MA and MI additionally `fullfsync = 1` (UD-9). A Darwin value of 0 fails the test. | All (fullfsync case MA, MI) |
| P2-06 | P2-R24 | UD-1, UD-9 (Darwin `fullfsync` field), UD-22 (approved: Add) | `rewind report schema --format json` on the runner's default filesystem, and on tmpfs with `--allow-tmpfs` (Linux). | Under UD-22 `Add`, JSON has a `durability` section with the effective PRAGMA values (including `fullfsync` on MA and MI under UD-9), the SQLite version, and `--allow-tmpfs` status (`power_loss_durable` is `false` on tmpfs); no fence token printed. | All (tmpfs case L) |
| P2-07 | Regression | UD-1, UD-4 (a), UD-8 | Run the complete Phase 1 suite unmodified against the Phase 2 code. | Same tests pass as on `8a80384` for that platform; any Phase 1 test that needs a version 1 expectation runs against the version 1 reference and is not rewritten. Counts are recorded in the acceptance document. | All |
| P2-08 | H3 self-test | UD-1, UD-4 (a) | For each invariant I1–I10, build a journal with exactly one violation of it (raw SQL with the lock held by the test), plus one fully valid journal. | Strict mode passes on the valid journal and fails on each invalid one; `violations()` returns exactly the one planted violation for each. | All |

### 5.2 Crash recovery (real subprocess, `SIGKILL`)

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-10 | P2-R16, I1–I10 | UD-1, UD-2, UD-3 (a) | H1 kills at CP1. Restart the proxy. | Killed process exit status is -9; CP1 row of section 4; classification count 0; H3 strict. | All |
| P2-11 | P2-R16 | UD-1, UD-2, UD-3 (a), UD-4 (a) | H1 kills at CP2. Restart. | CP2 row of section 4; H3 strict. | All |
| P2-12 | P2-R16, I11 | UD-1, UD-2, UD-3 (a), UD-4 (a) | H1 kills at CP3. Restart. | CP3 row of section 4; H3 strict. | All |
| P2-13 | P2-R16 | UD-1, UD-2, UD-3 (a), UD-4 (a) | H2 never replies; H1 kills at CP4. Restart. | CP4 row of section 4; H3 strict. | All |
| P2-14 | P2-R16, I12 | UD-1, UD-2, UD-3 (a), UD-4 (a) | H1 kills at CP5. Restart. | CP5 row of section 4: exactly three events, seq 1 `INTENT_RECORDED`, seq 2 `FORWARDED`, seq 3 `RESTART_IN_DOUBT` with NULL evidence and payload; no `RESPONSE_OBSERVED` or `TRANSPORT_LOST` event exists for the call; the transcript contains no result frame for the call's id; H3 strict. | All |
| P2-15 | P2-R17, I12 | UD-1, UD-2, UD-3 (a), UD-4 (a) | H1 kills at CP6. Restart. | CP6 row of section 4; no `RESTART_IN_DOUBT` event; transcript contains no result for the id (a recorded response does not imply delivery); H3 strict. | All |
| P2-16 | P2-R16 | UD-1, UD-2, UD-3 (a), UD-4 (a), UD-5 | Client sends `notifications/cancelled` for a forwarded call; H1 kills after `CANCEL_REQUESTED` commits (CP8). Restart. | CP8 row of section 4; H3 strict. | All |
| P2-17 | P2-R19, I8 | UD-1, UD-2, UD-3 (a), UD-4 (a), UD-5 | Prepare rows left by CP2, CP4, and CP8 (unrestarted). H1 kills inside the classification transaction before `COMMIT`. Restart again with no kill. | After the killed start: those rows and their events are logically unchanged. After the next start: each row has exactly one `RESTART_IN_DOUBT`; H3 strict. | All |
| P2-18 | P2-R19, I8 | UD-1, UD-2, UD-3 (a), UD-4 (a), UD-5 | Start from a fixture holding the killed (unrestarted) CP4 and CP8 rows from P2-13 and P2-16; start and cleanly stop the proxy five times. | Start 1 classifies the two rows (classification count 2); starts 2–5 log a classification count of 0; exactly one `RESTART_IN_DOUBT` per row in total; epoch increased by exactly 5 across the five opens; H3 strict. | All |
| P2-19 | I9 | UD-1, UD-13 (approved: Defer) | H1 kills inside the adoption transaction (after the epoch `UPDATE`, before `COMMIT`). Read the lease with H4(c). Then reopen with `rewind journal verify`. | After the killed open: `proxy_leases` row equal in every column to its value before. After the adopting reopen (`verify` adopts under `UD-13 = Defer`): epoch is that value + 1 and `holder_pid` is the reopening process; H3 strict. | All |
| P2-20 | C8 | UD-1, UD-4 (a) | H1 kills inside the bootstrap transaction of a new journal at three statement indexes (first, middle, last). Reopen each. | After each kill: zero non-internal objects in `sqlite_master`. After reopen: complete v2 schema, epoch 1, H3 strict. Never a partial object set. | All |
| P2-21 | P2-R18 | UD-1, UD-2, UD-3 (a), UD-4 (a) | After any of P2-11 to P2-16, start a new proxy with a fresh H2 receipt log; the client sends only `initialize` (id 1) and `notifications/initialized`, then closes stdin. | The new receipt log contains exactly, in order: `started`; `request initialize id=1`; `notification notifications/initialized`; and nothing else (no `tools/call`, no `tools/list`, no request with a `__rewind_int_` id, no other method). Basis: Phase 1 starts internal discovery only from a `tools/call` (`src/rewind/proxy/session.py:472`). Classification appended only `RESTART_IN_DOUBT` events; no row reached `FORWARDED` or `RESPONSE_OBSERVED` during the new run; H3 strict. | All |
| P2-22 | I11, I12, I1–I10 | UD-1, UD-2, UD-3 (a), UD-4 (a) | Stream of 20 `tools/call` with H2 replying after a release file. For each k in {1, 5, 10, 19}: external `SIGKILL` from the test after the k-th `tools/call` receipt line appears (no self-kill). Restart. | For every `tools/call` receipt there is a row with the same `args_sha256` (I11); for every result in the transcript the row is `RESPONSE_OBSERVED` with the matching hash (I12); every other row is `IN_DOUBT` (`RESTART_IN_DOUBT`); no JSON-RPC id appears twice among `tools/call` receipts; H3 strict. | All |

### 5.3 Corruption and damaged files

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-30 | P2-R25 (corruption) | UD-1 | In a cleanly closed v2 journal, set the page-type byte of the `tool_calls` root page to an invalid value (the reproduction in spec section 2.7). Run `rewind journal verify` and `rewind proxy`. | Both exit 2; stderr is one `rewind:` line naming the corruption category and `SQLITE_CORRUPT`, with no `Traceback`; byte-unchanged; for `proxy`, the H1 spawn log is empty. H3 excluded on the damaged file; H3 strict on the pristine copy. | All |
| P2-31 | P2-R25 (corruption) | UD-1 | Replace the database with 64 KiB of fixed-seed random bytes. Run `verify`. | Exit 2; stderr names the corruption category and `SQLITE_NOTADB`; no traceback; byte-unchanged. H3 excluded. | All |
| P2-32 | P2-R26 | UD-1, UD-10 (approved: `verify` and `proxy`) | Corrupt a cell in a leaf page of `journal_events` that schema verification does not read; confirm independently that `PRAGMA quick_check` reports an error. Run `verify` and `proxy`. | Under UD-10 (`verify` and `proxy`), both exit 2 with the corruption category, byte-unchanged, and `proxy` spawn log empty / no H2 receipt log created. H3 excluded; H3 strict on the pristine copy. | All |
| P2-33 | WAL recovery, I6 | UD-1, UD-4 (a), UD-13 (approved: Defer) | Run a session with 10 completed calls; `SIGKILL` the proxy so `<db>-wal` remains. Copy the files. For each truncation of the WAL copy at: (a) the middle of the last frame, (b) the end of the WAL header, (c) one byte short of the last commit frame: open the copy with `rewind journal verify`. | Exit 0; the visible event set equals the event set of some prefix of the committed transactions (all events with `event_id` up to some N, none above); H3 strict. | All |
| P2-34 | WAL recovery | UD-1, UD-4 (a), UD-13 (approved: Defer) | As P2-33, but flip one byte in the payload of the last commit frame instead of truncating. | Same as P2-33; the last transaction is absent; H3 strict. | All |
| P2-35 | P2-R27 | UD-1, UD-11 (approved: Yes) | After P2-33's kill, delete the main database file and keep `<db>-wal`. Run `journal init` and `proxy`. | Under UD-11 `Yes`, both exit 2 with a message naming the orphan WAL, no new database file is created, `<db>-wal` bytes unchanged, spawn log empty. H3 excluded (no database). | All |
| P2-36 | I10 | UD-1, UD-4 (a), UD-8 | Run the Phase 1 D7 tamper cases (missing tables, triggers, altered CHECK/DEFAULT/UNIQUE/FK, partial-index WHERE, trigger body) against a v2 journal. | Every case raises `JournalCorruptionError` (structural finding, spec P2-R25), exit 2; logically unchanged; none is repaired. H3 expected-violation mode returns exactly `{I10}`. | All |
| P2-37 | Spec section 6.1 | UD-1, UD-4 (a), UD-12 (approved: report-only) | Journals with one data-invariant violation each (state disagrees with last event; seq gap; missing seq 1), built by raw SQL with the lock held by the test. Run `verify`. | H3 expected-violation mode returns exactly the planted violation. Under UD-12 (report-only), `verify` exits 0 and the report lists the violated invariant. | All |

### 5.4 Concurrency and lease fencing

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-40 | C9 | UD-1 | Proxy A running on the journal; start proxy B on the same journal. | B exits 2 with lease-busy text within 2 s; B's spawn log is empty; A then completes a `tools/call` normally; epoch unchanged by B; H3 strict after A exits. | All |
| P2-41 | C9 | UD-1, UD-6 (a) | While A runs: `rewind journal verify` and `rewind journal migrate`. | Both exit 2, lease busy; journal logically unchanged apart from A's own writes; no backup file created. | All |
| P2-42 | Takeover, R5 | UD-1, UD-2, UD-3 (a), UD-4 (a), UD-19 (approved: document only) | A with H2 in ignore-EOF mode and a pending call; `SIGKILL` A only (not its upstream). Immediately start B. | B acquires the lease and starts (no lease-busy error); epoch is A's + 1; A's pending row has the CP4 history of section 4; H3 strict. Under UD-19 `Document only`, A's upstream PID is still alive (`kill(pid, 0)` succeeds) on all platforms and the test then kills the orphaned upstream. | All |
| P2-43 | P2-R20 (in-process) | UD-1, UD-2, UD-3 (a) | In-process, through the `Journal` API: open a journal with orphan rows, then change `proxy_leases.fence_token` from a separate raw connection (simulated newer holder), then call the classification function. | `FencingError` is raised; orphan rows and all events logically unchanged except the tampered token. | All |
| P2-44 | P2-R20 (in-process) | UD-1, UD-2, UD-3 (a) | In-process: after adoption, unlink and recreate `<db>.lock`, then call classification. | `LeaseError`; rows logically unchanged. | All |
| P2-45 | P2-R6 | UD-1, UD-4 (a), UD-6 (a), UD-7, UD-8 | Start two `rewind journal migrate` processes on the same v1 fixture, synchronized by a barrier file. | Exactly one exits 0; the other exits 2 with lease busy and creates no backup; the result passes H4(d) version 2 verification; preserved tables equal the fixture's; epoch E + 1; exactly one backup file. | All |
| P2-46 | P2-R20 (CLI) | UD-1, UD-2, UD-3 (a) | `rewind proxy` through H1 on a journal with orphan rows, with a **tamper** action at the named point "after adoption commits, before the classification transaction begins": rewrite `proxy_leases.fence_token` through a separate raw connection. | Exit status 2; stderr names the fencing failure; H1 spawn log is empty and no H2 receipt log exists (the upstream never started); orphan rows and events logically unchanged except the tampered token. | All |

### 5.5 Durability

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-50 | I11, P2-R22 | UD-1 | Under H6, run a session with 5 `tools/call` (H2 reply-immediately). | For each call, in trace order: a `pwrite64`/`write` to `<db>-wal`, then an `fsync` or `fdatasync` on the `<db>-wal` descriptor, then the `write` of that request to the upstream stdin pipe. For each result: an `fsync`/`fdatasync` on `<db>-wal` after C3's WAL write and before the `write` of that result to stdout. | L |
| P2-51 | P2-R23 | UD-1, UD-9 | On Darwin, read back `PRAGMA fullfsync` on the journal connection; record `sqlite3.sqlite_version` and `platform.machine()`. | `fullfsync = 1` on MA and MI. Proves the setting, not the hardware flush (section 7). | MA, MI |
| P2-52 | P2-R22, P2-R23 | UD-1, UD-9 (Darwin case) | In-process: connect through a wrapper that makes the read-back of `synchronous` return 1; on Darwin, a second case where the read-back of `fullfsync` returns 0. | `Journal.open` refuses with `JournalError` in each case; lock released; no file other than the lock file modified. | All (fullfsync case MA, MI) |
| P2-53 | P2-R24 | UD-1, UD-22 (approved: Add) | Covered by P2-06 tmpfs case; listed so the requirement has its own entry. | As P2-06 (UD-22 `Add` requires `power_loss_durable: false` on tmpfs). | L |
| P2-54 | Spec section 6.2 item 3; spec section 6.5 "Power loss" row | UD-1, UD-9, UD-16 (approved: optional) | Optional manual power-loss harness: Linux VM on a block device with `dm-log-writes`, replaying the log to every flush point and checking at each; or repeated hard resets of a VM during a stream of calls with the receipt log on a separate durable host. | At every replay point: the journal opens, or fails with `JournalCorruptionError` (never silently wrong); H3 strict passes when it opens; I11 holds for every `tools/call` receipt. Not a CI gate (UD-16 chose optional); reported as run or not run. | Manual |

### 5.6 Migration

Every migration test assumes **UD-6 (a)** (explicit `rewind journal migrate`), **UD-4 (a)** (schema v2 with `RESTART_IN_DOUBT`), **UD-7** (mandatory backup), and **UD-8** (overwrite-only `schema_meta`; 21 objects), and starts from an H5 fixture with recorded epoch E and recorded H4 snapshots. The backup name is `<db>.v1-backup-<UTC YYYYMMDDTHHMMSSZ>-e<E>` (spec P2-R14); H1 fixes the clock so the name is known in advance.

**Column-level migration preservation rule (identical to spec P2-R11; `schema.sql:1-15`):**
- **Seven unchanged tables** (every row identical before and after migration, column by column, including `journal_events.event_id`, `seq`, and `created_at`): `transactions`, `proxy_sessions`, `tool_calls`, `journal_events`, `compensation_calls`, `compensation_adjustments`, `operator_resolutions`.
- **`proxy_leases`** (exactly one row; `id = 1` unchanged): only these six columns may change, in the exact way adoption changes them (`src/rewind/journal/store.py:448-460`):
  - `epoch`: becomes `E + 1` (exact integer)
  - `fence_token`: replaced by a new token (`length(fence_token) >= 32`) differing from the pre-migration token
  - `lock_dev`: lock file device (`os.fstat` device of `<db>.lock`)
  - `lock_ino`: lock file inode (`os.fstat` inode of `<db>.lock`)
  - `holder_pid`: migrating process PID (`os.getpid()`)
  - `acquired_at`: UTC timestamp written by the migrating process
- **`schema_meta`** (exactly one row; `id = 1` unchanged; UD-8 overwrite-only): only these two columns may change:
  - `schema_version`: `1` → `2`
  - `applied_at`: rewritten to the UTC migration timestamp (no migration history table is added; the 21-object inventory is preserved).

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-60 | P2-R6, P2-R9, P2-R11, P2-R14 | UD-1, UD-4 (a), UD-6 (a), UD-7, UD-8, UD-13 (approved: Defer) | Step 1: `rewind journal migrate` on the fixture. Step 2: read the journal with H3/H4 only. Step 3: run `rewind journal verify` (a separate, independent open). Step 4: read again with H4. | Step 1: exit 0; stdout states version 2, epoch `E + 1`, and the backup path. Step 2: H4(d) version 2 verification passes; every table, row, and column obeys the column-level migration preservation rule above identically (seven unchanged tables byte/content equal to fixture; `proxy_leases` has `id = 1` unchanged and only the six permitted columns changed with `epoch = E + 1`, `fence_token` changed and `length >= 32`, `lock_dev`/`lock_ino` matching `<db>.lock`, `holder_pid` matching migrate PID, `acquired_at` not earlier than command start; `schema_meta` has `id = 1` unchanged and only `schema_version = 2` and `applied_at` rewritten); H3 strict with previous epoch E. Step 3: exit 0. Step 4: under UD-13 `Defer` (Phase 1 behavior), epoch is `E + 2`; preserved tables still equal the fixture's. | All |
| P2-61 | P2-R4 | UD-1, UD-4 (a), UD-6 (a) | `rewind proxy` on the fixture. | Exit 2, `MigrationRequiredError` text naming the migrate command; byte-unchanged; spawn log empty. | All |
| P2-62 | P2-R3 | UD-1, UD-4 (a), UD-6 (a) | Build a "version 3" journal in test code (v2 with `schema_meta` rebuilt to `CHECK (schema_version = 3)` and value 3), closed cleanly. Run `verify`, `proxy`, `migrate`. | Each exits 2 with `UnsupportedSchemaVersionError`; byte-unchanged; no backup; spawn log empty. H3 excluded (unsupported version), with this negative assertion. | All |
| P2-63 | P2-R9, spec section 5.3 | UD-1, UD-4 (a), UD-6 (a), UD-8 | Compare the journal migrated in P2-60 step 1 with a freshly bootstrapped v2 journal. | Identical object inventory and identical canonical fingerprints for all 21 objects (UD-8 overwrite-only); identical `table_info`, `foreign_key_list`, `index_list`/`index_info`; no `sqlite_master.sql` text quotes a table name that the reference does not. | All |
| P2-64 | P2-R10, P2-R25 (operational in migration) | UD-1, UD-4 (a), UD-6 (a), UD-7, UD-8 | For every statement index k of the migration transaction (0..n, plus "after the last statement, before v2 verification" and "after v2 verification, before COMMIT"), H1 **raise** `sqlite3.OperationalError` with `sqlite_errorcode = 778` and `sqlite_errorname = "SQLITE_IOERR_WRITE"` at k. | Each run exits 2; stderr is one `rewind:` line naming `MigrationError`, category `operational`, and `SQLITE_IOERR_WRITE`, with no traceback; afterwards byte-unchanged; H4(d) version 1 verification passes; epoch E and the whole `proxy_leases` row unchanged; no table named `*_v1`; the published backup exists and is not removed (it precedes the transaction). H3 strict. | All |
| P2-65 | P2-R10, P2-R4 | UD-1, UD-4 (a), UD-6 (a), UD-7, UD-13 (approved: Defer) | H1 **kill** at each point of P2-64 and at each backup step (after temporary file creation, after the backup copy, after its flush, after `link`). Then: (1) read with H3/H4 only; (2) run `rewind journal verify`; (3) run `rewind journal migrate` again. | (1) H4(d) version 1 verification passes; preserved tables, `schema_meta`, and the whole `proxy_leases` row logically unchanged (epoch still E); no `*_v1` table; H3 strict. (2) Exit 0; reports `schema_version: 1` and that migration is required; preserved tables unchanged; epoch `E + 1` under UD-13 `Defer` (Phase 1 adoption, C9). (3) Exit 0; journal at version 2 with epoch `E + 2`; a leftover temporary backup file from a kill during the backup steps is reported on stderr and not deleted. | All |
| P2-66 | P2-R10, P2-R25 | UD-1, UD-4 (a), UD-6 (a), UD-7 | Real disk full in the migration transaction: inside an unprivileged user and mount namespace (as Phase 1 D11 does), mount a tmpfs whose size is computed from measurements on an unconstrained copy: fixture size S + backup size B + half of the migration's WAL growth W, rounded down to pages; the test fails if W/2 is under 8 pages. Migrate with `--allow-tmpfs`. | Exit 2; `MigrationError` category `operational`, `SQLITE_FULL`, no traceback; H4(d) version 1 verification passes; journal logically unchanged with epoch E; backup published. Required on L: fails, not skips, if namespaces are unavailable. | L |
| P2-67 | P2-R7 | UD-1, UD-4 (a), UD-6 (a) | Apply each D7 tamper case to a fixture copy; migrate. | Exit 2, `JournalCorruptionError`, no traceback; byte-unchanged; no backup created; no `*_v1` table; version still 1. H3 expected-violation mode returns exactly `{I10}`. | All |
| P2-68 | P2-R14 | UD-1, UD-6 (a), UD-7 | Case A: migrate a fixture. Case B: create a regular file at the exact backup target name, then migrate. Case C: create a symbolic link at the target name pointing to a sentinel file, then migrate. Case D: H1 **raise** at the backup verification step (copy differs). | A: backup file exists at the target name, mode 0600, verifies with H4(d) as version 1, preserved tables and lease row equal the fixture's; no temporary file remains; H6 trace (L only) shows `fsync` on the backup file before `link` and `fsync` on the directory after it. B and C: exit 2, `MigrationError` (`category = "migration"`), before any write; journal byte-unchanged; the existing file or link and the sentinel are byte-unchanged and the link is not followed; no temporary file remains. D: exit 2, `MigrationError` (`category = "migration"`); journal byte-unchanged; no backup and no temporary file remain. | All (H6 part L) |
| P2-69 | Spec section 5.5 | UD-1, UD-4 (a), UD-6 (a), UD-17 | Install the Phase 1 build from `8a80384` in a separate virtual environment; run its `rewind journal verify` on a cleanly closed migrated journal. | Exit 2; stderr contains `fingerprint mismatch`; byte-unchanged (epoch not incremented). Required on Linux. | L |
| P2-70 | P2-R6 step 2, P2-R13 | UD-1, UD-4 (a), UD-6 (a) | `rewind journal migrate` on a v2 journal. | Exit 0; message that the journal is already at version 2; no DDL executed (fingerprints and preserved tables unchanged); no backup created; epoch + 1 from its adoption. | All |
| P2-71 | P2-R12 | UD-1, UD-4 (a), UD-6 (a) | After P2-60, open normally and insert a `journal_events` row referencing a non-existent call through the fenced path. | `foreign_keys` reads 1; the insert fails with a foreign key error; nothing committed. | All |
| P2-72 | P2-R10, P2-R25 (migration category) | UD-1, UD-4 (a), UD-6 (a), UD-7 | Three cases at each statement index of P2-64: (a) H1 **raise** `sqlite3.OperationalError` with `sqlite_errorcode = 1`, `SQLITE_ERROR`; (b) H1 **raise** a non-SQLite `RuntimeError`; (c) H1 **tamper** one version 2 DDL statement before execution so that the result does not match the v2 reference. | Each run exits 2; stderr is one `rewind:` line naming `MigrationError` and category `migration` (and `SQLITE_ERROR` in case (a); never `operational`, never `corruption`), with no traceback; rollback and database post-conditions match P2-64 (byte-unchanged, H4(d) v1 passes, epoch E and `proxy_leases` unchanged, no `*_v1`, published backup intact, H3 strict). | All |
| P2-73 | P2-R10, P2-R25 (corruption in migration) | UD-1, UD-4 (a), UD-6 (a), UD-7 | At three statement indexes, H1 **raise** `sqlite3.DatabaseError` with `sqlite_errorcode = 11`, `SQLITE_CORRUPT`. | Exit 2; stderr is one `rewind:` line naming `JournalCorruptionError` / corruption category and `SQLITE_CORRUPT` (not `MigrationError`), with no traceback; rollback and database post-conditions match P2-64 (byte-unchanged, H4(d) v1 passes, epoch E and `proxy_leases` unchanged, no `*_v1`, published backup intact, H3 strict). | All |
| P2-74 | P2-R14 step 6 | UD-1, UD-6 (a), UD-7 | Real disk full during the backup: tmpfs (as P2-66) sized S + B/2. | Exit 2, `MigrationError` category `operational`, no traceback; journal byte-unchanged; no backup and no temporary file remain. Required on L. | L |
| P2-75 | P2-R4, P2-R2 | UD-1, UD-4 (a), UD-6 (a), UD-13 (approved: Defer) | On a fixture: `rewind journal verify`, then `rewind report schema --format json`. | Both exit 0; both report `schema_version: 1` and that migration is required; preserved tables and `schema_meta` unchanged; no DDL executed; H3 strict. Under UD-13 `Defer` (Phase 1 behavior), epoch is `E + 1` after `verify` and `E + 2` after `report`. | All |

### 5.7 SQLite error classification (outside migration)

These tests check spec P2-R25 and section 8 for open, verification, adoption, and classification. Migration categories are covered by P2-64, P2-72, P2-73, P2-74. Every SQLite error category exits 2 in the CLI with one `rewind:` line and no Python traceback.

| ID | Req | Decisions | Procedure | Pass condition | Platform |
| --- | --- | --- | --- | --- | --- |
| P2-80 | P2-R25, section 8 | UD-1 | In-process table test of the classification function with constructed exceptions: every primary code listed in P2-R25 (`11, 26` and `3, 5, 6, 7, 8, 9, 10, 13, 14, 15, 22`), extended codes `778` (`SQLITE_IOERR_WRITE`), `779` (`SQLITE_CORRUPT_INDEX`), `517` (`SQLITE_BUSY_SNAPSHOT`); `sqlite_errorcode = 19` (`SQLITE_CONSTRAINT`); an exception with only `sqlite_errorname = "SQLITE_FULL"`; an exception with `sqlite_errorcode = "bad"` and `sqlite_errorname = "SQLITE_FULL"`; an exception with `sqlite_errorcode = "bad"` (non-int) and no `sqlite_errorname`; an exception with `sqlite_errorcode = None` and `sqlite_errorname = "SQLITE_UNKNOWN"`; an exception with neither attribute; `sqlite3.ProgrammingError`. | Each maps to the exact exception class in P2-R25 / section 8: `11, 26, 779` → `JournalCorruptionError`; the listed operational codes, `778`, `517`, and both name-only / non-int-with-valid-name `SQLITE_FULL` cases → `JournalOperationalError`; code `19`, non-int without valid name, unrecognized name, attribute-less exceptions, and `ProgrammingError` → base `JournalError` ("unclassified SQLite error"). No case maps to `JournalCorruptionError` without primary code `11` or `26` (or primary name `SQLITE_CORRUPT`/`SQLITE_NOTADB` when `sqlite_errorcode` is absent/non-int). All map to CLI exit 2. | All |
| P2-81 | P2-R25, section 8 (operational) | UD-1, UD-2, UD-3 (a) | `rewind journal verify` through H1 with **raise** `sqlite3.OperationalError` (`sqlite_errorcode = 778`, `SQLITE_IOERR_WRITE`) inside the adoption transaction (Case A). Repeat for `rewind proxy` inside the adoption transaction (Case B) and inside the classification transaction on a journal with orphan rows (Case C). | All three exit 2; stderr is one `rewind:` line naming the operational category and `SQLITE_IOERR_WRITE`, does not contain `"corruption"`, and has no traceback. Cases A & B: journal byte-unchanged (epoch E). Case C: adoption already committed epoch `E + 1`; classification rolled back so orphan rows and events are logically unchanged; spawn log empty in Cases B & C. H3 strict on the journal afterwards. | All |
| P2-82 | P2-R25, section 8 (operational, real) | UD-1 | Hold a write transaction (`BEGIN IMMEDIATE`) on the journal from a raw `sqlite3` connection in the test process (bypassing the lock, test-only), then run `rewind journal verify`. Release afterwards. | Exit 2 within 5 s + 3 s; stderr names the operational category and `SQLITE_BUSY`, with no traceback; not corruption; after release, the journal is logically unchanged with epoch E; H3 strict. | All |
| P2-83 | P2-R25, section 8 (unclassified: missing or non-int code) | UD-1 | `rewind journal verify` through H1 inside adoption: Case A **raise** `sqlite3.DatabaseError("x")` constructed without `sqlite_errorcode` or `sqlite_errorname`; Case B **raise** `sqlite3.DatabaseError("y")` with `sqlite_errorcode = "not-an-int"` and no `sqlite_errorname`. | Both exit 2 (`JournalError`); stderr says `"unclassified SQLite error"`, does not contain `"corruption"`, and has no traceback; journal byte-unchanged (epoch E); H3 strict. | All |
| P2-84 | P2-R25, section 8 (unclassified with code) | UD-1 | As P2-83 with `sqlite_errorcode = 19` and `sqlite_errorname = "SQLITE_CONSTRAINT"` (plus a subcase with only `sqlite_errorcode = 19` and no `sqlite_errorname`). | Both exit 2 (`JournalError`); stderr says `"unclassified SQLite error"` and includes `SQLITE_CONSTRAINT` (or `sqlite_errorcode=19` when name is absent), never `"corruption"`, with no traceback; journal byte-unchanged (epoch E); H3 strict. | All |

## 6. Acceptance gate for Phase 2

Phase 2 is accepted only when all of the following hold on the final commit, recorded in `docs/PHASE_2_ACCEPTANCE.md` from actual CI output:

1. Every test in sections 5.1–5.7 passes on each platform listed for it, with no unexplained skip. Tests tied to the decisions approved on 2026-12-05 follow the approved branch (`P2-06` durability section and `P2-53` with `UD-22` Add; `P2-32` with `UD-10`; `P2-35` with `UD-11` Yes; `P2-37` with `UD-12` report-only; `P2-42` with `UD-19` Document only; `verify`/`report` epoch-increment assertions in `P2-02, P2-19, P2-33, P2-34, P2-60, P2-65, P2-75` with `UD-13` Defer) and are not skipped. `P2-54` is manual and optional (UD-16).
2. The Phase 1 suite passes unchanged (P2-07).
3. `ruff check` and `ruff format --check` pass.
4. P2-54 is either run and reported, or reported as not run (UD-16).
5. The acceptance document lists every P2-R requirement with its tests and status, and lists every decision and its status.

## 7. What these tests cannot prove

- **Power loss.** `SIGKILL` leaves every completed `write()` in the kernel page cache. Crash tests therefore prove atomicity and crash consistency against process death, not durability against power loss or kernel panic. CI cannot cut power to a runner. P2-54 is the optional manual harness.
- **Hardware flush honesty.** P2-50 shows that REWIND (through SQLite) issues `fsync`/`fdatasync` before forwarding on Linux. It cannot show that the device persisted the data. P2-51 shows that `fullfsync` is enabled on macOS; tracing `F_FULLFSYNC` calls on hosted macOS runners (for P2-51 or for the backup flush in P2-68) would need `dtruss`, which System Integrity Protection blocks, so the system call itself is not observed there.
- **Injected versus real errors.** P2-64, P2-72, P2-73, P2-81, P2-83, P2-84 inject exceptions with chosen codes. Real `SQLITE_FULL` (P2-66, P2-74, Linux) and real `SQLITE_BUSY` (P2-82), `SQLITE_CORRUPT` (P2-30), and `SQLITE_NOTADB` (P2-31) are produced for real; real `SQLITE_IOERR` is not.
- **SQLite library variation.** Results apply to the SQLite version each runner's Python links, printed in the log.
- **Filesystem coverage.** CI exercises ext4 (L) and APFS (MA, MI), plus tmpfs where noted. Other allowlisted filesystems are not exercised.
- **Upstream behavior.** The fake upstream is cooperative and local. Real upstream side effects and retries inside the upstream are outside these tests.
- **Concurrency beyond the lease model.** A writer that bypasses the lock is out of the threat model (`docs/threat-model.md:19`); P2-43, P2-46, and P2-82 bypass it only to simulate failures.

## 8. Traceability (requirement → tests)

| Requirement | Tests |
| --- | --- |
| P2-R1 | P2-36, P2-62 |
| P2-R2 | P2-02, P2-36, P2-63, P2-75 |
| P2-R3 | P2-62 |
| P2-R4 | P2-61, P2-65, P2-75 |
| P2-R5 | P2-01, P2-20 |
| P2-R6 | P2-45, P2-60, P2-70 |
| P2-R7 | P2-67 |
| P2-R8 | P2-64, P2-72 (statement-level injection relies on individual execution) |
| P2-R9 | P2-60, P2-63, P2-64, P2-72 |
| P2-R10 | P2-64, P2-65, P2-66, P2-72, P2-73 |
| P2-R11 | P2-45, P2-60 |
| P2-R12 | P2-71 |
| P2-R13 | P2-69, P2-70 |
| P2-R14 | P2-60, P2-65, P2-68, P2-74 |
| P2-R15, P2-R16 | P2-10 to P2-16, P2-42 |
| P2-R17 | P2-04, P2-15 |
| P2-R18 | P2-21 |
| P2-R19 | P2-17, P2-18 |
| P2-R20 | P2-43, P2-44, P2-46 |
| P2-R21 | P2-04, P2-18 |
| P2-R22 | P2-05, P2-50, P2-52 |
| P2-R23 | P2-05, P2-51, P2-52 |
| P2-R24 | P2-06, P2-53 (UD-22, approved) |
| P2-R25 | P2-30, P2-31, P2-36, P2-64, P2-66, P2-72, P2-73, P2-74, P2-80, P2-81, P2-82, P2-83, P2-84 |
| P2-R26 | P2-32 (UD-10, approved) |
| P2-R27 | P2-35 (UD-11, approved) |
| P2-R28 | P2-30, P2-31, P2-35, P2-64, P2-67, P2-68 (unchanged-file assertions) |
| I1–I10 | H3 strict after every valid-state test; P2-03, P2-08, P2-19, P2-22, P2-33, P2-34 |
| I11 | P2-03, P2-12, P2-22, P2-50 |
| I12 | P2-03, P2-14, P2-15, P2-22 |
| C9 single writer and fencing | P2-40, P2-41, P2-42, P2-45, P2-46 |
| Data invariants in `journal verify` (UD-12, approved: report-only) | P2-37 |
| Read-only inspection / epoch on `verify` and `report` (UD-13, approved: Defer) | P2-02, P2-19, P2-33, P2-34, P2-60, P2-65, P2-75 |
| Upstream survival on proxy SIGKILL (UD-19, approved: document only) | P2-42 |
| Power-loss durability (spec section 6.2 item 3, section 6.5) | P2-54 (manual, optional, UD-16, approved) |
| Regression of Phase 1 | P2-07 |
| Harness validity | P2-08 |
| Owner-approved decisions | UD-1: all P2 tests; UD-2: P2-04, P2-10 to P2-18, P2-21, P2-22, P2-42, P2-43, P2-44, P2-46, P2-81; UD-3: P2-04, P2-10 to P2-18, P2-21, P2-22, P2-42, P2-43, P2-44, P2-46, P2-81; UD-4: P2-01 to P2-03, P2-07, P2-08, P2-11 to P2-18, P2-20 to P2-22, P2-33, P2-34, P2-36, P2-37, P2-42, P2-45, P2-60 to P2-67, P2-69 to P2-73, P2-75; UD-5: P2-16, P2-17, P2-18; UD-6: P2-41, P2-45, P2-60 to P2-75; UD-7: P2-45, P2-60, P2-64 to P2-68, P2-72 to P2-74; UD-8: P2-01, P2-07, P2-36, P2-45, P2-60, P2-63, P2-64; UD-9: P2-05, P2-06, P2-51, P2-52, P2-54; UD-17: P2-69 |
