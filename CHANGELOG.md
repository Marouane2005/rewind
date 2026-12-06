# Changelog

## Unreleased

### Phase 2: durable journal (version 0.2.0)

In plain words: the journal can now be upgraded, survives a crash with every unfinished call marked `IN_DOUBT`, says what it can and cannot promise about durability, and fails cleanly on damage. REWIND still makes no exactly-once claim, never re-sends or retries, and resolves nothing.

- **Upgrade.** New journals are schema version 2. `rewind journal migrate --db PATH` upgrades a version 1 journal after writing and verifying a backup. There is no downgrade. See `docs/migration.md`.
- **After a crash.** `rewind proxy` marks calls an earlier process left unfinished as `IN_DOUBT` before the upstream starts and prints how many. See `docs/operations.md`.
- **Durability.** `synchronous=FULL` is mandatory, macOS also sets `fullfsync`, and `rewind report schema` shows the effective settings. Power-loss durability depends on the storage and is not claimed. See `docs/durability.md`.
- **Damage.** SQLite errors and a damaged or foreign file end in one `rewind:` line with exit 2 instead of a traceback. A `-wal` file with content is never bootstrapped over.
- **Docs.** New `docs/durability.md`, `docs/migration.md` and `docs/PHASE_2_ACCEPTANCE.md`. The acceptance record says which results are from the local Linux run and which are from CI, and lists the tests skipped on macOS as skipped.
- **Version.** Package version is 0.2.0 and the package description no longer says phase 1 only.
- **Known gaps.** The optional power-loss harness (P2-54) was not run. Read-only inspection is deferred, so `verify` and `report schema` still raise the epoch. CI result: [run 47568194616](https://github.com/Marouane2005/rewind/actions/runs/47568194616) on `main` at 540d05b passed on all 7 jobs (Linux 3.11, 3.12, 3.13; macOS arm64 and x86_64 on 3.12). 14 Linux-only tests are skipped on macOS. The measured `F_FULLFSYNC` cost is not recorded.

The detail follows.

### Schema version 2

- A new journal is created at schema version 2. Version 2 adds the `RESTART_IN_DOUBT` event type and moves the `schema_meta` version check to 2; the object inventory is unchanged (9 tables, 8 triggers, 4 indexes).
- `rewind journal migrate --db PATH` upgrades a version 1 journal. It writes and verifies a backup next to the journal first (it refuses to run if the backup name already exists), migrates in one transaction, verifies the result as version 2 and prints the backup path. There is no downgrade.
- `rewind proxy` and `rewind journal init` refuse a version 1 journal and name the migrate command. `rewind journal verify` and `rewind report schema` still open one and report `migration_required`.
- A journal that declares a newer schema version than this build supports is refused without being modified.
- A Phase 1 build reports a version 2 journal as a DDL fingerprint mismatch. This is expected.

### Restart classification

- `rewind proxy` now classifies unfinished tool calls at start, in a separate fenced write after adoption and before the upstream starts. Every row left in `INTENT_RECORDED`, `FORWARDED` or `CANCEL_REQUESTED` by a previous lease holder becomes `IN_DOUBT` with one `RESTART_IN_DOUBT` event. It sends nothing upstream, never retries and resolves nothing. A second start changes nothing. A failure exits 2 before the upstream starts. One `rewind: restart classification: N row(s) set to IN_DOUBT` line goes to stderr.
- `rewind journal verify` lists violated data invariants (I1 to I5, I8) after the report. It is report-only and does not change the exit code. `verify`, `report schema` and `journal init` never classify.

### Durability and corruption

- Every SQLite error while opening, verifying or adopting a journal is classified: corruption (`SQLITE_CORRUPT`, `SQLITE_NOTADB`), operational (busy, full, I/O, permission and similar), or unclassified. The CLI prints one `rewind:` line naming the category and the SQLite error and exits 2. Damaged pages used to end in a traceback and exit 1. The database file is not modified.
- `rewind journal verify` and `rewind proxy` run `PRAGMA quick_check` inside the adoption transaction. Anything other than a single `ok` row is corruption.
- A missing or empty database next to a non-empty `<db>-wal` is no longer bootstrapped over. The check runs before SQLite can delete the WAL.
- On macOS the connection sets `PRAGMA fullfsync=ON` and refuses to open if it does not read back as 1. Linux is unchanged.
- `rewind report schema` has a `durability` section: effective PRAGMA values, the SQLite version, tmpfs status, and `power_loss_durable` (`false` on tmpfs, `null` elsewhere).
- The not-a-database message changed from `database file is not a readable SQLite database` to `journal corruption (SQLITE_NOTADB): file is not a database`.

### Fixed

- Opening a journal in an unwritable directory, or any other OS or SQLite failure while taking the lock or connecting, raised a raw traceback. It is now a `JournalError`, so the CLI prints one `rewind:` line and exits 2.
- `rewind proxy` crashed with `ValueError` when stdin or stdout was a regular file (`> replies.jsonl`), after the upstream had already started, and left that process unreaped. Regular files are now supported and the upstream is always terminated.
- `rewind COMMAND --help` printed a usage error and exited 2. It now prints help and exits 0.
- JSON logic rejected every nested array, so the documented `missing_some` operator and rules such as `{"in": [{"var": "input.currency"}, ["EUR", "USD"]]}` could not load. Arrays inside operator arguments are now literals whose elements are evaluated.
- JSON logic `all` over an empty list returned `true`. It now returns `false`, as in JsonLogic, so a rule cannot pass vacuously.
- Frames containing `NaN` or `Infinity` were accepted and re-encoded as invalid JSON. They are now parse errors, and the encoder refuses non-finite numbers.

### Added

- `examples/echo_server.py`, a stdlib-only MCP server matching `examples/contracts/echo.yaml`, and `examples/demo_client.py`, which drives the proxy in front of it and prints the journal.
- Tests for the CLI, journal open failures, journal outcomes of completed, failed, cancelled, and lost calls, the full JSON logic subset, contract cross-checks, business keys, redaction paths, and JSON-RPC classification.
- `mypy --strict` over `src/`, wider ruff rules, Python 3.11 and 3.13 CI jobs, and a CI job that builds the wheel and runs the installed CLI.

### Changed

- Package metadata uses the SPDX `license = "Apache-2.0"` form. The license is unchanged.
- CI runs on every push and pull request.

### Phase 1 hardening (merged in `8a80384`)

- Journal state changes are one fenced transaction: `BEGIN IMMEDIATE`, the epoch check, a conditional update, and the event insert. A mismatched state appends no event and raises `StateTransitionError`.
- `RESPONSE_OBSERVED` is recorded only after `FORWARDED` commits for that call. A failed evidence write is not reported as completion; the client gets `-32603` / `EVIDENCE_NOT_RECORDED`, and the row stays non-terminal when the follow-up `IN_DOUBT` write commits.
- Darwin `statfs` layout is cited to XNU `bsd/sys/mount.h` tag `xnu-11215.81.4`. CI runs `ubuntu-latest` (x86_64), `macos-15` (arm64), and `macos-15-intel` (x86_64).
- P1–P9, P11–P21, and D1–D6 are UNRESOLVED / SPECIFICATION DETAIL MISSING.
- Intel `fstatfs` is bound as `fstatfs$INODE64` (or `fstatfs64` when that is the exported 64-bit entry). The plain symbol is the legacy 32-bit-inode struct. arm64 keeps plain `fstatfs`, which is the only 64-bit form there.
- A failed `RESPONSE_OBSERVED` write whose `IN_DOUBT` follow-up also fails leaves the row `FORWARDED`, returns `-32603` / `EVIDENCE_NOT_RECORDED`, and does not forward the upstream result. A rewritten `CHECK` clause fails schema verification.
- Downstream oversized input while a tool call is pending returns `-32600` and then `-32014`, and the journal row stays `IN_DOUBT`. A live Linux overmount is selected by the directory fd's mount id. An upstream that ignores `SIGTERM` is reaped with `SIGKILL` after one second.

Phase names from here:

| Phase | Name |
| --- | --- |
| 0 | Research |
| 1 | MCP proxy |
| 2 | Durable journal |
| 3 | Reconciliation |
| 4 | Deterministic chaos benchmark |
| 5 | Verified compensation |
| 6 | Release |

Phase 2 is implemented in this release. Phases 3 to 6 are not started.

## 0.1.0 — cb2535b

Phase 1 MCP proxy: stdio proxy pinned to MCP `2025-11-25`, Linux and macOS filesystem checks, and the local SQLite journal used by that proxy. No exactly-once claim. No recovery, retry, reconciliation, or compensation execution.
