# Traceability

The written design is `docs/design-baseline/`, as merged in `cb2535b`. The phase 1 hardening was merged in `8a80384`. Phase 2, Phase 3, Phase 4 and Phase 5 requirements and their tests are in the last sections of this page.

Only P10, P22, and D7–D13 have acceptance bullets there. P1–P9, P11–P21, and D1–D6 are UNRESOLVED / SPECIFICATION DETAIL MISSING. This matrix does not invent definitions for them.

| Id | Status | Test and assertion |
| --- | --- | --- |
| P1 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P2 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P3 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P4 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P5 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P6 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P7 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P8 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P9 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P10 | Direct | `PHASE_1_SCOPE_AND_ACCEPTANCE.md` lines 47–61. Exact limit and one extra byte: `test_p10_exact_crlf_and_one_byte`, `test_exact_limit_is_accepted_and_one_extra_byte_is_rejected`. UTF-8 bytes, LF and CRLF, a frame above 128 KiB, same-chunk order, upstream id 10 delivered and id 11 `-32013`, trailing data ignored, flush, and reap: `test_p10_utf8_and_large_frame_and_same_chunk`, `test_p10_upstream_oversized_preserves_completed_id`. Downstream oversized frame while a `tools/call` is still pending: `test_p10_downstream_oversize_while_tool_call_is_pending` asserts `-32600` with a null id, then `-32014` for id 7, exit 1, a reaped process, and a journal row `IN_DOUBT` with `TRANSPORT_LOST` and no `RESPONSE_CONFIRMED`. |
| P11 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P12 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P13 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P14 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P15 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P16 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P17 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P18 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P19 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P20 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P21 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| P22 | Direct | `PHASE_1_SCOPE_AND_ACCEPTANCE.md` lines 63–65. `test_p22_shutdown_paths` asserts clean downstream EOF exits 0, an idle upstream exit writes no JSON-RPC error and exits 1, a pending upstream exit emits `-32014`, grace expiry emits `-32014`, a partial frame emits `-32600` and exits 1, and the process is reaped. `test_p22_sigterm_then_sigkill` uses an upstream that records `SIGTERM` and does not exit. The proxy then sends `SIGKILL`. The wait is the one second in `cli.py` `_terminate`, not `--shutdown-grace-ms`. The proxy exit code is 0 because the client EOF had no pending call, and the proxy does not return until the child has been reaped. |
| D1 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| D2 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| D3 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| D4 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| D5 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| D6 | UNRESOLVED / SPECIFICATION DETAIL MISSING | No written source defines this id. The missing evidence is the original prior design discussion. It is not in this repository, and this matrix does not invent a meaning. |
| D7 | Direct | `test_d7_schema_integrity` raises `JournalCorruptionError` for a missing metadata table, lease table, operational table, trigger, changed partial index, and rewritten trigger. `test_d7_altered_check_default_unique_and_fk` does the same for a changed default, removed UNIQUE, and removed foreign key. `test_d7_changed_check_is_rejected` does the same for a rewritten `CHECK` clause. |
| D8 | Direct | `test_d8_compensation_adjustments` asserts adjustment invariants, snapshot immutability including set-to-same, append-only deletes, and effective totals `(50, 50)` while the snapshot stays `(100, 40)`. `test_compensation_terminal_rules` asserts failed compensation without evidence is rejected, partial non-monetary compensation is rejected, and `COMPENSATION_IN_DOUBT` is not terminal. |
| D9 | Direct | `test_d9_atomic_bootstrap` raises `InjectedDDLFailure` and asserts zero user objects remain. `test_schema_splits_trigger_bodies_and_has_no_pragma` asserts no `PRAGMA` in `schema.sql`, 21 statements, 8 triggers, and that the adjustment trigger is one complete statement. |
| D10 | Direct | `test_d10_composite_parent_fk` asserts a same-transaction parent insert succeeds and both a cross-transaction parent and a self-parent raise `IntegrityError`. |
| D11 | Direct on Linux | `PHASE_1_SCOPE_AND_ACCEPTANCE.md` lines 83–85. `test_d11_hidden_descendant_uses_descriptor_mount_id` keeps the synthetic case: mount id 55 is `nfs` and is rejected, while id 41 stays `ext4`. `test_d11_live_overmount_rejects_hidden_descendant` runs `unshare -Urm`, bind-mounts a directory, hides that mount and a nested bind under tmpfs, and asserts the open fd's mount id is the covering tmpfs, which `validate_linux` rejects. The hidden mounts remain in mountinfo with different ids. The test skips only when `unshare` is missing or the namespace is not permitted, and that skip is not a pass. Linux CI sets `REWIND_REQUIRE_LIVE_OVERMOUNT=1`, which turns that skip into a failure. It is not Direct on a host where it skipped. |
| D12 | Direct on Linux | `test_d12_opath_execute_only_directory` asserts `os.listdir` raises `PermissionError` on mode `0111`, `O_PATH` returns a positive mount id, and the descriptor count is unchanged. `test_missing_o_path_fails_closed` asserts `UnsupportedPlatformError` when `O_PATH` is absent. Linux only; both tests are skipped on Darwin. |
| D13 | Direct | `test_d13_layout_matches_required_abi` asserts size 2168, the documented offsets, and the field types and array lengths from `__DARWIN_STRUCT_STATFS64`. `test_d13_fixed_buffers_require_nul_and_utf8` asserts NUL and UTF-8 failures. `test_d13_fstatfs_errno_and_fd_closure` asserts errno 5 and descriptor closure. `test_fstatfs_symbol_is_selected_per_architecture` asserts `fstatfs` on arm64 and `fstatfs$INODE64` then `fstatfs64` on x86_64, and that the plain x86_64 symbol is not used. `test_d13_live_fstatfs_records_machine` calls live `fstatfs` and checks `platform.machine()`; it runs only on Darwin. `f_flags` is not an allowlist input. |

Direct means the written bullets for that id are asserted by the tests named above. A green suite does not turn an unresolved id into a pass, and a skipped live test is not Direct on that host.

## Ids with no written definition

Searched: every commit reachable from this repository, `docs/design-baseline/*`, and the text of pull requests 1 and 2.

`FILE_INVENTORY.md` lines 5 and 13 say this folder contains "reconstructed written specifications" and does not contain "a verified original test suite". `PHASE_1_SCOPE_AND_ACCEPTANCE.md` line 43 says: "The prior discussion referenced protocol tests P1–P22 and design tests D1–D13. The implementation must inspect the actual repository and existing test files, map every existing test identifier to its actual assertion, and identify missing or ambiguous identifiers. Do not invent test definitions or claim a test exists when it does not."

The only ids that document gives acceptance bullets for are P10, P22, and D7–D13. Pull requests 1 and 2 repeat that P1–P9, P11–P21, and D1–D6 are not defined. No commit adds a per-id definition for them.

P1, P2, P3, P4, P5, P6, P7, P8, P9, P11, P12, P13, P14, P15, P16, P17, P18, P19, P20, P21, D1, D2, D3, D4, D5, and D6 are therefore UNRESOLVED / SPECIFICATION DETAIL MISSING. The missing evidence is the original prior design discussion. It is not in any file in this repository. No acceptance condition is assigned to those ids here.

## Requirements that are tested and have no P or D id

These are requirements from the architecture notes. They are not definitions of the missing ids.

| Requirement | Test |
| --- | --- |
| The proxy does not synthesize `notifications/initialized` | `test_handshake_discovery_and_reserved_ids` |
| A client id under `__rewind_int_` is rejected | `test_handshake_discovery_and_reserved_ids` |
| Discovery is single-flight, and five invalidations inside the window open the storm breaker | `test_single_flight_generation_and_storm` |
| Opening an existing journal checks the fence token and increments the epoch | `test_epoch_fence_and_lock` |
| A conditional tool-call transition and its event commit together, or neither does | `tests/integration/test_state_transitions.py` |
| A failed evidence write does not forward the upstream result | `test_response_write_failure_is_not_completion`, `test_both_evidence_writes_fail_closed` |
| A completed call records `INTENT_RECORDED`, `FORWARDED`, then `RESPONSE_OBSERVED` with `RESPONSE_CONFIRMED`; an upstream JSON-RPC error is also an observed outcome | `test_successful_call_records_intent_forward_and_response`, `test_upstream_error_is_an_observed_outcome` |
| A call whose upstream exits, whose upstream write fails, or whose reply misses the shutdown grace is left `IN_DOUBT` with `TRANSPORT_LOST` | `test_upstream_exit_with_pending_call_leaves_in_doubt`, `test_upstream_write_failure_leaves_in_doubt_without_forwarding`, `test_grace_expiry_after_client_eof_leaves_in_doubt` |
| Cancellation is forwarded and recorded as `CANCEL_REQUESTED`; a later reply is not recorded as a completion | `test_cancellation_is_forwarded_and_recorded` |
| Contract, parameter, and undeclared-tool rejections reach neither the upstream nor the journal | `test_rejections_never_reach_the_upstream_or_journal`, `test_contract_tool_missing_from_discovery_is_undeclared` |
| Opening a journal fails with `JournalError`, never a raw OS error, and never rebuilds a damaged or foreign database | `tests/integration/test_journal_open.py` |
| The proxy accepts regular files on stdin and stdout and always reaps the upstream | `tests/subprocess/test_cli_stdio.py` |

## Phase 2 requirements to tests

Source: `docs/PHASE_2_SPEC.md` (requirements P2-R1 to P2-R28) and `docs/PHASE_2_TEST_PLAN.md` (tests P2-01 to P2-84). The columns come from the test plan's traceability table and from the test names and docstrings in the tree. Results per test, and what ran only on Linux (skipped on the macOS CI jobs), are in [PHASE_2_ACCEPTANCE.md](PHASE_2_ACCEPTANCE.md). The `P2-` ids here are Phase 2 test ids. They are unrelated to the Phase 1 ids P1 to P22 above, and the unresolved Phase 1 ids stay unresolved (UD-18).

| Requirement | Summary | Tests | Test files |
| --- | --- | --- | --- |
| P2-R1 | Read the declared schema version before full verification | P2-36, P2-62 | `integration/test_schema_tamper.py`<br>`integration/test_schema_version_gate.py` |
| P2-R2 | One frozen reference DDL per supported version | P2-02, P2-36, P2-63, P2-75 | `integration/test_schema_version_gate.py`<br>`integration/test_schema_tamper.py`<br>`integration/test_migration.py` |
| P2-R3 | Newer version raises `UnsupportedSchemaVersionError` | P2-62 | `integration/test_schema_version_gate.py` |
| P2-R4 | Version 1 is refused by `rewind proxy` (`MigrationRequiredError`) | P2-61, P2-65, P2-75 | `integration/test_schema_version_gate.py`<br>`integration/test_migration_faults.py` |
| P2-R5 | A new journal is created directly at version 2 | P2-01, P2-20 | `integration/test_schema_version_gate.py`<br>`integration/test_crash_adoption_bootstrap.py` |
| P2-R6 | Migration runs under the lease in one transaction (`rewind journal migrate`) | P2-45, P2-60, P2-70 | `integration/test_migration.py` |
| P2-R7 | Version 1 must verify exactly before any DDL | P2-67 | `integration/test_schema_tamper.py` |
| P2-R8 | One statement per `execute()`, no `executescript()` | P2-64, P2-72 | `integration/test_migration_faults.py`<br>`unit/test_sqlerrors.py` |
| P2-R9 | `foreign_key_check` and exact version 2 verification before `COMMIT` | P2-60, P2-63, P2-64, P2-72 | `integration/test_migration.py`<br>`integration/test_migration_faults.py`<br>`unit/test_sqlerrors.py` |
| P2-R10 | Any failure rolls back to a verified version 1 journal | P2-64, P2-65, P2-66, P2-72, P2-73 | `integration/test_migration_faults.py`<br>`integration/test_migration_disk_full.py`<br>`unit/test_sqlerrors.py` |
| P2-R11 | Only the permitted columns change | P2-45, P2-60 | `integration/test_migration.py` |
| P2-R12 | Foreign keys stay enforced | P2-71 | `integration/test_migration.py` |
| P2-R13 | Forward-only, no downgrade | P2-69, P2-70 | `integration/test_frozen_phase1.py`<br>`integration/test_migration.py` |
| P2-R14 | Mandatory verified backup, never replaces an existing name | P2-60, P2-65, P2-68, P2-74 | `integration/test_migration.py`<br>`integration/test_migration_faults.py`<br>`integration/test_migration_disk_full.py`<br>`unit/test_sqlerrors.py` |
| P2-R15, P2-R16 | Classification at proxy start, one fenced write, three states to `IN_DOUBT` with `RESTART_IN_DOUBT` | P2-10, P2-11, P2-12, P2-13, P2-14, P2-15, P2-16, P2-42 | `subprocess/test_crash_recovery.py`<br>`integration/test_restart_classification.py`<br>`subprocess/test_crash_classification.py` |
| P2-R17 | `RESPONSE_OBSERVED` and `IN_DOUBT` rows untouched | P2-04, P2-15 | `integration/test_restart_classification.py`<br>`integration/test_restart_cli.py`<br>`subprocess/test_crash_recovery.py` |
| P2-R18 | No resend, retry or resolution | P2-21 | `integration/test_restart_cli.py` |
| P2-R19 | Idempotent and crash-safe | P2-17, P2-18 | `integration/test_restart_classification.py`<br>`subprocess/test_crash_classification.py` |
| P2-R20 | A failed classification exits 2 before the upstream starts | P2-43, P2-44, P2-46 | `integration/test_restart_classification.py`<br>`integration/test_restart_cli.py` |
| P2-R21 | One stderr line with the row count | P2-04, P2-18 | `integration/test_restart_classification.py`<br>`integration/test_restart_cli.py`<br>`subprocess/test_crash_classification.py` |
| P2-R22 | `WAL`, `synchronous=FULL`, `foreign_keys`, `busy_timeout` mandatory | P2-05, P2-50, P2-52 | `integration/test_durability.py`<br>`subprocess/test_fsync_order.py` |
| P2-R23 | `fullfsync=ON` on Darwin with read-back | P2-05, P2-51, P2-52 | `integration/test_durability.py` |
| P2-R24 | Report `durability` section and tmpfs flag | P2-06, P2-53 (UD-22, approved) | `integration/test_durability.py` |
| P2-R25 | Every SQLite error becomes a clean `RewindError`, exit 2 | P2-30, P2-31, P2-36, P2-64, P2-66, P2-72, P2-73, P2-74, P2-80, P2-81, P2-82, P2-83, P2-84 | `integration/test_corruption.py`<br>`integration/test_schema_tamper.py`<br>`integration/test_migration_faults.py`<br>`integration/test_migration_disk_full.py`<br>`unit/test_sqlerrors.py`<br>`integration/test_error_classification_cli.py`<br>`integration/test_restart_cli.py` |
| P2-R26 | `quick_check` at `verify` and `proxy` | P2-32 (UD-10, approved) | `integration/test_corruption.py` |
| P2-R27 | Orphan WAL refusal | P2-35 (UD-11, approved) | `integration/test_corruption.py`<br>`subprocess/test_wal_recovery.py` |
| P2-R28 | No code path deletes, truncates, renames or recreates journal files | P2-30, P2-31, P2-35, P2-64, P2-67, P2-68 | `integration/test_corruption.py`<br>`subprocess/test_wal_recovery.py`<br>`integration/test_migration_faults.py`<br>`integration/test_schema_tamper.py`<br>`integration/test_migration.py` |

| Other item | Tests |
| --- | --- |
| Invariants I1 to I10 | The test-side checker after every valid-state test; P2-03, P2-08, P2-19, P2-22, P2-33, P2-34 |
| I11 (forwarded implies recorded) | P2-03, P2-12, P2-22, P2-50 |
| I12 (delivered implies recorded evidence) | P2-03, P2-14, P2-15, P2-22 |
| Single writer and fencing (C9) | P2-40, P2-41, P2-42, P2-45, P2-46 |
| Invariants in `journal verify`, report-only (UD-12) | P2-37 |
| Epoch on `verify` and `report`, deferred (UD-13) | P2-02, P2-19, P2-33, P2-34, P2-60, P2-65, P2-75 |
| Upstream survival after a proxy kill, documented only (UD-19) | P2-42 |
| Power-loss durability | P2-54, optional, not run (UD-16) |
| Phase 1 regression | P2-07 and `tests/integration/test_phase1_baseline.py` |

## Phase 3 requirements to tests

Source: `docs/PHASE_3_SPEC.md` (requirements P3-R1 to P3-R19) and `docs/PHASE_3_TEST_PLAN.md` (tests P3-01 to P3-71). The per-test results and the files that hold each test are in `docs/PHASE_3_ACCEPTANCE.md`. P3-70 is `unit/test_release_docs.py`. P3-71 is a run of the Phase 2 test files against this tree, recorded in the acceptance record, not a test file.

| Requirement | What it says | Tests (plan appendix A) | Test files |
| --- | --- | --- | --- |
| P3-R1 | Operator-recorded evidence only | P3-31, P3-49 | `integration/test_reconcile_cli.py`<br>`integration/test_resolve_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R2 | Schema v3 differs from v2 in exactly two places | P3-01, P3-02, P3-09, P3-15 | `integration/test_migration_v3.py`<br>`integration/test_schema_v3.py`<br>`integration/test_verify_invariants_v3.py` |
| P3-R3 | Version gate | P3-03, P3-04, P3-05, P3-06, P3-71 | `integration/test_reconcile_cli.py`<br>`integration/test_schema_v3.py` |
| P3-R4 | Migration to v3 reuses the Phase 2 machinery | P3-07 to P3-15 | `integration/test_migration_disk_full.py`<br>`integration/test_migration_v3.py`<br>`integration/test_verify_invariants_v3.py` |
| P3-R5 | Closed vocabulary | P3-20, P3-21, P3-22 | `integration/test_resolve.py`<br>`integration/test_resolve_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R6 | The resolve write path | P3-20, P3-27, P3-28, P3-29 | `integration/test_resolve.py`<br>`integration/test_resolve_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R7 | Refusals | P3-22, P3-23, P3-24, P3-30 | `integration/test_resolve.py`<br>`integration/test_resolve_cli.py` |
| P3-R8 | Append-only, supersession | P3-20, P3-25, P3-26 | `integration/test_resolve.py`<br>`integration/test_resolve_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R9 | rewind journal in-doubt --db PATH [--allow-tmpfs] [--format text|json|markdown] [--include-resolved] | P3-40, P3-41, P3-42, P3-43 | `integration/test_reconcile_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R10 | rewind journal resolve | P3-20 to P3-25 (the command is the unit under test) | `integration/test_resolve.py`<br>`integration/test_resolve_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R11 | rewind report reconciliation --db PATH [--allow-tmpfs] [--format text|json|markdown] | P3-44, P3-45, P3-48 | `integration/test_reconcile_cli.py` |
| P3-R12 | Verify invariants | P3-15, P3-50 to P3-58 | `integration/test_invariant_checker_v3.py`<br>`integration/test_migration_v3.py`<br>`integration/test_verify_invariants_v3.py` |
| P3-R13 | Output safety | P3-42, P3-46 | `integration/test_reconcile_cli.py` |
| P3-R14 | Nothing else moves | P3-31, P3-32 | `integration/test_resolve_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R15 | UD-15 stays and is documented | P3-43, P3-60, P3-61 | `integration/test_cancel_visibility.py`<br>`integration/test_reconcile_cli.py`<br>`subprocess/test_resolve_sessions.py` |
| P3-R16 | The lease and the epoch | P3-28, P3-47 | `integration/test_reconcile_cli.py`<br>`integration/test_resolve.py` |
| P3-R17 | Platforms | every test marked All; P3-06 and P3-12 are L only | all P3 test files; the Linux-only tests are P3-06 (frozen Phase 2 build) and P3-12 (real disk full, namespaces) |
| P3-R18 | Release | P3-70 | `unit/test_release_docs.py` |
| P3-R19 | Honest records | P3-70, P3-71 | `unit/test_release_docs.py`; P3-71 is a run of the Phase 2 test files, recorded in the acceptance record |

| Other item | Tests |
| --- | --- |
| Invariants I13 to I16 and the amended I3 and I4 in `journal verify` (report-only, UD-12) | P3-50 to P3-57 |
| Invariants I13 to I16 in the test-side checker (H3+) | P3-58 |
| Resolution write path atomicity and fencing (C9) | P3-27, P3-28 |
| Nothing is re-sent, retried or reclassified after a resolution (C2, C12) | P3-31, P3-32 |
| Epoch per command, read-only inspection deferred (UD-13) | P3-47 |
| Response after `CANCEL_REQUESTED`, kept and made visible (UD-15) | P3-43, P3-60, P3-61 |
| Phase 2 behaviour that changed on purpose (spec section 10) | P3-71 |
| Not run locally | macOS, Python 3.11 and 3.13, and power loss. See the acceptance record and the pull request's CI run |

## Phase 4 requirements to tests

Source: `docs/PHASE_4_SPEC.md` (requirements P4-R1 to P4-R19) and `docs/PHASE_4_TEST_PLAN.md` (tests P4-01 to P4-73). The tests of the benchmark are in `tests/benchmarks/`; the benchmark itself is `benchmarks/chaos/`. The per-test results are in `docs/PHASE_4_ACCEPTANCE.md`. P4-70 to P4-72 are `test_release.py`.

| Requirement | Subject | Tests | Files (under `tests/benchmarks/`) |
| --- | --- | --- | --- |
| P4-R1 | Observation only | P4-14, P4-72 | `test_harness.py`<br>`test_release.py` |
| P4-R2 | Real proxy, real processes | P4-10, P4-11, P4-20 to P4-28 | `test_harness.py`<br>`test_scenarios.py`<br>`test_upstream.py` |
| P4-R3 | Seeded schedule | P4-01 to P4-04 | `test_schedule.py` |
| P4-R4 | Determinism contract | P4-05, P4-06, P4-07 | `test_determinism.py`<br>`test_measures.py` |
| P4-R5 | Ordering is forced by conditions | P4-05, P4-24 | `test_determinism.py`<br>`test_scenarios.py` |
| P4-R6 | Catalogue | P4-13, P4-20 to P4-26 | `test_harness.py`<br>`test_scenarios.py` |
| P4-R7 | Restart and classification follow every faulted scenario | P4-20, P4-27 | `test_scenarios.py` |
| P4-R8 | Resolution after restart | P4-28 | `test_scenarios.py` |
| P4-R9 | The four counts and the verify result are computed as defined in section 4, from the three evidence sources, by code that does not read the proxy's own statements about success | P4-30 to P4-34 | `test_measures.py` |
| P4-R10 | The measures can fail | P4-30 to P4-33 | `test_measures.py` |
| P4-R11 | No re-send, by construction and by measurement | P4-27, P4-32, P4-73 | `test_harness.py`<br>`test_measures.py`<br>`test_scenarios.py` |
| P4-R12 | Pass criteria | P4-35, P4-12, P4-33 | `test_harness.py`<br>`test_measures.py` |
| P4-R13 | Entry point | P4-44, P4-50, P4-51, P4-52 | `test_cli.py`<br>`test_report.py` |
| P4-R14 | Report | P4-40 to P4-43, P4-61 | `test_ci_run.py`<br>`test_report.py` |
| P4-R15 | CI-sized run | P4-60, P4-61 | `test_ci_run.py` |
| P4-R16 | Honest records (C15) | P4-45, P4-72 | `test_release.py`<br>`test_report.py` |
| P4-R17 | Isolation and cleanup | P4-12 | `test_harness.py` |
| P4-R18 | Platforms and packaging | P4-13, P4-70 | `test_harness.py`<br>`test_release.py` |
| P4-R19 | Release | P4-70, P4-71, P4-72 | `test_release.py` |

### Tests to files

| Test | File |
| --- | --- |
| P4-01 | `test_schedule.py` |
| P4-02 | `test_schedule.py` |
| P4-03 | `test_schedule.py` |
| P4-04 | `test_schedule.py` |
| P4-05 | `test_determinism.py` |
| P4-06 | `test_measures.py` |
| P4-07 | `test_determinism.py` |
| P4-10 | `test_harness.py` |
| P4-11 | `test_upstream.py` |
| P4-12 | `test_harness.py` |
| P4-13 | `test_harness.py` |
| P4-14 | `test_harness.py` |
| P4-20 | `test_scenarios.py` |
| P4-21 | `test_scenarios.py` |
| P4-22 | `test_scenarios.py` |
| P4-23 | `test_scenarios.py` |
| P4-24 | `test_scenarios.py` |
| P4-25 | `test_scenarios.py` |
| P4-26 | `test_scenarios.py` |
| P4-27 | `test_scenarios.py` |
| P4-28 | `test_scenarios.py` |
| P4-30 | `test_measures.py` |
| P4-31 | `test_measures.py` |
| P4-32 | `test_measures.py` |
| P4-33 | `test_measures.py` |
| P4-34 | `test_measures.py` |
| P4-35 | `test_measures.py` |
| P4-40 | `test_report.py` |
| P4-41 | `test_report.py` |
| P4-42 | `test_report.py` |
| P4-43 | `test_report.py` |
| P4-44 | `test_cli.py`<br>`test_report.py` |
| P4-45 | `test_report.py` |
| P4-50 | `test_cli.py` |
| P4-51 | `test_cli.py` |
| P4-52 | `test_cli.py` |
| P4-60 | `test_ci_run.py` |
| P4-61 | `test_ci_run.py` |
| P4-70 | `test_release.py` |
| P4-71 | `test_release.py` |
| P4-72 | `test_release.py` |
| P4-73 | `test_harness.py` |

| Other item | Tests |
| --- | --- |
| Nothing is re-sent, retried or reclassified by a restart or a resolution (C2, C12) | P4-27, P4-28, P4-73 |
| The detectors can fail (C15) | P4-30 to P4-34 |
| The benchmark is not in the wheel and adds nothing under `src/` but the version string | P4-14, P4-70 |
| A committed report came from an executed, clean run at a commit in the history | P4-45 |
| Not run locally | macOS, Python 3.11 and 3.13, the wheel build (the `build` package is not installed here), the real disk-full scenario and power loss. See the acceptance record and the pull request's CI run |

## Phase 5 requirements to tests

Source: `docs/PHASE_5_SPEC.md` (requirements P5-R1 to P5-R20, decisions UD-45 to UD-54) and `docs/PHASE_5_TEST_PLAN.md` (tests P5-01 to P5-72). A test carries its id in its function name (`test_p5_33_...`, or a range such as `test_p5_50_to_57_...`). Results are in `docs/PHASE_5_ACCEPTANCE.md`.

| Requirement | Subject | Tests | Files (under `tests/`) |
| --- | --- | --- | --- |
| P5-R1 | Nothing runs by itself | P5-30, P5-49 | `subprocess/test_compensation_crash.py`<br>`subprocess/test_compensation_report_cli.py` |
| P5-R2 | Optional `compensation` block on a tool | P5-20, P5-21 | `unit/test_compensation_contract.py` |
| P5-R3 | Mapping is evaluated by a pure function | P5-22, P5-23 | `unit/test_compensation_derive.py` |
| P5-R4 | Schema v4 differs from v3 only where the spec says | P5-01 to P5-05, P5-08, P5-09, P5-72 | `integration/test_schema_v4.py`<br>`unit/test_release_phase5.py` |
| P5-R5 | Version gate | P5-06, P5-07 | `integration/test_compensation_version_gate.py`<br>`integration/test_migration_v4.py` |
| P5-R6 | Migration reuses the Phase 2/3 machinery | P5-10 to P5-16, P5-70, P5-72 | `integration/test_migration_disk_full.py`<br>`integration/test_migration_v4.py`<br>`unit/test_release_phase5.py` |
| P5-R7 | Eligible calls | P5-24, P5-60 | `integration/test_compensation_store.py`<br>`subprocess/test_compensation_crash.py` |
| P5-R8 | Source data is operator-supplied and checked against the journal | P5-25 | `integration/test_compensation_store.py` |
| P5-R9 | `plan` is one fenced transaction | P5-26, P5-31, P5-32 | `integration/test_compensation_store.py`<br>`subprocess/test_compensation_cli.py` |
| P5-R10 | `run` is write-ahead, once, and explicit | P5-28, P5-33, P5-37 to P5-39 | `integration/test_compensation_store.py`<br>`subprocess/test_compensation_cli.py`<br>`subprocess/test_compensation_crash.py` |
| P5-R11 | Unobserved means in doubt | P5-36 | `subprocess/test_compensation_cli.py` |
| P5-R12 | Restart classification of compensations | P5-29, P5-39, P5-45, P5-61 | `integration/test_compensation_store.py`<br>`subprocess/test_compensation_crash.py`<br>`subprocess/test_compensation_report_cli.py` |
| P5-R13 | The outcome write | P5-27, P5-28, P5-34, P5-35 | `integration/test_compensation_store.py`<br>`subprocess/test_compensation_cli.py`<br>`unit/test_compensation_derive.py` |
| P5-R14 | Operator resolution of a compensation (`rewind compensation resolve`) | P5-40, P5-41 | `subprocess/test_compensation_resolve_cli.py` |
| P5-R15 | Supplemental compensation (`rewind compensation supplement`) | P5-42, P5-43 | `subprocess/test_compensation_resolve_cli.py` |
| P5-R16 | Compensation list and report | P5-44, P5-45, P5-49 | `subprocess/test_compensation_report_cli.py` |
| P5-R17 | Existing reports and the guarantees block | P5-48 | `subprocess/test_compensation_report_cli.py` |
| P5-R18 | Commands share one preamble | P5-31, P5-47 | `subprocess/test_compensation_cli.py`<br>`subprocess/test_compensation_report_cli.py` |
| P5-R19 | Output safety | P5-46 | `subprocess/test_compensation_report_cli.py` |
| P5-R20 | Verify invariants | P5-16, P5-50 to P5-58 | `integration/test_invariant_checker_v4.py`<br>`integration/test_migration_v4.py`<br>`integration/test_verify_invariants_v4.py` |

### Phase 5 tests to files

| Test | File |
| --- | --- |
| P5-01 | `integration/test_schema_v4.py` |
| P5-02 | `integration/test_schema_v4.py` |
| P5-03 | `integration/test_schema_v4.py` |
| P5-04 | `integration/test_schema_v4.py` |
| P5-05 | `integration/test_schema_v4.py` |
| P5-06 | `integration/test_compensation_version_gate.py`<br>`integration/test_migration_v4.py` |
| P5-07 | `integration/test_migration_v4.py` |
| P5-08 | `integration/test_schema_v4.py` |
| P5-09 | `integration/test_schema_v4.py` |
| P5-10 | `integration/test_migration_v4.py` |
| P5-11 | `integration/test_migration_v4.py` |
| P5-12 | `integration/test_migration_v4.py` |
| P5-13 | `integration/test_migration_v4.py` |
| P5-14 | `integration/test_migration_v4.py` |
| P5-15 | `integration/test_migration_disk_full.py` |
| P5-16 | `integration/test_migration_v4.py` |
| P5-20 | `unit/test_compensation_contract.py` |
| P5-21 | `unit/test_compensation_contract.py` |
| P5-22 | `unit/test_compensation_derive.py` |
| P5-23 | `unit/test_compensation_derive.py` |
| P5-24 | `integration/test_compensation_store.py` |
| P5-25 | `integration/test_compensation_store.py` |
| P5-26 | `integration/test_compensation_store.py` |
| P5-27 | `unit/test_compensation_derive.py` |
| P5-28 | `integration/test_compensation_store.py` |
| P5-29 | `integration/test_compensation_store.py` |
| P5-30 | `subprocess/test_compensation_crash.py` |
| P5-31 | `subprocess/test_compensation_cli.py` |
| P5-32 | `subprocess/test_compensation_cli.py` |
| P5-33 | `subprocess/test_compensation_cli.py` |
| P5-34 | `subprocess/test_compensation_cli.py` |
| P5-35 | `subprocess/test_compensation_cli.py` |
| P5-36 | `subprocess/test_compensation_cli.py` |
| P5-37 | `subprocess/test_compensation_cli.py` |
| P5-38 | `subprocess/test_compensation_cli.py` |
| P5-39 | `subprocess/test_compensation_crash.py` |
| P5-40 | `subprocess/test_compensation_resolve_cli.py` |
| P5-41 | `subprocess/test_compensation_resolve_cli.py` |
| P5-42 | `subprocess/test_compensation_resolve_cli.py` |
| P5-43 | `subprocess/test_compensation_resolve_cli.py` |
| P5-44 | `subprocess/test_compensation_report_cli.py` |
| P5-45 | `subprocess/test_compensation_report_cli.py` |
| P5-46 | `subprocess/test_compensation_report_cli.py` |
| P5-47 | `subprocess/test_compensation_report_cli.py` |
| P5-48 | `subprocess/test_compensation_report_cli.py` |
| P5-49 | `subprocess/test_compensation_report_cli.py` |
| P5-50 | `integration/test_verify_invariants_v4.py` |
| P5-51 | `integration/test_verify_invariants_v4.py` |
| P5-52 | `integration/test_verify_invariants_v4.py` |
| P5-53 | `integration/test_verify_invariants_v4.py` |
| P5-54 | `integration/test_verify_invariants_v4.py` |
| P5-55 | `integration/test_verify_invariants_v4.py` |
| P5-56 | `integration/test_verify_invariants_v4.py` |
| P5-57 | `integration/test_verify_invariants_v4.py` |
| P5-58 | `integration/test_invariant_checker_v4.py` |
| P5-60 | `subprocess/test_compensation_crash.py` |
| P5-61 | `subprocess/test_compensation_crash.py` |
| P5-70 | `unit/test_release_phase5.py` |
| P5-71 | `unit/test_release_phase5.py` |
| P5-72 | `unit/test_release_phase5.py` |

## Phase 6 requirements to tests

Source: `docs/PHASE_6_SPEC.md` (requirements P6-R1 to P6-R15, decisions UD-55 to UD-61, tests P6-01 to P6-14 in section 8; P6-R15, P6-13 and P6-14 were added in step 2 after the code review). A test carries its id in its function name (`test_p6_03_...`).

| Requirement | Subject | Tests | Files (under `tests/`) |
| --- | --- | --- | --- |
| P6-R1 | Every schema file is packaged | P6-01, P6-02 | `unit/test_release_phase6.py` |
| P6-R2 | A frame too deep to decode is a parse error | P6-03 | `integration/test_session_lifecycle.py` |
| P6-R3 | Package metadata is complete | P6-04 | `unit/test_release_phase6.py` |
| P6-R4 | `build` and `twine check --strict` pass; no test file in the wheel | P6-02, P6-05 | `unit/test_release_phase6.py` |
| P6-R5 | CI smoke test reaches every command group from the wheel | P6-06 | `unit/test_release_phase6.py` |
| P6-R6 | Release workflow runs only on a `v*` tag | P6-07 | `unit/test_release_phase6.py` |
| P6-R7 | Build job checks the tag against the version | P6-07 | `unit/test_release_phase6.py` |
| P6-R8 | GitHub release job, `contents: write` only there | P6-08 | `unit/test_release_phase6.py` |
| P6-R9 | PyPI trusted publishing behind the `pypi` environment, no secret | P6-08 | `unit/test_release_phase6.py` |
| P6-R10 | README status section | P6-09 | `unit/test_release_phase6.py` |
| P6-R11 | Release checklist | P6-10 | `unit/test_release_phase6.py` |
| P6-R12 | `SECURITY.md` and `CONTRIBUTING.md` | P6-09 | `unit/test_release_phase6.py` |
| P6-R13 | CHANGELOG, traceability and acceptance record | P6-11, P6-14 | `unit/test_release_phase6.py` |
| P6-R14 | Version 0.6.0 and earlier pins updated | P6-12 | `unit/test_release_phase6.py`<br>`unit/test_release_docs.py`<br>`unit/test_release_phase5.py`<br>`benchmarks/test_release.py` |
| P6-R15 | A message too deep to encode or hash never raises; refused before the intent or left `IN_DOUBT` | P6-13 | `integration/test_session_lifecycle.py` |

### Phase 6 tests to files

| Test | File |
| --- | --- |
| P6-01 | `unit/test_release_phase6.py` |
| P6-02 | `unit/test_release_phase6.py` |
| P6-03 | `integration/test_session_lifecycle.py` |
| P6-04 | `unit/test_release_phase6.py` |
| P6-05 | `unit/test_release_phase6.py` |
| P6-06 | `unit/test_release_phase6.py` |
| P6-07 | `unit/test_release_phase6.py` |
| P6-08 | `unit/test_release_phase6.py` |
| P6-09 | `unit/test_release_phase6.py` |
| P6-10 | `unit/test_release_phase6.py` |
| P6-11 | `unit/test_release_phase6.py` |
| P6-12 | `unit/test_release_phase6.py` |
| P6-13 | `integration/test_session_lifecycle.py` |
| P6-14 | `unit/test_release_phase6.py` |
