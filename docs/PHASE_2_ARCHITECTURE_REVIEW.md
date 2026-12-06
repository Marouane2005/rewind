# REWIND Phase 2 — Architecture Review and Implementation Sequence (Approved)

Status: APPROVED. All decisions UD-1 through UD-22 are approved in `docs/PHASE_2_SPEC.md` section 12 (UD-10 to UD-16 and UD-18 to UD-22 by owner instruction 2026-12-05, under the Recommendation column).
Baseline: `main` at `8a803843663e7c8c24c60e6bc6298df504710789` (accepted Phase 1).
Details: `docs/PHASE_2_SPEC.md` (requirements, invariants, decisions) and `docs/PHASE_2_TEST_PLAN.md` (tests). If this document disagrees with the spec, the spec wins.

## 1. Summary

- **What Phase 1 provides:** a WAL journal with `synchronous=FULL`, read-back PRAGMAs, atomic bootstrap, exact schema verification, `flock` plus epoch fencing checked inside every `BEGIN IMMEDIATE` write, and atomic state transitions (`src/rewind/journal/store.py`).
- **What Phase 1 leaves open:** rows left non-terminal by a crash are never classified; there is no migration path; macOS commits are not flushed past the drive cache; page-level corruption surfaces as an uncaught `sqlite3.DatabaseError` with exit 1.
- **Phase 2 delivers:** a schema version gate and one atomic, backed-up, verified migration (v1 to v2); restart classification of orphaned rows to `IN_DOUBT` with an append-only `RESTART_IN_DOUBT` event; explicit durability settings including macOS `fullfsync`; clean corruption handling; tests that kill real processes at named points.
- **Product rule:** REWIND makes no exactly-once claim. An uncertain side effect stays `IN_DOUBT`. Phase 2 never re-sends, never retries, and never resolves an `IN_DOUBT` row. Resolution is Phase 3.

## 2. Approved decisions

| Decision | Approved outcome | Spec |
| --- | --- | --- |
| UD-1, UD-2 | Scope is spec section 3. Phase 2 classifies only; any recovery action is Phase 3 or later. | 3, 4.3 |
| UD-3 | Classification runs at `rewind proxy` start only, as a separate fenced write after adoption and before the upstream starts. `journal verify` and `report schema` never change tool-call rows. | P2-R15, P2-R16 |
| UD-4 | New event type `RESTART_IN_DOUBT`, which requires schema v2. | 5.1 |
| UD-5 | `CANCEL_REQUESTED` rows are classified together with `INTENT_RECORDED` and `FORWARDED`. | P2-R16 |
| UD-6 | Migration is the explicit command `rewind journal migrate`. `rewind proxy` refuses v1 with `MigrationRequiredError`. | P2-R4, P2-R6 |
| UD-7 | Pre-migration backup is mandatory and fails if the target exists. | P2-R14 |
| UD-8 | Migration overwrites `schema_meta.applied_at` only, logs to stderr, adds no history table. Inventory stays 21 objects. | 5.2 |
| UD-9 | Darwin sets `PRAGMA fullfsync=ON` with read-back; the cost is measured on both macOS runners and reported, not claimed. | P2-R23 |
| UD-10 | `PRAGMA quick_check` at `verify` and `proxy` open. | P2-R26 |
| UD-11 | Refuse to bootstrap beside a non-empty orphan `<db>-wal`. | P2-R27 |
| UD-12 | Invariants I1 to I12 are checked by the test suite. `journal verify` reports the six that one journal shows by itself (I1 to I5 and I8) without enforcing them. | 6.1 |
| UD-13 | Defer read-only inspection: every open still increments the epoch. | 4.1 |
| UD-14, UD-15 | `transactions.state = 'CLOSED'` stays unwritten. The post-`CANCEL_REQUESTED` response handling is kept and revisited in Phase 3. | 2.6 |
| UD-16 | The power-loss harness (P2-54) is optional and not an acceptance gate. | 6.5 |
| UD-17 | CI proves the frozen Phase 1 build refuses a v2 journal (required on Linux). | P2-69 |
| UD-18 | Undefined P1 to P9, P11 to P21, D1 to D6 stay unresolved. | 11 |
| UD-19 | Upstream survival after a proxy SIGKILL is documented only; no parent-death signal. | R5 |
| UD-20, UD-21 | Phase 1 WAL switching is kept; duplicate suppression by business key is not in Phase 2. | 2.2 |
| UD-22 | The schema report gains a `durability` section and a tmpfs flag. | P2-R24 |

## 3. Key architectural decisions

| # | Decision | Reason |
| --- | --- | --- |
| K1 | Restart handling only classifies. It never re-sends and never resolves. | Preserve ambiguity for reconciliation (`docs/design-baseline/PHASE_0.3_BASELINE.md:48-49`); no automatic retry (`ARCHITECTURE_DECISIONS.md:195`). |
| K2 | Classification is one fenced write through `Journal.write()`, after adoption and before the upstream starts. | The `flock` and the new epoch prove no live writer owns those rows; no new call can be mixed in. |
| K3 | Schema v2 is two CHECK changes: `schema_version = 2` and the event type `RESTART_IN_DOUBT`. | Keeps restart distinct from a live transport loss without adding objects or touching `tool_calls`. |
| K4 | Migration runs under the lease in one transaction, verifies v1 exactly before and v2 exactly after, after a published backup. | No silent upgrade of an evidence store; never repair (`ARCHITECTURE_DECISIONS.md:141`). |
| K5 | Rebuild a changed table by renaming the old one away and creating the new one from canonical text. Never rename a new table into place. Never rename an FK parent. | `ALTER TABLE ... RENAME` writes a quoted name that breaks the fingerprint check (spec 5.3). |
| K6 | `synchronous=FULL` stays mandatory; Darwin adds `fullfsync` with read-back. | `NORMAL` can lose a committed intent on power loss after forwarding. |
| K7 | Every SQLite error during open becomes a clean `RewindError` subclass with exit 2 and no traceback (spec P2-R25). | Phase 1 traceback and exit 1 reproduced; evidence must never be silently discarded. |
| K8 | Crash tests use a test-side launcher that sends `SIGKILL` to the real process at named points. | Real process death with production code unchanged. |
| K9 | Guarantees: at most one forward per accepted request; forwarded implies intent recorded; delivered result implies evidence recorded. No exactly-once. | Spec section 6.2. |

## 4. Implementation sequence

The job is built in five phases on branch `phase-2`. Each phase ends with pytest, ruff check, ruff format --check and mypy green, small conventional commits, and a hand-off note.

| Phase | Content | Decisions | Tests (see hand-off for the full map) |
| --- | --- | --- | --- |
| 1 | **Baseline tests.** Docs housekeeping, then characterization tests that lock the Phase 1 behaviour Phase 2 must keep (fencing, append-only triggers, state machine, v1 inventory, existing exit codes, PRAGMA read-backs, journal file set). No change under `src/`. | UD-1, UD-18 | P2-07 (partial) and the Phase 1 guards |
| 2 | **Schema v2, version gate, migration.** Frozen `schema_v1.sql` plus v2 `schema.sql`; version-dispatching verification; `UnsupportedSchemaVersionError`, `MigrationRequiredError`; bootstrap at v2; explicit `rewind journal migrate` with mandatory backup; proxy refusal of v1; the fingerprint quoting trap of spec 5.3 (P2-63 guard); frozen-Phase-1 refusal CI test (UD-17). | UD-4, UD-6, UD-7, UD-8, UD-17 | P2-01, P2-02, P2-36, P2-41, P2-45, P2-60 to P2-75 |
| 3 | **Durability and corruption.** `synchronous=FULL` read-back; `fullfsync` on Darwin with read-back (UD-9); `quick_check` (UD-10); orphan-WAL guard (UD-11); every corruption, "not a database" or damaged-page error becomes `JournalCorruptionError` with exit 2 and no traceback; report `durability` section (UD-22). | UD-9, UD-10, UD-11, UD-22 | P2-05, P2-06, P2-30 to P2-35, P2-50 to P2-53 |
| 4 | **Restart classification at `rewind proxy` start only.** Fenced write, `RESTART_IN_DOUBT`, `IN_DOUBT` only, stderr count; invariants I1 to I12 asserted in tests and reported (not enforced) by `journal verify` (UD-12). | UD-3, UD-4, UD-5, UD-12 | P2-03, P2-04, P2-10 to P2-22, P2-37, P2-40, P2-42 to P2-44, P2-46 |
| 5 | **Docs and acceptance record.** `docs/durability.md`, `docs/migration.md`, `docs/PHASE_2_ACCEPTANCE.md` with traceability from actual runs, README, CHANGELOG, operations, schema, architecture, platform and threat-model updates, version 0.2.0. | UD-16 | P2-50 (substitute tracer), P2-54 report (not run) |

```text
1 ──► 2 ──► 3 ──► 4 ──► 5
```

All five phases are built on branch `phase-2`. Section 8 records how the result differs from this plan.

Phases 3 and 4 are independent of each other apart from the event type delivered in phase 2, but they are built in this order so every corruption path is clean before classification writes to the journal.

## 5. Constraints carried from Phase 1

- **Fenced write path.** Every new write (classification, migration, version update) goes through `BEGIN IMMEDIATE` with the in-transaction fence check (`ARCHITECTURE_DECISIONS.md:149-150`). Migration is the establishment write for its open, as adoption is today.
- **PRAGMA gate.** `_configure_pragmas` refuses `foreign_keys != 1`. The v2 rebuild touches only `journal_events` and `schema_meta`, neither an FK parent, so it runs with foreign keys on (spec 5.3). P2-63 and P2-71 must confirm this.
- **Exact verification.** The canonical DDL fingerprint rule stays as is. Migration must produce DDL text that matches the v2 reference; the canonicalizer is not changed.
- **Inventory.** 21 objects remains true for v2 (UD-8: no history table).
- **Startup order.** The journal opens before the upstream starts (`src/rewind/cli.py`); classification fits between them without reordering anything else.
- **Platform guards.** macOS cannot be run in this environment. Darwin-only code paths and tests are guarded by platform checks; shared code never assumes Linux-only behaviour.
- **Phase 1 compatibility.** A Phase 1 build opening a v2 journal reports corruption (spec 5.5). This is expected and documented.

## 6. Top risks

1. Migration DDL can silently break exact verification (rename quoting, FK rewrites); P2-63 is the guard.
2. macOS power-loss durability is absent today; enabling `fullfsync` has an unmeasured cost (UD-9).
3. Corrupt pages crash the CLI with a traceback today; phase 3 removes this.
4. An upstream process can outlive a killed proxy and finish the side effect after restart; `IN_DOUBT` stays correct, and the documentation must tell operators not to assume the call stopped (UD-19).
5. Power loss and hardware flush honesty cannot be tested in CI; the documentation says so.
6. Synchronous journal writes on the event loop can stall the proxy for up to `busy_timeout` (5 s); `fullfsync` adds latency per commit. Out of scope, recorded.
7. `quick_check` cost grows with journal size and there is no retention policy (UD-10).

## 7. Observations on Phase 1 documents (not changed)

Phase 1 documents are frozen. Two statements are out of date after the merge and may merit a separate owner-approved correction: `docs/PHASE_1_ACCEPTANCE.md:3` ("Merge of this branch is still pending.") and `CHANGELOG.md:5` ("This branch is not merged yet."). `docs/commercialization-roadmap.md:5` calls the Phase 1 journal durable without the macOS qualification in spec section 2.8.

## 8. What was built, and where it differs from this plan

This section is written from the finished branch. Where it disagrees with an earlier section of this review, this section is correct. The spec still wins over both.

Built as planned:

- Schema v2 (two CHECK changes, 21 objects), the version gate with `UnsupportedSchemaVersionError` and `MigrationRequiredError`, bootstrap at v2, `rewind journal migrate` with the mandatory backup (`journal/migrate.py`, `journal/backup.py`), the frozen v1 reference (`journal/schema_v1.sql`), and the frozen-Phase-1 refusal test (P2-69).
- `synchronous=FULL` read-back, Darwin `fullfsync` with read-back, `quick_check` at `verify` and `proxy`, the orphan-WAL refusal, the SQLite error mapping (`journal/sqlerrors.py`) and the report `durability` section.
- `Journal.classify_orphans()` in `journal/store.py`, called from `rewind proxy` after adoption and before the upstream starts. It prints one `rewind: restart classification: N row(s) set to IN_DOUBT` line. The exact wording of that line is an implementation choice. The spec fixes only that there is one `rewind:` line.
- Crash tests with a real `SIGKILL` at named points (CP1 to CP8, CP7 being the clean completion), driven by a test-side launcher. There are no production hooks.

Differences:

1. **`journal verify` reports I1 to I5 and I8 only** (`journal/invariants.py`). I6 and I9 need an earlier observation, I7 holds only right after a classification, and I10 is the structural verification that already refuses the open. The test-side checker covers I1 to I12.
2. **The H6 tracer is `LD_PRELOAD`, not `strace`** (P2-50), because `strace` was not installed. It shows call order only. P2-68's backup flush order is checked by logging at function level.
3. **Two Phase 1 assertions changed** in `tests/integration/test_schema.py` (a new journal is version 2, P2-R5). The rest of the Phase 1 suite passes unmodified. Details are in `docs/PHASE_2_ACCEPTANCE.md` note 1.
4. **P2-54 was not built or run** (UD-16, optional).
5. **`rewind report schema` still prints `phase: 1`.** Changing it is an observable change that spec section 7 does not list.
6. **macOS and Python 3.11/3.13 had not been seen when this review was written.** All local runs were Linux, Python 3.12. Afterwards CI run 47568194616 on `main` at 540d05b passed on all 7 jobs: Linux 3.11, 3.12 and 3.13, and macOS arm64 and x86_64 on 3.12 (14 Linux-only tests are skipped on macOS). See `docs/PHASE_2_ACCEPTANCE.md` note 8.
7. **The version is 0.2.0** and the package description names the durable journal.
