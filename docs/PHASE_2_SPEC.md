# REWIND Phase 2 — Durable Journal: Specification (Approved)

Status: APPROVED. Every decision in section 12 is approved. Nothing in this document is implemented yet.
Revision: 2026-12-05, reconciled with `docs/PHASE_2_TEST_PLAN.md`. UD-1 through UD-9 and UD-17 were approved in the 2026-11-26 reviews. UD-10 through UD-16 and UD-18 through UD-22 were approved under their Recommendation column by owner instruction 2026-12-05. Section 12 records each approval source and any assumed recommended option.
Baseline: `main` at `8a803843663e7c8c24c60e6bc6298df504710789`, the accepted and frozen Phase 1.
Companion documents: `docs/PHASE_2_TEST_PLAN.md` (acceptance tests) and `docs/PHASE_2_ARCHITECTURE_REVIEW.md` (implementation sequence).

This specification does not change Phase 1 behavior, Phase 1 documentation, or the frozen Phase 1 architecture. Where Phase 2 would change an observable Phase 1 behavior, the change is listed explicitly in section 7.

## 0. How to read this document

Every statement carries one of these labels:

| Label | Meaning |
| --- | --- |
| **[SOURCE]** | Recovered from a written source, cited as `file:line`. |
| **[CODE]** | Observed in the Phase 1 code at `8a80384`, cited as `file:line`. |
| **[OBSERVED]** | Reproduced by running the Phase 1 build during this review (Linux x86_64, ext4, Python 3.13.5, SQLite 3.46.1). |
| **[PROPOSED]** | A requirement this document proposes. It is not recovered from history. Where it depends on a decision, section 12 records the approval. |
| **[UD-n]** | A decision recorded in section 12. All are approved. |

Source locations:

- The design baseline lives in the repository under `docs/design-baseline/`. The owner's original spec pack lives outside the repository (`REWIND/reference/phase-0.3/`). The two copies have identical line numbering; they differ only in the wording of five lines that refer to the implementer. Citations below use the repository copy.
- `PHASE_1_MASTER_PLAN.md` (owner's spec pack) and `START_HERE.md` exist only in the owner's spec pack, not in the repository. They are cited by filename; `PHASE_1_MASTER_PLAN.md:<n>` below always means that file.
- The spec pack also contains a short instruction file for the implementer. It is cited as "the phase-0.3 handoff note".

## 1. What the written record says about Phase 2

### 1.1 The only written definition of Phase 2 is its name

A full-text search of the spec pack, the repository (all files and all 12 commits), and the bodies of PR #1 and PR #2 finds the following, and nothing else, about Phase 2:

| Location | Text |
| --- | --- |
| `README.md:7` | "Phase names: 0 research, 1 MCP proxy, 2 durable journal, 3 reconciliation, 4 deterministic chaos benchmark, 5 verified compensation, 6 release. Phase 2 has not started." |
| `docs/PHASE_1_ACCEPTANCE.md:11` | "\| 2 \| Durable journal \| Not started. \|" |
| `CHANGELOG.md:21`, `CHANGELOG.md:27` | "\| 2 \| Durable journal \|" and "Phase 2 is not started." |
| PR #2 description, first paragraph | "Phase 2 (durable journal) has not started." |

**[SOURCE]** None of the spec pack documents mentions Phase 2 by number. The phase map above was added to the repository during Phase 1 from the owner's review; it is not in the spec pack. The spec pack numbers only two later phases: Phase 5, for runtime supplemental compensation and partial non-monetary compensation (`PHASE_1_MASTER_PLAN.md:86` in the owner's spec pack, `docs/design-baseline/ARCHITECTURE_DECISIONS.md:186`, `:191`). It names "later phases" generically (`docs/design-baseline/COMMERCIAL_PRODUCT_MISSION.md:29`: "Later phases: recovery/reconciliation capabilities and broader integrations").

**Consequence:** the detailed responsibilities of Phase 2 cannot be recovered from the written record. (UD-1, approved per owner instruction 2026-11-26 (third review); recommended scope in section 3 assumed.) The scope in section 3 is derived from (a) the phase name, (b) the written product direction, (c) the explicit Phase 1 exclusions, and (d) the gaps that Phase 1 itself documents. Each item states which of these it rests on.

### 1.2 Written constraints that bind Phase 2

These are written requirements that apply to every phase, or that describe what the journal must eventually do. They constrain Phase 2 even though they do not mention it.

| # | Constraint | Source |
| --- | --- | --- |
| C1 | No universal exactly-once claim. A proxy alone cannot guarantee exactly-once without upstream idempotency, lookup, or reconciliation. | `PHASE_1_MASTER_PLAN.md:51`; `docs/design-baseline/PHASE_0.3_BASELINE.md:27-29`; `docs/design-baseline/ARCHITECTURE_DECISIONS.md:196` |
| C2 | An outcome that evidence cannot establish is `IN_DOUBT`, not an automatic retry. | `PHASE_1_MASTER_PLAN.md:53`; `PHASE_0.3_BASELINE.md:31`; `ARCHITECTURE_DECISIONS.md:195`, `:199` |
| C3 | Record durable intent before an external side effect is attempted; record the observed outcome; preserve ambiguity for later reconciliation; never repeat a potentially completed side effect without a defensible basis. | `PHASE_0.3_BASELINE.md:44-50` |
| C4 | "Use durable, transactionally protected state." "Preserve evidence; do not silently rewrite history." "Prefer deterministic behavior over heuristic recovery." | `PHASE_0.3_BASELINE.md:57-60` |
| C5 | Any missing or altered schema object is corruption (`JournalCorruptionError`). Never silently recreate or repair a damaged existing database. | `ARCHITECTURE_DECISIONS.md:141`; `PHASE_1_MASTER_PLAN.md:376` |
| C6 | Unknown schema versions fail closed. | `ARCHITECTURE_DECISIONS.md:152`; `PHASE_1_MASTER_PLAN.md:403` |
| C7 | WAL, `synchronous=FULL`, `foreign_keys=ON`, `busy_timeout=5000`, configured and read back before the schema transaction; `isolation_level=None`; no PRAGMA in `schema.sql`; no `executescript()`. | `ARCHITECTURE_DECISIONS.md:130-138`; `PHASE_1_MASTER_PLAN.md:327-343` |
| C8 | DDL is atomic; a failure leaves no partial schema. | `ARCHITECTURE_DECISIONS.md:139`; `PHASE_1_MASTER_PLAN.md:344-346`; `PHASE_1_SCOPE_AND_ACCEPTANCE.md:77` (D9) |
| C9 | Exclusive nonblocking `flock` on `<db>.lock` with inode verification; epoch increments on each open of an existing database; every mutation verifies the fence inside the same `BEGIN IMMEDIATE` transaction; all writes use the fenced path. | `ARCHITECTURE_DECISIONS.md:147-151`; `PHASE_1_MASTER_PLAN.md:395-402` |
| C10 | Append-only protection for journal events, compensation adjustments, and operator resolutions. | `ARCHITECTURE_DECISIONS.md:190`; `PHASE_1_MASTER_PLAN.md:443-446` |
| C11 | A cancellation message does not prove the external operation was cancelled. | `ARCHITECTURE_DECISIONS.md:198` |
| C12 | `CALL_ID_FALLBACK` does not deduplicate a new call ID for the same business intent and does not justify retrying an `IN_DOUBT` operation. | `ARCHITECTURE_DECISIONS.md:175`; `PHASE_1_MASTER_PLAN.md:492-494` |
| C13 | Do not implement later phases; do not expand scope because a feature looks useful. | `PHASE_1_MASTER_PLAN.md:88`, `:603`; `PHASE_1_SCOPE_AND_ACCEPTANCE.md:39` |
| C14 | Supported filesystems are an allowlist (Linux: ext2/3/4, xfs, btrfs, zfs, f2fs, jfs, reiserfs; macOS: apfs, hfs, ufs, zfs); `tmpfs` only when explicitly enabled. | `ARCHITECTURE_DECISIONS.md:113-126` |
| C15 | Never fabricate test output, coverage, benchmark results, or platform verification. | `PHASE_1_MASTER_PLAN.md:599`; `PHASE_1_SCOPE_AND_ACCEPTANCE.md:131` |

### 1.3 Gaps that Phase 1 documents and leaves open

| Gap | Source |
| --- | --- |
| "A crash can leave `INTENT_RECORDED` or `FORWARDED`. This build does not classify those rows on the next open." | `docs/PHASE_1_ACCEPTANCE.md:41` |
| "A crash between the intent record and a completed response can leave a non-terminal row. Phase 1 will not decide that row for you." | `README.md:87` |
| "Schema version 1 is the only accepted version. A future version must fail closed on this build rather than migrating in place. There is no migration tool in Phase 1." | `docs/operations.md:37` |
| "No recovery scan, reconciliation probe, or compensation execution." | `docs/PHASE_1_ACCEPTANCE.md:40` |

### 1.4 Phase 1 exclusions and where the phase map puts them

The Phase 1 exclusion list is `PHASE_1_MASTER_PLAN.md:73-84` (owner's spec pack) and `PHASE_1_SCOPE_AND_ACCEPTANCE.md:24-37`.

| Excluded from Phase 1 | Phase per the owner's phase map (`README.md:7`) | Phase 2? |
| --- | --- | --- |
| Recovery engine | Not mapped to any phase in writing | (UD-2, approved per owner instruction 2026-11-26 (third review); recommended option assumed.) Phase 2 does only restart *classification* (section 3.3); any recovery action belongs to Phase 3 or later. |
| Automatic retry engine | Not mapped. C2 and C12 forbid automatic retry of ambiguous side effects. | No. |
| Reconciliation runtime | 3 (reconciliation) | No. |
| Compensation execution runtime; runtime `RECORD_SUPPLEMENTAL_COMPENSATION`; partial non-monetary compensation | 5 (verified compensation); also `PHASE_1_MASTER_PLAN.md:86` | No. |
| Deterministic chaos benchmark | 4; also `PHASE_1_MASTER_PLAN.md:539` | No. Phase 2 crash tests are pass/fail acceptance tests, not a benchmark, and report no metric values. |
| Streamable HTTP / SSE, dashboard, parallel causal DAG, SaaS, multi-tenancy, billing, licensing, hosted infrastructure, launch machinery | Not mapped; commercialization is a later, separate track (`COMMERCIAL_PRODUCT_MISSION.md:26-32`) | No. |

## 2. Review of the Phase 1 journal as merged

### 2.1 Files

| File | Role |
| --- | --- |
| `src/rewind/journal/schema.sql` | Schema version 1 DDL: 9 tables, 4 indexes, 8 triggers (21 objects). |
| `src/rewind/journal/store.py` | `Journal`: open, lock, PRAGMAs, bootstrap, adoption, fenced `write()`, transitions. |
| `src/rewind/journal/integrity.py` | Exact comparison of a live database with a reference built from `schema.sql`. |
| `src/rewind/journal/inventory.py` | Expected object names. |
| `src/rewind/journal/canonical.py`, `sqlsplit.py` | DDL canonicalization (SHA-256) and statement splitting. |
| `src/rewind/proxy/session.py` | Calls the journal on the tool-call path. |
| `src/rewind/cli.py` | Opens the journal before the upstream is started. |

### 2.2 Connection configuration **[CODE]**

`_configure_pragmas` (`store.py:503-517`) sets and reads back:

| PRAGMA | Value | Read-back check |
| --- | --- | --- |
| `journal_mode` | `WAL` | must read `wal` |
| `synchronous` | `FULL` | must read `2` |
| `foreign_keys` | `ON` | must read `1` |
| `busy_timeout` | `5000` | must read `5000` |

Any mismatch raises `JournalError` (`store.py:512-517`). Connections use `isolation_level=None` (`store.py:376-380`).

Not set anywhere in `src/` or `tests/` (search for `fullfsync`, `checkpoint`, `wal_autocheckpoint`, `user_version`, `application_id`, `integrity_check`, `quick_check` returns no matches):

- `PRAGMA fullfsync` and `PRAGMA checkpoint_fullfsync` (both default off per the SQLite documentation). See section 6.4.
- `PRAGMA wal_autocheckpoint` (SQLite default applies; automatic checkpoints happen during commits).
- `PRAGMA quick_check` / `integrity_check` (page-level structure is never checked). See section 2.7.

Note: `PRAGMA journal_mode=WAL` is executed before any verification (`store.py:504`, called from `store.py:386`). WAL mode is persistent in the database header, so opening an arbitrary rollback-mode SQLite file switches it to WAL before REWIND decides whether it is a REWIND journal. This is a Phase 1 behavior; Phase 2 does not change it unless approved **[UD-20]**.

### 2.3 Schema version 1 **[CODE]**

- `schema_meta`: one row (`id = 1`), `schema_version INTEGER NOT NULL CHECK (schema_version = 1)` (`schema.sql:1-5`). The version is pinned in the DDL itself, so any version change requires rebuilding this table.
- `proxy_leases`: one row (`id = 1`) with `epoch >= 1`, a fence token of at least 32 characters, `lock_dev`, `lock_ino`, `holder_pid`, `acquired_at` (`schema.sql:7-15`). There is no epoch history.
- `transactions` (`state IN ('OPEN','CLOSED')`) and `proxy_sessions` (`schema.sql:17-30`). Each proxy session creates one transaction (`store.py:220-236`, `session.py:96-97`, `:124-125`). Nothing in `src/` ever writes `CLOSED`.
- `tool_calls`: primary key `(call_id, tx_id)`; `state IN ('INTENT_RECORDED','FORWARDED','RESPONSE_OBSERVED','IN_DOUBT','CANCEL_REQUESTED')` (`schema.sql:32-62`). The schema does not restrict which state follows which; the state machine is enforced only by the conditional `UPDATE` in `mark_tool_state` (`store.py:292-311`).
- `journal_events`: `event_type IN ('INTENT_RECORDED','FORWARDED','RESPONSE_OBSERVED','TRANSPORT_LOST','CANCEL_REQUESTED')`; `evidence_kind IN ('RESPONSE_CONFIRMED','EXTERNALLY_RECONCILED','TRANSPORT_LOST')` or NULL; `UNIQUE (call_id, tx_id, seq)`; foreign key to `tool_calls` (`schema.sql:64-87`). UPDATE and DELETE are rejected by triggers (`schema.sql:276-286`).
- Compensation tables and triggers: schema-only, Phase 5 runtime (`schema.sql:89-205`, `:220-310`).
- No table uses `AUTOINCREMENT`; `journal_events.event_id` is an `INTEGER PRIMARY KEY` (rowid alias).

`journal_events` is not the parent of any foreign key. `tool_calls` is the parent of foreign keys from `tool_calls` (self), `journal_events`, `compensation_calls`, and `operator_resolutions`. This matters for migration (section 5.4).

### 2.4 Open, bootstrap, adoption, and fencing **[CODE]**

1. `Journal.open` validates the filesystem (`store.py:106`), then `_open_locked` creates `<db>.lock` with mode 0600, takes `flock(LOCK_EX | LOCK_NB)` (busy → `LeaseBusyError`), checks the lock inode, and opens SQLite (`store.py:364-383`).
2. PRAGMAs are configured; a `sqlite3.DatabaseError` at this point becomes `JournalCorruptionError` (`store.py:385-388`).
3. A database with zero non-internal objects is new (`store.py:389-392`). A new database is bootstrapped in one `BEGIN IMMEDIATE` transaction: every statement executed individually, metadata seeded (version 1, epoch 1), the result verified against the reference, then `COMMIT` (`store.py:402-430`).
4. An existing database is adopted in one `BEGIN IMMEDIATE` transaction: full verification, then `epoch = epoch + 1` with a new token, lock identity and PID (`store.py:432-469`).
5. Every later mutation uses `write()`: lock inode check, `BEGIN IMMEDIATE`, fence-row check (epoch, token, lock dev/ino) inside the transaction, body, `COMMIT`; any exception rolls back (`store.py:152-177`, `:484-500`).
6. Any exception during open closes the connection and releases the lock (`store.py:115-123`, `:126-138`).

`journal verify` and `report schema` take the lock and increment the epoch; they are not read-only (`docs/operations.md:21`, `README.md:70`).

### 2.5 Tool-call path and transaction boundaries **[CODE]**

For one accepted `tools/call` (`session.py:444-541`, `:569-615`):

| Step | Action | Transaction |
| --- | --- | --- |
| T1 | Insert `tool_calls` row in `INTENT_RECORDED` and event seq 1 `INTENT_RECORDED` (`store.py:238-271`). Failure → client error, nothing forwarded (`session.py:496-502`). | One fenced transaction (commit C1). |
| T2 | Write the request bytes to the upstream pipe (`session.py:515`). | None. |
| T3a | If the write failed: `INTENT_RECORDED → IN_DOUBT` with `TRANSPORT_LOST` (`session.py:516-526`). | One fenced transaction. |
| T3 | `INTENT_RECORDED → FORWARDED` (`session.py:528-534`). If this write fails, `-32603 EVIDENCE_NOT_RECORDED` and an attempt to mark `IN_DOUBT` (`session.py:535-537`, `:693-726`). | One fenced transaction (commit C2). |
| T4 | Upstream response arrives. Waits for T3's gate (`session.py:595-601`). | None. |
| T5 | `FORWARDED → RESPONSE_OBSERVED` with `RESPONSE_CONFIRMED` and the SHA-256 of the result or error (`session.py:603-611`). Failure → `-32603 EVIDENCE_NOT_RECORDED`, result withheld, attempt to mark `IN_DOUBT` (`session.py:612-614`). | One fenced transaction (commit C3). |
| T6 | Send the response to the client (`session.py:615`). | None. |

Other transitions: cancellation `INTENT_RECORDED|FORWARDED → CANCEL_REQUESTED` (`session.py:636-654`); pending calls at fatal upstream errors or at shutdown `INTENT_RECORDED|FORWARDED|CANCEL_REQUESTED → IN_DOUBT` with `TRANSPORT_LOST` (`session.py:772-796`, `:728-753`).

Every transition is a conditional `UPDATE ... WHERE state = expected` plus the event insert, in one fenced transaction; zero matched rows raises `StateTransitionError` and appends nothing (`store.py:273-311`).

Journal writes are synchronous calls made from the asyncio event loop. A write waiting on `busy_timeout` (up to 5000 ms) blocks the loop for that time. This is a Phase 1 property; see risk R9.

### 2.6 Phase 1 state machine (as implemented)

```text
                 (T1 commit)
   [none] ─────────────────────► INTENT_RECORDED
                                   │   │     │
                    (T3 commit)    │   │     │ (cancel)
                                   ▼   │     ▼
                              FORWARDED │  CANCEL_REQUESTED
                               │   │    │     │
             (T5 commit)       │   │(cancel)  │
                               ▼   └────────► │
                     RESPONSE_OBSERVED        │
                                              │
   INTENT_RECORDED, FORWARDED, CANCEL_REQUESTED ──(transport lost, shutdown,
                                                   evidence write failure)──► IN_DOUBT
```

`RESPONSE_OBSERVED` and `IN_DOUBT` have no outgoing transitions in Phase 1. `IN_DOUBT` is unresolved, not terminal in the business sense; resolving it is reconciliation (Phase 3).

Two Phase 1 behaviors worth recording for later phases (no change proposed here; **[UD-15]**):

- A response that arrives for a call in `CANCEL_REQUESTED` fails the `only_from="FORWARDED"` condition (`session.py:610`), so the call becomes `IN_DOUBT` and the client receives `-32603 EVIDENCE_NOT_RECORDED` instead of the result (`session.py:612-614`, `:700-726`).
- A cancellation that commits between T1 and T3 makes T3's condition fail, with the same outcome (`session.py:533-537`).

### 2.7 Crash behavior today

| Crash point (process killed) | Row after restart (Phase 1) | Upstream may have received the call? |
| --- | --- | --- |
| Before C1 commits | No row (WAL rollback) | No (T2 follows C1) |
| After C1, before T2 | `INTENT_RECORDED` forever | No |
| After T2, before C2 | `INTENT_RECORDED` forever | Yes |
| After C2, before C3 | `FORWARDED` forever | Yes |
| During C3 (before commit) | `FORWARDED` forever | Yes; result never delivered |
| After C3, before T6 | `RESPONSE_OBSERVED`; client never received the result | Yes |
| After `CANCEL_REQUESTED` commits | `CANCEL_REQUESTED` forever | Possibly |

The restart path never looks at these rows: adoption only verifies schema and increments the epoch (`store.py:432-469`). The previous transaction stays `OPEN` (section 2.3).

**[OBSERVED]** Page-level corruption is not mapped to `JournalCorruptionError`. Changing the b-tree page-type byte of the `tool_calls` root page in a valid Phase 1 database and running `rewind journal verify` produced an uncaught `sqlite3.DatabaseError: database disk image is malformed` from `PRAGMA foreign_key_check` (`integrity.py:125`), a Python traceback, and exit status 1 instead of the documented exit 2. `cli.py:43-45` catches only `RewindError`. Corruption in pages that verification does not read is not detected at open at all, because no `quick_check` or `integrity_check` runs.

### 2.8 Durability actually provided by Phase 1

| Event | Committed transaction survives? | Reasoning |
| --- | --- | --- |
| Process crash (including SIGKILL) | Yes, on every platform | A committed WAL frame has been written to the kernel; the kernel retains it after the process dies. SQLite recovers the WAL at next open. |
| OS crash or power loss, Linux, allowed local filesystem, storage that honors flush | Yes | `synchronous=FULL` in WAL mode syncs the WAL after each commit; the SQLite documentation states FULL is ACID, including durable, in WAL mode. |
| OS crash or power loss, macOS | **Not guaranteed** | SQLite uses `fsync()` unless `PRAGMA fullfsync` is on. On macOS, `fsync()` does not force the drive's write cache to stable storage; only `fcntl(F_FULLFSYNC)` does. Phase 1 does not enable `fullfsync` (section 2.2). |
| Storage that acknowledges flushes it has not performed (some consumer drives, some virtual disks) | Not guaranteed | Outside REWIND's control on any platform. |
| `--allow-tmpfs` | No durability across reboot or power loss | tmpfs is memory-backed. |
| Network filesystems | Refused | Not in the allowlist (C14). WAL also requires shared memory that network filesystems do not provide reliably. |

Existing documentation describes the Phase 1 journal as durable without the macOS qualification (`docs/commercialization-roadmap.md:5`). Phase 2 does not edit Phase 1 documents; the qualification belongs in Phase 2's documentation (section 9).

## 3. Phase 2 scope (proposed)

Phase 2 makes the journal's durability and restart behavior explicit, testable, and upgradeable, without resolving any uncertain outcome (UD-1, approved per owner instruction 2026-11-26 (third review); recommended section 3 scope assumed).

### 3.1 In scope

| ID | Requirement | Basis |
| --- | --- | --- |
| S1 | Schema version gate: the database version is read first; each supported version is verified exactly; an unknown or newer version is refused without modification. | C5, C6; `docs/operations.md:37` |
| S2 | Forward-only, atomic, verified migration from schema version 1 to version 2, with no partial schema and no repair. | C5, C8; `docs/operations.md:37` ("no migration tool in Phase 1") |
| S3 | Restart classification: on proxy start, every tool-call row left non-terminal by a previous lease holder becomes `IN_DOUBT` with one append-only classification event. No upstream contact. No re-send. No resolution. | C2, C3, C4, C11; `docs/PHASE_1_ACCEPTANCE.md:41`; `README.md:87` |
| S4 | Explicit durability configuration and its read-back, including the macOS flush setting (UD-9, approved by the owner on 2026-11-26). | C4, C7; section 2.8 |
| S5 | Corruption handling: any SQLite corruption or "not a database" error during open is `JournalCorruptionError` (exit 2), and the database file is not modified. Page-level `quick_check` at `verify` and `proxy` open **[UD-10]**, approved. Orphan-WAL guard **[UD-11]**, approved. | C5; section 2.7 [OBSERVED] |
| S6 | Journal data invariants (section 6.1) are checked by the test suite after every crash test, and reported (report-only, not enforced) by `journal verify` **[UD-12]**, approved. | C4 |
| S7 | Phase 2 documentation: the durability guarantee statement, platform caveats, migration procedure, restart classification, and a Phase 2 acceptance and traceability record. | C15; `PHASE_1_MASTER_PLAN.md:603` |

### 3.2 Out of scope (deferred)

| Deferred item | Phase | Basis |
| --- | --- | --- |
| Deciding the outcome of any `IN_DOUBT` row, upstream lookup or probe, producing `EXTERNALLY_RECONCILED` evidence, writing `operator_resolutions` | 3 (reconciliation) | `README.md:7`; C2, C3 ("preserve that ambiguity for later reconciliation") |
| Any automatic retry or re-send of a call, including after restart | Never by default; no phase authorizes it in writing | C2, C12 |
| Duplicate suppression or stored-result replay by business key | Not assigned to any phase **[UD-21]** | `README.md:86` |
| Chaos benchmark and measured metrics (SCR, EOA, UOR, DSER) | 4 | `PHASE_1_MASTER_PLAN.md:539-547`; `docs/metrics.md:3` |
| Compensation execution, supplemental compensation runtime, partial non-monetary compensation | 5 | `PHASE_1_MASTER_PLAN.md:86` |
| Packaging, distribution, release process | 6 | `README.md:7` |
| HTTP/SSE, dashboard, SaaS, multi-tenancy, billing, licensing, hosted service | Not scheduled | `PHASE_1_MASTER_PLAN.md:78-84`; `COMMERCIAL_PRODUCT_MISSION.md:32` |
| Changes to protocol handling, framing, discovery, contracts, filesystem validation | Not Phase 2 | Frozen Phase 1 architecture |
| Moving journal writes off the event loop, read-only open mode, parent-death handling for the upstream | Not Phase 2 (UD-13 Defer and UD-19 Document only, both approved) | **[UD-13]**, **[UD-19]**, risk R9 |

### 3.3 Why restart handling stops at classification

**[SOURCE]** The written product direction is: record intent, forward, record the observed outcome, and "If the outcome is ambiguous, preserve that ambiguity for later reconciliation" (`PHASE_0.3_BASELINE.md:48-49`). Reconciliation is Phase 3 in the owner's phase map (`README.md:7`). Automatic retry of an ambiguous side effect is forbidden (`PHASE_1_MASTER_PLAN.md:53`, `ARCHITECTURE_DECISIONS.md:195`).

**[PROPOSED]** A non-terminal row left by a dead lease holder has an outcome that the journal cannot establish:

- `INTENT_RECORDED`: the process may have died before or after writing the request to the upstream (section 2.7). The journal has no record that distinguishes the two.
- `FORWARDED`: the request left the process; the response, if any, was not recorded.
- `CANCEL_REQUESTED`: cancellation does not prove the operation stopped (C11).

The only state that represents "the outcome cannot be established" is `IN_DOUBT` (C2). Leaving the row in its old state would misrepresent it as still in progress under a lease that no longer exists. Moving it to `IN_DOUBT` changes the label from "in progress" to "unknown", adds no claim about the external outcome, and appends evidence instead of rewriting it (C4). Any step beyond that (deciding, retrying, compensating) needs evidence that only reconciliation can obtain.

Accepted cost: an `INTENT_RECORDED` row whose request was never written to the upstream becomes `IN_DOUBT` although no side effect could have happened. The journal cannot tell this case apart, so this conservative over-classification is required, not a defect. Phase 3 may resolve such rows.

## 4. Phase 2 functional requirements

Requirement IDs are `P2-R<n>`. Test IDs in `docs/PHASE_2_TEST_PLAN.md` reference them.

### 4.1 Schema version gate (S1)

- **P2-R1** Before full verification, inside the adoption transaction, the journal reads `schema_meta.schema_version` for `id = 1`. If the `schema_meta` table is missing or has no such row, the database is corrupt (`JournalCorruptionError`). A SQLite error raised while reading it is classified by P2-R25.
- **P2-R2** The build carries one frozen reference DDL per supported version: version 1 is byte-identical to `schema.sql` at `8a80384`; version 2 is the new `schema.sql`. The live database is verified against the reference for the version it declares, with the full Phase 1 verification (inventory, fingerprints, `table_info`, `foreign_key_list`, `index_list`/`index_info`, `foreign_key_check`, metadata). A declared version whose DDL does not match its reference is corruption.
- **P2-R3** A declared version greater than the newest supported version raises a distinct `UnsupportedSchemaVersionError` (a `JournalError` subclass, exit 2) and does not modify the database: the lease epoch is not incremented and the main database file is byte-identical before and after.
- **P2-R4** A declared version lower than the newest supported version and known to the build (version 1) is not adopted by `rewind proxy`. Under UD-6 (approved per owner instruction 2026-11-26 (third review); recommended option (a) assumed), `rewind proxy` refuses with `MigrationRequiredError` (exit 2, no modification) and names the migration command. `rewind journal verify` and `rewind report schema` do not refuse a version 1 journal: they verify it against the version 1 reference (P2-R2), adopt it like any valid journal (epoch + 1, C9), exit 0, and report `schema_version: 1` together with a statement that migration is required.
- **P2-R5** A new database is bootstrapped directly at the newest version. It is never created at version 1 and then migrated.

### 4.2 Migration from version 1 to version 2 (S2)

Schema version 2 content is in section 5.

- **P2-R6** Migration runs only while holding the `flock` lease, in one `BEGIN IMMEDIATE` transaction, and is the establishment write for that open (it installs the new epoch and token in the same transaction, as adoption does today). Lifecycle of `rewind journal migrate --db PATH` (UD-6, approved per owner instruction 2026-11-26 (third review); option (a) assumed), for a journal whose epoch is E before the command:
  1. Validate the filesystem, take the `flock`, configure and read back PRAGMAs, read the declared version without writing.
  2. Version 2: perform a normal adoption (epoch E + 1), execute no DDL, create no backup, print that the journal is already at version 2, close, exit 0. Newer than 2: P2-R3. Version 1: continue.
  3. Write and publish the mandatory backup (P2-R14). Any backup failure ends the command here with exit 2 and no database change.
  4. Run the migration transaction: v1 verification, DDL and copy, `schema_meta` update, `foreign_key_check`, v2 verification, lease update to epoch E + 1 with a new token and the current lock identity and holder, `COMMIT`.
  5. Close the connection and release the lock. The command does not reopen the journal. It prints the new version, the epoch (E + 1), and the backup path, and exits 0.

  Migration therefore increments the epoch exactly once. Any later open (for example `rewind journal verify`) is a separate adoption and increments it again.
- **P2-R7** Inside that transaction, before any DDL, the database must verify exactly as version 1. A version 1 database that fails verification is not migrated (`JournalCorruptionError`). Migration never repairs.
- **P2-R8** Each DDL and data statement is executed individually, one `execute()` call per statement; no `executescript()` (C7).
- **P2-R9** Before `COMMIT`, inside the same transaction: `PRAGMA foreign_key_check` returns no rows, and the database verifies exactly against the version 2 reference, including fingerprints. Only then does it commit.
- **P2-R10** Any failure (SQL error, verification failure, disk full, I/O error, injected fault) rolls back the whole transaction. The database then verifies exactly as version 1 with its previous epoch, as observed through a read-only connection that performs no adoption. A process crash at any point during migration has the same result after WAL recovery.
- **P2-R11** Data preservation. Migration changes only the permitted columns listed below (`schema.sql:1-15`); no other table, row, or column may change:
  - **Seven unchanged tables** (every row identical before and after migration, column by column, including `journal_events.event_id`, `seq`, and `created_at`): `transactions`, `proxy_sessions`, `tool_calls`, `journal_events`, `compensation_calls`, `compensation_adjustments`, `operator_resolutions`.
  - **`proxy_leases`** (exactly one row; `id = 1` unchanged): only these six columns may change, in the exact way adoption changes them (`src/rewind/journal/store.py:448-460`):
    - `epoch`: becomes `E + 1` (exact integer)
    - `fence_token`: replaced by a new token (`length(fence_token) >= 32`) differing from the pre-migration token
    - `lock_dev`: lock file device (`os.fstat` device of `<db>.lock`)
    - `lock_ino`: lock file inode (`os.fstat` inode of `<db>.lock`)
    - `holder_pid`: migrating process PID (`os.getpid()`)
    - `acquired_at`: UTC timestamp written by the migrating process
  - **`schema_meta`** (exactly one row; `id = 1` unchanged; UD-8, approved per owner instruction 2026-11-26 (third review), overwrite-only option assumed): only these two columns may change:
    - `schema_version`: `1` → `2`
    - `applied_at`: rewritten to the UTC migration timestamp (no migration history table is added; the 21-object inventory is preserved).
- **P2-R12** Foreign key enforcement: `PRAGMA foreign_keys` cannot change inside a transaction (SQLite documents it as a no-op there). If the version 2 change requires rebuilding a table, the migration connection sets `foreign_keys=OFF` before `BEGIN IMMEDIATE`, relies on P2-R9's `foreign_key_check`, and is closed after the transaction. Normal operation never runs with `foreign_keys=OFF`: the migration command closes its connection after the transaction (P2-R6 step 5), and every later open uses the normal path, which reads back `foreign_keys=1` (C7). For the version 2 change proposed in section 5.1 no table that is a foreign key parent is rebuilt, so foreign keys stay on.
- **P2-R13** Forward-only. There is no downgrade. A Phase 1 build refuses a version 2 database (section 5.5).
- **P2-R14** Mandatory pre-migration backup (UD-7, approved by the owner on 2026-11-26). Before the migration transaction, while holding the lease:
  1. Target name: `<db>.v1-backup-<UTC timestamp YYYYMMDDTHHMMSSZ>-e<E>` in the database's directory, where E is the epoch before the command.
  2. If any file, directory, or symbolic link already exists at the target path, the command exits 2 with `MigrationError` (`category = "migration"`) before writing anything; the existing entry is not read, replaced, or followed, and the database is not changed.
  3. The copy is written to a new temporary file in the same directory, created with `O_CREAT | O_EXCL | O_NOFOLLOW` and mode 0600, using the SQLite online backup API.
  4. The temporary file is flushed to stable storage (`fsync`; `F_FULLFSYNC` on Darwin), then verified through a read-only connection: it must verify exactly against the version 1 reference and its preserved-table and lease content must equal the source's.
  5. It is published with `link(2)` to the target name, which fails if the target appeared meanwhile (an existing file is never replaced); the temporary name is then unlinked and the directory is flushed (`fsync` on the directory descriptor).
  6. Any failure in steps 2–5 aborts the command with exit 2 before the migration transaction starts: operational SQLite/OS failures (`SQLITE_FULL`, `SQLITE_IOERR`, `ENOSPC`, `EIO`, `EROFS`, `EACCES`, `EPERM`) raise `MigrationError` with `category = "operational"`; confirmed SQLite corruption raises `JournalCorruptionError`; target-exists, symlink, verification mismatch, and any other backup failure raise `MigrationError` with `category = "migration"`. The database is not changed. Files this process created in this run are removed; nothing else is touched. A crash during steps 3–5 can leave a temporary file, which the next run reports on stderr and does not delete.
  7. The backup path is printed on success. The backup is never used automatically.

### 4.3 Restart classification (S3)

- **P2-R15** `rewind proxy` performs classification after the journal is opened and adopted and before the upstream process is started and before the new session's transaction row is recorded (in Phase 1 order: after `cli.py:95`, before `cli.py:129` and `session.py:125`; UD-3, approved per owner instruction 2026-11-26 (third review), option (a) assumed).
- **P2-R16** Classification is one fenced write through `Journal.write()`. In that transaction, every `tool_calls` row in `INTENT_RECORDED`, `FORWARDED`, or `CANCEL_REQUESTED` (UD-5, approved by the owner on 2026-11-26) is moved to `IN_DOUBT` with a conditional update, and exactly one event is appended for each moved row: `event_type = 'RESTART_IN_DOUBT'`, `evidence_kind = NULL`, `payload_sha256 = NULL`, next `seq` (UD-4, approved per owner instruction 2026-11-26 (third review); option (a) assumed).
- **P2-R17** Rows in `RESPONSE_OBSERVED` or `IN_DOUBT` are not touched and receive no event.
- **P2-R18** Classification never sends anything to any upstream, never re-sends a stored request, never writes `operator_resolutions` or compensation tables, and never sets `evidence_kind` to `RESPONSE_CONFIRMED` or `EXTERNALLY_RECONCILED`.
- **P2-R19** Idempotent and crash-safe: running it twice changes nothing the second time. A crash during the classification transaction leaves all affected rows as they were (rollback); the next start classifies them. Across any number of crashes, each row receives at most one `RESTART_IN_DOUBT` event.
- **P2-R20** If the classification transaction fails (for example `FencingError`, disk full, corruption), `rewind proxy` exits 2 before starting the upstream. It does not run a session over unclassified orphan rows.
- **P2-R21** The number of rows classified is written to stderr as one `rewind:` diagnostic line. No payloads, arguments, or tokens are logged.

Correctness argument for "every non-terminal row at that point is orphaned": the classifying process holds the exclusive `flock` on `<db>.lock`, verified by inode, and has just installed a new epoch and token. Every Phase 1 and Phase 2 writer must hold that lock and pass the in-transaction fence check (C9). The new session has not created its own transaction yet (P2-R15). Therefore no live writer can own any existing non-terminal row. The upstream *process* of a dead proxy may still be running (risk R5); that is exactly why the row is `IN_DOUBT` and not resolved. This argument does not hold for a program that writes the SQLite file without the lock; that is outside the threat model (`docs/threat-model.md:19`).

### 4.4 Durability configuration (S4)

- **P2-R22** `journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON`, `busy_timeout=5000` remain mandatory with read-back (C7). `synchronous=NORMAL` is not permitted: section 6.3 shows that it breaks the write-ahead guarantee under power loss.
- **P2-R23** On Darwin, `PRAGMA fullfsync=ON` is set and read back as 1 before any transaction; a read-back mismatch refuses the connection (UD-9, approved by the owner on 2026-11-26). With `fullfsync` on, SQLite uses `F_FULLFSYNC` for all sync operations and `checkpoint_fullfsync` is irrelevant (SQLite documentation). On Linux the PRAGMA has no effect and is not required.
- **P2-R24** The schema report gains a `durability` section listing the effective values, the SQLite library version, and whether `--allow-tmpfs` is in effect, with `power_loss_durable: false` when tmpfs is used **[UD-22]**, approved (Add). It never claims durability beyond section 6.

### 4.5 Corruption handling (S5)

- **P2-R25** SQLite exception classification. Applies to every `sqlite3.Error` raised while opening, reading the version, verifying, bootstrapping, adopting, backing up, migrating, or classifying. It does not change the Phase 1 tool-call path (section 2.5). Not every `DatabaseError` is corruption.
  - **Code source.** Python 3.11 and later (the project minimum, `pyproject.toml:10`) set `sqlite_errorcode` (extended result code) and `sqlite_errorname` on exceptions raised from the SQLite library. If `sqlite_errorcode` is a true integer (`isinstance(code, int) and not isinstance(code, bool)`), the primary code is `sqlite_errorcode & 0xFF`. If `sqlite_errorcode` is absent or not an integer (including `None`, `bool`, or strings) and `sqlite_errorname` is a string matching a known SQLite primary name prefix, the primary code is the longest matching primary-name prefix (for example `SQLITE_IOERR_WRITE` → `SQLITE_IOERR`). Otherwise—when `sqlite_errorcode` is absent or not an integer and `sqlite_errorname` is absent or unrecognized (including exceptions raised by the `sqlite3` module itself such as `ProgrammingError`, or constructed in code)—the error is *unclassified*. [OBSERVED on Python 3.13.5: a `sqlite3.OperationalError` constructed in code has neither attribute; assigning only `sqlite_errorcode` leaves `sqlite_errorname` as `None`; a random-bytes file raises `DatabaseError` with code 26, `SQLITE_NOTADB`; a held write lock raises code 5, `SQLITE_BUSY`.]
  - **Categories outside migration** (including `rewind journal migrate` steps 1–2, before backup/migration):

    | Primary code | Category | Raised as | CLI exit & stderr |
    | --- | --- | --- | --- |
    | `SQLITE_CORRUPT` (11), `SQLITE_NOTADB` (26) | Confirmed corruption | `JournalCorruptionError` | Exit 2; `rewind: journal corruption (...)` naming SQLite name; no traceback |
    | `SQLITE_PERM` (3), `SQLITE_BUSY` (5), `SQLITE_LOCKED` (6), `SQLITE_NOMEM` (7), `SQLITE_READONLY` (8), `SQLITE_INTERRUPT` (9), `SQLITE_IOERR` (10), `SQLITE_FULL` (13), `SQLITE_CANTOPEN` (14), `SQLITE_PROTOCOL` (15), `SQLITE_NOLFS` (22) | Operational failure | `JournalOperationalError` | Exit 2; `rewind: journal operational failure (...)` naming SQLite name; no traceback |
    | Any other integer code (e.g. `SQLITE_ERROR` 1, `SQLITE_CONSTRAINT` 19), or unclassified (missing/non-int `sqlite_errorcode` without recognized `sqlite_errorname`) | Unclassified SQLite error | `JournalError` (base class, never `JournalCorruptionError` or `JournalOperationalError`) | Exit 2; `rewind: unclassified SQLite error (...)` naming SQLite name or code when known; never says "corruption"; no traceback |

  - **Structural findings stay corruption.** Mismatches found by REWIND's own verification (inventory, fingerprints, PRAGMA lists, `foreign_key_check` rows, missing `schema_meta` row or table, missing lease row) are `JournalCorruptionError` as in Phase 1 (exit 2). They are detected by inspecting `sqlite_master` and query results, not by interpreting an error code.
  - **Inside migration** (P2-R6 steps 3–4, backup and migration transaction):
    - Confirmed corruption (`SQLITE_CORRUPT`, `SQLITE_NOTADB`) or failure of the version 1 pre-check (P2-R7) → `JournalCorruptionError` (exit 2; stderr names corruption category and SQLite name when applicable).
    - Operational SQLite failure (listed operational codes above) or operational OS failure during backup (`ENOSPC`, `EIO`, `EROFS`, `EACCES`, `EPERM`) → `MigrationError` with `category = "operational"` (exit 2; stderr names `MigrationError`, category `operational`, and SQLite/OS name).
    - Any other or unclassified SQLite error (missing, non-int, or other `sqlite_errorcode`), backup target-exists/symlink/verification mismatch (P2-R14), `foreign_key_check` rows, version 2 verification mismatch, or any non-SQLite exception → `MigrationError` with `category = "migration"` (exit 2; stderr names `MigrationError`, category `migration`, and SQLite name or error detail; never corruption).
    - All migration failures roll back (P2-R10).
  - **Output and safety.** Every category above is caught by the CLI (`RewindError` handler), exits 2, prints one `rewind:` line on stderr naming the category and the SQLite name when known (or `sqlite_errorcode=<code>` if `sqlite_errorname` is absent), and prints no traceback; the original exception is chained (`raise ... from exc`). The database file is not modified by REWIND after the error. (The SQLite library may still roll back a hot WAL during its own recovery; that is not a REWIND write.)
- **P2-R26** **[UD-10]** Approved (`verify` and `proxy`): `PRAGMA quick_check` runs inside the adoption transaction of `rewind proxy` and `rewind journal verify`; any result other than a single `ok` row is `JournalCorruptionError`. Its cost is O(N) in database size and is documented.
- **P2-R27** **[UD-11]** Approved (Yes): if the database file is missing or has zero non-internal objects, and a non-empty `<db>-wal` exists, the journal refuses to bootstrap (`JournalCorruptionError`) instead of creating a new schema next to a WAL that may contain the only copy of committed evidence.
- **P2-R28** No Phase 2 code path deletes, truncates, renames, or recreates an existing database, WAL, or lock file to recover from an error (C5).

## 5. Schema version 2

### 5.1 Changes **[PROPOSED]**

Only the changes required by S1–S3 under the recommended options:

1. `schema_meta.schema_version` CHECK changes from `= 1` to `= 2`.
2. `journal_events.event_type` CHECK gains `'RESTART_IN_DOUBT'`.

No change to `tool_calls` (its state CHECK already contains `IN_DOUBT`). No new tables, indexes, or triggers. The inventory stays 9 tables, 8 triggers, 4 indexes, 21 objects, which keeps the Phase 1 inventory rule (`ARCHITECTURE_DECISIONS.md:142`) and its tests valid.

Under UD-4 (approved per owner instruction 2026-11-26 (third review); option (a) assumed), change 2 adds `'RESTART_IN_DOUBT'` and requires schema version 2. (If option (b) were ever used instead to reuse `TRANSPORT_LOST`, change 2 would disappear, and with zero DDL changes no schema bump or migration would be needed; option (a) keeps restart classification distinct from live transport loss per C4.)

### 5.2 Version storage

The version remains in `schema_meta` (Phase 1 source of truth). `PRAGMA user_version` is not used, because Phase 1 databases have `user_version = 0` and two sources of truth could disagree. Under UD-8 (approved per owner instruction 2026-11-26 (third review); overwrite-only option assumed), only `schema_meta.schema_version` and `schema_meta.applied_at` are updated and no migration history table is added, keeping the inventory at 21 objects.

### 5.3 Fingerprint trap: `ALTER TABLE ... RENAME` quotes the new name

**[OBSERVED]** With SQLite 3.46.1, the documented "create `new_X`, copy, drop `X`, rename `new_X` to `X`" sequence leaves `sqlite_master.sql` as `CREATE TABLE "X" (...)`. The Phase 1 canonicalizer preserves quoted identifiers, so `fingerprint_sql('CREATE TABLE p (id INTEGER)')` differs from `fingerprint_sql('CREATE TABLE "p" (id INTEGER)')` (checked against `src/rewind/journal/canonical.py`). A migration that uses that sequence would fail P2-R9 against a freshly bootstrapped version 2 database.

Required approach for a table that is not the parent of any foreign key (`journal_events`, `schema_meta`), verified on SQLite 3.46.1:

1. `ALTER TABLE journal_events RENAME TO journal_events_v1` (this rewrites the table's own triggers and index to the old name; nothing references `journal_events`, so no other table's DDL changes).
2. Drop the moved triggers and index.
3. `CREATE TABLE journal_events (...)` using the exact version 2 text, so `sqlite_master.sql` is the canonical text.
4. `INSERT INTO journal_events (all columns) SELECT all columns FROM journal_events_v1` (explicit columns; `event_id` copied).
5. `DROP TABLE journal_events_v1`.
6. Recreate the index and triggers from the version 2 text.

**[OBSERVED]** A throwaway prototype of exactly this procedure (kept outside the repository), run with `foreign_keys=ON` on a journal created by the Phase 1 build, on SQLite 3.46.1, produced 21 objects whose canonical fingerprints, `table_info`, and `foreign_key_list` were identical to a freshly built version 2 reference; `PRAGMA foreign_key_check` returned no rows; all `journal_events` rows, including `event_id`, were preserved. Foreign keys can stay on for this version 2 change because neither rebuilt table is a foreign key parent; P2-R12 applies only if a later change needs `foreign_keys=OFF`. This is feasibility evidence, not an acceptance test.

The same approach must not be used on `tool_calls`: since SQLite 3.26.0, renaming a table rewrites foreign key references in other tables unless `legacy_alter_table` is on. Version 2 does not touch `tool_calls`. Any later version that must change a foreign-key parent needs its own reviewed procedure.

The pass condition that catches every variant of this trap: a migrated database passes exactly the same verification as a newly bootstrapped version 2 database (test P2-63).

### 5.4 Interaction with append-only triggers

The copy in step 4 inserts into a new table before its triggers exist; append-only triggers guard only UPDATE and DELETE. The old table's triggers are dropped in step 2 before `DROP TABLE`; in any case the SQLite documentation states that triggers attached to a table are dropped before the implicit `DELETE FROM` of `DROP TABLE` (which happens only when foreign keys are enabled), "so this cannot cause any triggers to fire". The migration never updates or deletes an event row's content.

### 5.5 Backward compatibility

| Build \ database | v1 | v2 | v3+ |
| --- | --- | --- | --- |
| Phase 1 (`8a80384`) | Opens | Refuses with `JournalCorruptionError` ("canonical DDL fingerprint mismatch", because `schema_meta` and `journal_events` DDL differ). Fails closed, but the message says corruption, not "newer version". No data change: verification fails inside `BEGIN IMMEDIATE` before the epoch update, and the transaction rolls back (`store.py:442-467`). | Same as v2 |
| Phase 2 | `rewind proxy`: refuses, migration required (P2-R4). `journal migrate`: migrates (section 4.2). | Opens | `UnsupportedSchemaVersionError`, no modification (P2-R3) |

The Phase 1 message cannot be changed (Phase 1 is frozen). Phase 2 documentation must state that running a Phase 1 build against a migrated journal reports corruption and that this is expected.

## 6. Invariants and failure semantics

### 6.1 Journal invariants (must hold after every commit and after every crash and restart)

Let a *row* be a `tool_calls` row and its *events* the `journal_events` rows with the same `(call_id, tx_id)`.

| ID | Invariant |
| --- | --- |
| I1 | Every row has at least one event; its events have `seq` exactly 1..n with no gap. |
| I2 | Event `seq = 1` is `INTENT_RECORDED`. |
| I3 | The row's state equals the state implied by its highest-`seq` event: `INTENT_RECORDED→INTENT_RECORDED`, `FORWARDED→FORWARDED`, `RESPONSE_OBSERVED→RESPONSE_OBSERVED`, `CANCEL_REQUESTED→CANCEL_REQUESTED`, `TRANSPORT_LOST→IN_DOUBT`, `RESTART_IN_DOUBT→IN_DOUBT`. |
| I4 | Every event sequence is a path in the state machine of section 2.6 plus the restart edge. |
| I5 | `RESPONSE_OBSERVED` events have `evidence_kind = RESPONSE_CONFIRMED` and a 64-character `payload_sha256`. `RESTART_IN_DOUBT` events have `evidence_kind` and `payload_sha256` NULL. |
| I6 | No event is ever updated or deleted (C10). Event content and `event_id` values committed before a crash are identical after restart. |
| I7 | After restart classification commits, no row is in `INTENT_RECORDED`, `FORWARDED`, or `CANCEL_REQUESTED` unless it belongs to the current session's `tx_id`. |
| I8 | A row has at most one `RESTART_IN_DOUBT` event. |
| I9 | `proxy_leases.epoch` never decreases; each successful adoption, migration, or bootstrap increases it by exactly 1 (bootstrap sets 1). A failed open leaves it unchanged. |
| I10 | The schema verifies exactly against the reference for its declared version (C5). |
| I11 | Write-ahead intent: if the upstream received a `tools/call` from REWIND, a row for it with event `INTENT_RECORDED` was committed before the bytes were written (section 2.5, T1 before T2). |
| I12 | No false completion: the client receives an upstream result only if that call's `RESPONSE_OBSERVED` commit (C3) succeeded first. |

I1–I10 are checkable from the database alone; the test plan runs a checker for them after every test that writes. I11 and I12 are checked against the fake upstream's receipt log and the client transcript.

### 6.2 What REWIND does and does not guarantee about execution

Precise statements, with the reasoning. None of these is an exactly-once claim.

1. **At most one forward per accepted request.** For each client `tools/call` the proxy accepts, REWIND writes the request to the upstream at most once. Reason: the only write is `session.py:515`, reached once per accepted request; no Phase 1 code path re-sends; Phase 2 adds none (P2-R18). Scope: this is about REWIND's own action. It says nothing about how many times the upstream executes the operation (an upstream may retry internally) and nothing about a client that re-sends the same intent under a new JSON-RPC id, which is a new request (C12).
2. **No at-least-once delivery.** REWIND never retries. A request lost before T2 (for example, a crash after C1) is never sent; after restart the row is `IN_DOUBT`. Delivery to the upstream is therefore zero or one time per accepted request.
3. **Forwarded implies recorded (I11).** Holds across process crashes on all platforms. Holds across power loss only where the storage stack honors flushes: Linux on an allowed filesystem with honest storage, and macOS only with P2-R23. Under `synchronous=NORMAL` it would not hold across power loss (section 6.3).
4. **Delivered result implies recorded evidence (I12).** The converse is false: `RESPONSE_OBSERVED` does not imply the client received the result (crash between C3 and T6).
5. **Restart produces no false certainty.** After classification, every row is either `RESPONSE_OBSERVED` (supported by a recorded upstream response hash) or `IN_DOUBT`, or belongs to the live session. `IN_DOUBT` may include requests that never reached the upstream (section 3.3).
6. **Exactly-once is not provided.** It would require upstream idempotency, operation lookup, or reconciliation (C1), none of which Phase 2 implements.

### 6.3 `synchronous=FULL` versus `NORMAL` in WAL mode

From the SQLite documentation for `PRAGMA synchronous`:

- WAL with `NORMAL`: the WAL is synced before each checkpoint and the database after each checkpoint, "but no sync operations occur during most transactions". A transaction committed with `NORMAL` survives an application crash but "might roll back following a power loss or system crash". The database stays consistent.
- WAL with `FULL`: "an additional sync operation of the WAL file happens after each transaction commit", which makes transactions durable across power loss. FULL is ACID in WAL mode. `EXTRA` is no different from `FULL` in WAL mode.

Consequence for REWIND: with `NORMAL`, C1 (intent) could be acknowledged, the request forwarded (T2), and then C1 lost in a power failure, leaving an executed side effect with no journal record. That violates I11 and C3. `FULL` is therefore a correctness requirement, not a tuning choice (P2-R22). `FULL` costs one WAL sync per commit; a tool call has three commits (C1, C2, C3).

### 6.4 Platform caveats

- **macOS:** `fsync()` does not guarantee that data reached stable storage; `F_FULLFSYNC` does. SQLite uses `F_FULLFSYNC` only when `PRAGMA fullfsync=ON` (default off). Phase 1 leaves it off (section 2.2). P2-R23 proposes turning it on. The performance cost is unmeasured; Phase 2 must not claim a number until measured. Whether the Python build on each CI runner links a SQLite library that honors the PRAGMA is verified by read-back on the runner, not assumed.
- **Linux:** durability depends on the filesystem and device honoring `fsync`/`fdatasync`. The allowlist (C14) excludes network and overlay filesystems. Mount options that disable barriers or flushes (for example `nobarrier` on older kernels, or virtual disks with unsafe cache modes) void the guarantee; REWIND does not detect them.
- **tmpfs:** allowed only with `--allow-tmpfs`; never durable across reboot (P2-R24).
- **WAL and network filesystems:** WAL needs a shared-memory index (`<db>-shm`); network filesystems are excluded by the allowlist.
- **Files that form the journal:** `<db>`, `<db>-wal`, `<db>-shm`, `<db>.lock` (`docs/operations.md:5-9`). Copying `<db>` without `<db>-wal` while a process has it open or after a crash loses committed transactions. Phase 2 documentation must say so.

### 6.5 Failure semantics by event

| Failure | Required outcome |
| --- | --- |
| Process crash at any point on the tool-call path | After restart and classification: invariants I1–I12 hold; rows per the table in test plan section 4. No re-send. |
| Crash inside any transaction before `COMMIT` | WAL recovery discards the uncommitted transaction; the database equals its state at the previous commit. |
| Torn or truncated WAL tail (partial frame, bad checksum) | SQLite recovery keeps the longest valid prefix of committed transactions (per the SQLite file-format documentation, each WAL frame carries salts and a cumulative checksum, and commit frames record the database size; recovery stops at the first invalid frame). Observable: open succeeds, I1–I10 hold, the visible history is a prefix of the committed history. If the main database file is damaged, `JournalCorruptionError` (P2-R25). |
| Torn page in the main database file | Detected only when read or by `quick_check` (P2-R26). Result: `JournalCorruptionError`, exit 2, no repair. |
| Interrupted migration (crash, ENOSPC, I/O error, SQL error) | Rollback; database verifies as version 1 with the old epoch (P2-R10). |
| Interrupted classification | Rollback; next start classifies (P2-R19). |
| Interrupted bootstrap | No user objects, or the complete newest schema; never partial (C8). |
| Interrupted adoption | Epoch is either the old value or old + 1; token matches epoch row (I9). |
| Disk full or I/O error on a tool-call write | Phase 1 behavior unchanged: error to client, result withheld, `IN_DOUBT` attempted (section 2.5). |
| Second proxy on the same journal | Immediate `LeaseBusyError`, exit 2; the first proxy is unaffected (C9). |
| Lease takeover after the holder dies | The kernel releases the `flock` when the holder exits, including SIGKILL. The next open succeeds immediately, increments the epoch by 1, and classifies orphans. The lock descriptor is not inherited by the upstream child (Python opens descriptors non-inheritable, and `asyncio.create_subprocess_exec` closes other descriptors by default), so an orphaned upstream does not hold the lease; test P2-42 verifies this. |
| Holder alive but hung | The lease stays held; the next open fails with `LeaseBusyError`. There is no lease timeout or forced takeover (unchanged from Phase 1). |
| Power loss | Not testable in CI (test plan section 7). Guaranteed only as stated in section 6.2 item 3. The optional manual harness is test P2-54 (UD-16). |

## 7. Observable changes to Phase 1 behavior

Listed so that none is silent. Each needs approval as part of this specification.

1. `rewind proxy` on an existing journal changes rows left non-terminal by an earlier process to `IN_DOUBT` and appends events (S3).
2. `rewind proxy` refuses a version 1 journal until it is migrated (P2-R4; UD-6, approved per owner instruction 2026-11-26 (third review), option (a) assumed).
3. A new command `rewind journal migrate --db PATH` (P2-R6 to P2-R14; UD-6, approved per owner instruction 2026-11-26 (third review), option (a) assumed).
4. SQLite open/verification/migration errors map to clean `RewindError` subclasses with exit 2 instead of a traceback with exit 1 (P2-R25).
5. On Darwin, commits use `F_FULLFSYNC` (P2-R23; UD-9 approved by the owner on 2026-11-26).
6. Approved by owner instruction 2026-12-05 (recommended option): `quick_check` at open (P2-R26, UD-10), orphan-WAL refusal (P2-R27, UD-11), report `durability` section (P2-R24, UD-22).

Unchanged: protocol behavior, framing, discovery, contracts, filesystem validation, error codes on the wire, the tool-call transaction sequence (section 2.5), the epoch increment on every open, and `journal verify`/`report schema` not classifying rows (UD-3, approved per owner instruction 2026-11-26 (third review), option (a) assumed).

## 8. Error types and exit codes

| Error | Parent | Status | Exit | Stderr category & when |
| --- | --- | --- | --- | --- |
| `UnsupportedSchemaVersionError` | `JournalError` | New in Phase 2 | 2 | Unsupported schema version: declared version newer than supported (P2-R3). |
| `MigrationRequiredError` | `JournalError` | New in Phase 2 | 2 | Migration required: older supported version opened by `rewind proxy` (P2-R4). |
| `MigrationError` | `JournalError` | New in Phase 2 | 2 | Migration failure (`category = "operational"` for operational SQLite/OS errors during backup or migration; `category = "migration"` for target-exists/verification/DDL/other/unclassified/non-SQLite failures inside backup or migration) (P2-R10, P2-R14, P2-R25). |
| `JournalOperationalError` | `JournalError` | New in Phase 2 | 2 | Operational SQLite failure outside migration (`SQLITE_PERM`, `SQLITE_BUSY`, `SQLITE_LOCKED`, `SQLITE_NOMEM`, `SQLITE_READONLY`, `SQLITE_INTERRUPT`, `SQLITE_IOERR`, `SQLITE_FULL`, `SQLITE_CANTOPEN`, `SQLITE_PROTOCOL`, `SQLITE_NOLFS`) (P2-R25). |
| `JournalCorruptionError` | `JournalError` | Existing (Phase 1) | 2 | Confirmed corruption: structural verification failures, v1 pre-check failure in migration, and SQLite errors with `SQLITE_CORRUPT` (11) or `SQLITE_NOTADB` (26) (P2-R25). |
| `JournalError` (base class) | `RewindError` | Existing (Phase 1) | 2 | Unclassified SQLite error outside migration: any other SQLite code, missing `sqlite_errorcode` without recognized `sqlite_errorname`, or non-integer `sqlite_errorcode` without recognized `sqlite_errorname`. Stderr says `unclassified SQLite error` (never `corruption`) (P2-R25). |

All of the errors above are `RewindError` subclasses caught by the CLI (`src/rewind/cli.py:43-45`), exit 2, print a single `rewind:` diagnostic line on stderr naming the category and SQLite name when known, and never emit an unhandled Python traceback. No new JSON-RPC error codes: every Phase 2 failure happens before the upstream starts, when stdout carries no JSON-RPC frame (`docs/operations.md:15`).

## 9. Documentation deliverables of Phase 2

New files only; Phase 1 documents stay as accepted:

- `docs/PHASE_2_ACCEPTANCE.md`: the acceptance record, written from actual CI runs (C15).
- `docs/durability.md`: sections 6.2–6.4 as user-facing text, including the macOS caveat and the file-copy warning.
- `docs/migration.md`: the migration procedure, the backup, the Phase 1 refusal message, and the forward-only rule.
- A Phase 2 traceability table mapping P2-R requirements to P2 tests.

Whether README and CHANGELOG are updated at the end of Phase 2 is the owner's decision at merge time.

## 10. Assumptions requiring explicit approval

- A1. The owner's phase map (`README.md:7`) is authoritative for numbering even though the spec pack does not contain it.
- A2. "Durable journal" means: durable and verifiable journal state across process crashes and restarts, explicit durability configuration, and upgradeable schema. It does not mean a new storage engine, replication, or remote storage.
- A3. SQLite remains the only journal store (C7).
- A4. A single local writer per journal remains the model (C9).
- A5. The Phase 1 tool-call transaction sequence (section 2.5) is kept unchanged.
- A6. Rows from earlier sessions may be relabelled `IN_DOUBT` by appending an event (section 3.3). This changes the current state column of a row, which Phase 1 also does on every transition; event history is append-only.
- A7. Python 3.11+ standard `sqlite3` stays the driver; the SQLite version is whatever each platform's Python links, recorded in CI output.

## 11. Architectural risks

| ID | Risk | Mitigation in this spec |
| --- | --- | --- |
| R1 | Phase 2 scope was not written down in the Phase 1 record. | UD-1 (approved per owner instruction 2026-11-26 (third review); recommended section 3 scope assumed). |
| R2 | macOS power-loss durability is not provided today and may cost throughput when enabled. | P2-R23, UD-9; measure before claiming. |
| R3 | Migration DDL subtleties: rename quoting breaks fingerprints; `foreign_keys` cannot change inside a transaction; the Phase 1 PRAGMA gate requires `foreign_keys=1`. | Section 5.3, P2-R12, test P2-63. |
| R4 | Corrupt pages raise an uncaught exception today (observed). | P2-R25, P2-R26. |
| R5 | The upstream process can outlive a SIGKILLed proxy and complete the side effect after restart. The `IN_DOUBT` label is still correct, but an operator must not assume the call stopped. | Documented; parent-death handling is UD-19. |
| R6 | Power loss cannot be tested in CI; storage may lie about flushes. | Test plan section 7; honest documentation. |
| R7 | Conservative classification adds `IN_DOUBT` rows for requests that never left the process, increasing manual work until Phase 3. | Accepted; section 3.3. |
| R8 | Phase 1 builds report a version 2 journal as corruption, which may alarm operators. | Section 5.5 documentation. |
| R9 | Synchronous SQLite writes on the event loop: with `busy_timeout=5000`, a contended write stalls all protocol traffic for up to 5 s. `fullfsync` makes each commit slower. | Out of scope; recorded. |
| R10 | `quick_check` cost grows with journal size; there is no retention or compaction policy. | UD-10; retention is not in scope. |
| R11 | The proxy's open converts a non-REWIND SQLite file to WAL before refusing it (section 2.2). | UD-20. |
| R12 | P1–P9, P11–P21, D1–D6 remain undefined; some may have covered durability. | UD-18. |

## 12. Decisions

Decisions marked **Approved** are unconditional requirements in this specification and in `docs/PHASE_2_TEST_PLAN.md`:
- **Second review (2026-11-26):** explicitly approved UD-5, UD-7, UD-9, and UD-17.
- **Third review (owner instruction 2026-11-26):** stated prior approval of UD-1, UD-2, UD-3, UD-4, UD-6, UD-7, UD-8, and UD-9 without naming options for UD-1, UD-2, UD-3, UD-4, UD-6, or UD-8, and omitted UD-5 and UD-17. UD-1, UD-2, UD-3, UD-4, UD-6, and UD-8 are recorded as Approved under their recommended options with explicit ambiguity notes to confirm; UD-5 and UD-17 remain Approved from the second review.
- **Fourth review (owner instruction 2026-12-05):** approved UD-10 through UD-16 and UD-18 through UD-22 under the Recommendation column. No row remains Unresolved. UD-18 is approved as "leave unresolved": the undefined P1–P9, P11–P21 and D1–D6 stay undefined unless the original discussion is supplied.

| ID | Decision | Options | Recommendation | Status |
| --- | --- | --- | --- | --- |
| UD-1 | Phase 2 scope (only the name is written). | Approve section 3 / amend / replace. | Approve section 3. | Approved — owner instruction 2026-11-26 (third review). *Note: approval named UD-1 without specifying an option; recommended option ("Approve section 3") is assumed.* |
| UD-2 | Where the Phase 1-excluded "recovery engine" belongs. | Phase 2 classification only / Phase 3 / later. | Phase 2 classification only; any recovery action with Phase 3 or later. | Approved — owner instruction 2026-11-26 (third review). *Note: approval named UD-2 without specifying an option; recommended option ("Phase 2 classification only; any recovery action with Phase 3 or later") is assumed.* |
| UD-3 | When classification runs. | (a) `rewind proxy` start only, separate fenced write; (b) inside adoption for every open, including `verify` and `report schema`. | (a): keeps `verify`/`report` from changing tool-call rows. | Approved — owner instruction 2026-11-26 (third review). *Note: approval named UD-3 without specifying an option; recommended option `(a)` (`rewind proxy` start only, separate fenced write) is assumed.* |
| UD-4 | How classification is recorded. | (a) new event type `RESTART_IN_DOUBT` (needs schema v2); (b) reuse `TRANSPORT_LOST` (no schema change). | (a); event name is a proposal. | Approved — owner instruction 2026-11-26 (third review). *Note: approval named UD-4 without specifying an option; recommended option `(a)` (new event type `RESTART_IN_DOUBT`, schema v2) is assumed.* |
| UD-5 | Classify `CANCEL_REQUESTED` rows. | Yes / leave as is. | Yes (C11). | Approved — owner instruction 2026-11-26 (second review; omitted from third review list, retained). |
| UD-6 | How migration is triggered. | (a) explicit `rewind journal migrate`; proxy refuses v1; (b) automatic during open. | (a). | Approved — owner instruction 2026-11-26 (third review). *Note: approval named UD-6 without specifying an option; recommended option `(a)` (explicit `rewind journal migrate`; proxy refuses v1) is assumed.* |
| UD-7 | Pre-migration backup. | Mandatory / optional flag / none. | Mandatory, fail if target exists. | Approved — owner instruction 2026-11-26 (second review; reaffirmed third review). |
| UD-8 | Migration history. | `applied_at` overwritten only / add history table (22 objects). | Overwrite only; log to stderr. | Approved — owner instruction 2026-11-26 (third review). *Note: approval named UD-8 without specifying an option; recommended option ("Overwrite `applied_at` only; log to stderr; keep 21 objects") is assumed.* |
| UD-9 | `PRAGMA fullfsync=ON` on Darwin. | On / off with documented caveat. | On, with read-back; cost to be measured on both macOS runners and reported, not claimed. | Approved — owner instruction 2026-11-26 (second review; reaffirmed third review). |
| UD-10 | `PRAGMA quick_check` at open. | Every open / `verify` and `proxy` / `verify` only / never. | `verify` and `proxy`. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-11 | Refuse bootstrap when an orphan `<db>-wal` exists. | Yes / no. | Yes. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-12 | Data invariants I1–I10 in `journal verify`. | Enforce (exit 2) / report only / tests only. | Tests in Phase 2; report-only in `verify` if approved. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-13 | Read-only inspection (no epoch increment). | Add / defer. | Defer. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-14 | `transactions.state = 'CLOSED'` is never written. | Write on clean exit / leave. | Leave (no Phase 2 need). | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-15 | Response arriving after `CANCEL_REQUESTED` becomes `IN_DOUBT` and is withheld (section 2.6). | Keep / revisit in Phase 3. | Keep in Phase 2; revisit in Phase 3. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-16 | Power-loss testing requirement. | Manual harness required for acceptance / optional / documentation only. | Optional manual harness; not an acceptance gate. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-17 | CI test that the frozen Phase 1 build refuses a v2 journal. | Required / optional. | Required on Linux. | Approved — owner instruction 2026-11-26 (second review; omitted from third review list, retained). |
| UD-18 | Undefined P1–P9, P11–P21, D1–D6. | Recover from the original discussion / leave unresolved. | Leave unresolved unless the discussion is supplied. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-19 | Upstream survival after proxy SIGKILL (no parent-death signal). | Document / add Linux `PR_SET_PDEATHSIG` (changes process lifecycle). | Document only. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-20 | Proxy switches non-REWIND SQLite files to WAL before verification. | Keep / check before switching. | Keep in Phase 2 (Phase 1 behavior); revisit separately. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-21 | Duplicate suppression by business key. | Not scheduled / assign to a phase. | Not in Phase 2. | Approved — owner instruction 2026-12-05 (recommended option) |
| UD-22 | Report `durability` section and tmpfs flag. | Add / skip. | Add. | Approved — owner instruction 2026-12-05 (recommended option) |

## Appendix A. Requirement-to-test index

This index mirrors section 8 of `docs/PHASE_2_TEST_PLAN.md`, which defines every test listed here. It was added on 2026-11-26 so that every test ID in the plan is referenced from this specification and every test ID referenced here exists in the plan. The two tables must stay identical.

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
