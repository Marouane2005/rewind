# Operations

## Files

| Path | Purpose |
| --- | --- |
| `<db>` | SQLite database, created mode `0600` |
| `<db>.lock` | Single-writer lock file, created mode `0600` |
| `<db>-wal`, `<db>-shm` | SQLite WAL files. `<db>-wal` can hold committed records that are not yet in `<db>` |
| `<db>.v<N>-backup-<UTC>-e<epoch>` | Backup of a version `N` journal (1, 2 or 3) written by `rewind journal migrate`. Never read or deleted by REWIND |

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
| `MigrationRequiredError` | 2 | `rewind proxy`, `rewind journal init`, the reconciliation commands or any `rewind compensation` command on a version 1, 2 or 3 journal. The message names `rewind journal migrate` |
| `UnsupportedSchemaVersionError` | 2 | The journal declares a version newer than this build supports. Nothing is modified |
| `MigrationError` | 2 | Backup or migration failed. Category `operational` for disk, I/O or permission failures, `migration` for everything else. The journal is unchanged |
| `JournalOperationalError` | 2 | Busy, full, I/O, permission, read-only or similar SQLite failure outside migration |
| `JournalCorruptionError` | 2 | Damaged pages, a file that is not a database, a schema mismatch, a failed `quick_check`, an orphan WAL, or an older journal that fails verification before migration |
| `CompensationRefusedError` | 2 | A `rewind compensation` command refused before writing anything: ineligible call, source or contract mismatch, wrong state, amount or evidence rule (see [Running a compensation](#running-a-compensation)) |
| `JournalError` | 2 | Any other SQLite error (`unclassified SQLite error`) |

Stdin and stdout may be pipes, sockets, terminals, or regular files (`rewind proxy ... > replies.jsonl`). The proxy forwards frames as they arrive and does not wait for the initialize reply before reading the next line, so a client must wait for that reply before it sends `notifications/initialized`, as the MCP lifecycle requires. A pre-recorded request file is therefore only suitable for requests that do not need the handshake, such as `ping`.

## Restart classification

When the proxy starts on an existing journal it takes the lock, adopts the journal (new epoch, new fencing token) and then, in a separate fenced write, classifies every tool call a previous lease holder left unfinished. Rows in `INTENT_RECORDED`, `FORWARDED` or `CANCEL_REQUESTED` become `IN_DOUBT`, and each gets exactly one appended `RESTART_IN_DOUBT` event with no evidence kind and no payload hash. Rows in `RESPONSE_OBSERVED` or `IN_DOUBT` are not touched. This runs before the upstream is started and before the new session records its own transaction, so no live writer can own an older unfinished row.

The proxy prints one line, for example `rewind: restart classification: 2 row(s) set to IN_DOUBT`, with no payloads or arguments. A second start prints `0`. In the same write, every compensation that a previous lease holder left dispatched (`COMPENSATION_PLANNED` with `dispatch_recorded = 1`) becomes `COMPENSATION_IN_DOUBT` with one `COMPENSATION_RESTART_IN_DOUBT` event; when there was at least one, a second line says so, for example `rewind: restart classification: 1 compensation(s) set to COMPENSATION_IN_DOUBT`. An undispatched plan is left alone. The proxy never reads a contract's `compensation` block and never sends a compensating call. A crash or error inside the classification transaction rolls it back, so the next start classifies the same rows and no row gets more than one `RESTART_IN_DOUBT` event. If the classification write fails (a fencing error, a full disk, corruption), the proxy exits 2 and does not start the upstream.

Classification only relabels. It sends nothing to any upstream, never re-sends a stored request, never retries, and never writes a resolution. REWIND makes no exactly-once claim: a row that was `INTENT_RECORDED` may never have reached the upstream, but the journal cannot tell, so it is `IN_DOUBT` like the rest. Deciding what happened is reconciliation, which an operator does afterwards (see [Reconciling an IN_DOUBT call](#reconciling-an-in_doubt-call)). `rewind journal verify`, `rewind report schema`, `rewind journal init`, `journal in-doubt`, `journal resolve`, `report reconciliation`, `compensation plan|supplement|list` and `report compensation` never classify. `compensation run` and `compensation resolve` classify leftover dispatched compensations (not calls) before they do anything else.

A killed proxy does not stop its upstream (UD-19, documented, not changed): the upstream process may still be running after the proxy dies, and a new proxy can take the lease immediately. That is one more reason a restarted row stays `IN_DOUBT` rather than being resolved. Stop an orphaned upstream yourself.

`rewind journal verify` also reads the data invariants that one journal can show on its own and prints `invariants: ok` or `invariants: N violation(s)` followed by one `invariant_violation: I3 call_id=... tx_id=...` line per finding. They are I1 (events numbered 1..n), I2 (first event is `INTENT_RECORDED`), I3 (state matches the last event), I4 (events form a valid path), I5 (evidence fields), I8 (at most one `RESTART_IN_DOUBT`), from schema version 3 I13 to I16 about operator resolutions (see below) and, from schema version 4, I17 to I24 about compensations (see [Running a compensation](#running-a-compensation)). A compensation finding ends with `compensation_id=...`. The check is report-only (UD-12): it never changes an exit code or a row. Unfinished rows left by a crash are valid input and are not reported.

## Reconciling an IN_DOUBT call

REWIND never decides what happened to an `IN_DOUBT` call, never re-sends it and never retries it. Reconciliation in this release means one thing: **an operator records what they established elsewhere, with the kind of evidence, and the journal keeps that record next to the call.** A recorded decision does not change the call's state (it stays `IN_DOUBT`), does not contact any upstream and does not mean REWIND verified anything. Every output says `verified_by_rewind: false` and "REWIND has not verified any outcome."

Reconciliation needs schema version 4 in this release (it was introduced with version 3). `journal in-doubt`, `journal resolve` and `report reconciliation` refuse an older journal with exit 2 and name `rewind journal migrate` (see [migration.md](migration.md)).

1. **List what is unresolved.** `rewind journal in-doubt --db PATH [--include-resolved] [--format text|json|markdown]` prints every `IN_DOUBT` call with its transaction, tool, business key and trust level, the last event, whether a cancellation was requested, and the resolution history. A key with trust `CALL_ID_FALLBACK` identifies the JSON-RPC call only and says nothing about the business operation. Arguments are never printed, only their SHA-256.
2. **Find out what happened, outside REWIND.** Ask the upstream system, read its own ledger or logs. REWIND offers no probe and no lookup (UD-2).
3. **Record the decision.** `rewind journal resolve CALL_ID --db PATH --tx TX_ID --decision DECISION [--evidence KIND] --note TEXT`.

   | Decision | `--evidence` | Meaning |
   | --- | --- | --- |
   | `CONFIRMED_APPLIED` | required: `EXTERNALLY_RECONCILED` or `RESPONSE_CONFIRMED` | The operator established that the side effect happened |
   | `CONFIRMED_NOT_APPLIED` | required, same two values | The operator established that it did not happen. This is a record, not permission or a command: REWIND will not re-send the call |
   | `ACCEPTED_UNKNOWN` | refused | The operator looked and could not establish an outcome. Counted as resolved, never as reconciled |

   The note is required: 1 to 2000 characters, no control characters. Call ids are scoped to a transaction, so `--tx` is required.
4. **Check the result.** `rewind report reconciliation --db PATH [--format text|json|markdown]` prints the totals (in doubt, unresolved, resolved by decision, superseded rows), a per-transaction table and the full history in `resolution_id` order, with the current resolution marked. `rewind journal verify` checks the new invariants.

Example (the scratch journal has two `IN_DOUBT` calls: `c-restart` after a restart, `c-lost` after a lost upstream):

```console
$ rewind journal in-doubt --db ./rewind.sqlite
REWIND in-doubt calls (unresolved only)
count: 2

call_id=c-restart tx_id=t0
  tool_name: echo
  ...
  last_event: seq=3 RESTART_IN_DOUBT at 2026-12-06T13:06:24Z
  cancel_requested: false
  resolutions: 0
  current_resolution: none

call_id=c-lost tx_id=t1
  ...
  last_event: seq=3 TRANSPORT_LOST at 2026-12-06T13:06:24Z

$ rewind journal resolve c-lost --db ./rewind.sqlite --tx t1 \
    --decision CONFIRMED_NOT_APPLIED --evidence EXTERNALLY_RECONCILED \
    --note "checked the upstream ledger by hand, no such entry"
resolved call_id=c-lost tx_id=t1 decision=CONFIRMED_NOT_APPLIED evidence=EXTERNALLY_RECONCILED resolution_id=1

$ rewind journal resolve c-lost --db ./rewind.sqlite --tx t1 \
    --decision CONFIRMED_APPLIED --evidence EXTERNALLY_RECONCILED --note "second look"
rewind: the call already has 1 resolution(s); pass --supersede to record a later one

$ rewind journal in-doubt --db ./rewind.sqlite
REWIND in-doubt calls (unresolved only)
count: 1
```

The output above was produced by the commands shown, on a scratch journal (elided lines are marked `...`). The `lease_epoch` in the reports rises with every command because every open takes the lease.

What to know:

- **Supersession.** A wrong decision is never edited or deleted (the triggers reject it). Record a later decision with `--supersede`: it is a new row and a new `OPERATOR_RESOLVED` event, both kept. Reports use the highest `resolution_id` as the current decision and keep every earlier one visible. Without `--supersede`, a second decision is refused and nothing is written.
- **What is refused (exit 2, one `rewind:` line, nothing written).** An unknown call, or a call that exists only under another `--tx`; a call that is not `IN_DOUBT`; a missing or wrong `--evidence`; a bad note; a second decision without `--supersede`; a damaged journal (`resolve` runs `PRAGMA quick_check` before it writes, UD-26); a lost lease or a fencing error.
- **One transaction.** The resolution row and its event commit together through the fenced write path, or not at all.
- **Nothing is re-sent.** No command replays or retries a call. `CONFIRMED_NOT_APPLIED` is evidence for a person to act on elsewhere. `CONFIRMED_APPLIED` makes a call eligible for an operator-run compensation (next section); recording it sends nothing. Restart classification ignores resolved calls and does not reclassify them.
- **Epoch.** `in-doubt`, `resolve` and `report reconciliation` are opens like every other command: each raises the fencing epoch by one (UD-13, read-only inspection is still deferred). A running proxy holds the lock, so these commands fail at once with a busy-lock error (exit 2) while one runs. Stop the proxy first.
- **Control characters.** Notes, tool names and keys are escaped in every output (`\xNN`, `\uNNNN`), including zero-width and bidirectional marks, so a stored value cannot rewrite the terminal or the Markdown table.
- **Invariants.** `journal verify` reports I13 (a resolution row only on an `IN_DOUBT` call), I14 (decision in the vocabulary), I15 (evidence rule) and I16 (each row has exactly one matching `OPERATOR_RESOLVED` event, and the reverse), and I3 and I4 now accept `OPERATOR_RESOLVED` after `IN_DOUBT`. It is report-only: it changes no exit code.

## Running a compensation

A compensation is a second tool call that undoes, or partly undoes, the effect of an earlier one (for example `cancel_order` after `create_order`). REWIND never starts one by itself. **Nothing is planned, sent, retried or resolved except by one explicit operator command**, and a compensating call is sent at most once: the intent is durable before the bytes leave, and a reply that was not observed and recorded leaves the compensation `COMPENSATION_IN_DOUBT`. It is never re-sent and never retried. REWIND makes no exactly-once claim, and `COMPLETE` means the upstream's reply matched the contract's rule (or an operator recorded that it did). It does not mean REWIND verified that anything changed. Every report says `verified_by_rewind: false`.

Compensation needs schema version 4 and a contract whose tool carries a `compensation` block ([contract-format.md](contract-format.md#compensation)). Every command below takes the lease and raises the epoch like any other open, so it fails at once with a busy-lock error while a proxy holds the journal.

1. **Check that the call is eligible.** A call can be compensated when its outcome is established: `RESPONSE_OBSERVED` with an observed result, or `IN_DOUBT` whose current resolution is `CONFIRMED_APPLIED` (recorded with `rewind journal resolve`). Never an unfinished call, an unresolved or `CONFIRMED_NOT_APPLIED` or `ACCEPTED_UNKNOWN` call, a call whose reply was an error, or a tool without a `compensation` block. The journal hashes a result and an error object the same way, so a source `result` shaped like a JSON-RPC error object (`code`, `message`, optional `data`) is refused, and so is a result with `isError: true`: neither says anything was applied.
2. **Write the source file.** REWIND stores no arguments and no responses, only their SHA-256. The operator supplies them in a JSON file `{"input": {...}, "result": {...}}` (at most 256 KiB). `plan` and `run` check `sha256(input)` against the call's arguments hash and, for a `RESPONSE_OBSERVED` call, `sha256(result)` against the recorded response hash; a mismatch is refused and names which hash differed, never the content. For an `IN_DOUBT` call there is no recorded response, so a supplied `result` is the operator's statement and needs `--attest-output`. The file is read once, used and not stored.
3. **Plan.** `rewind compensation plan CALL_ID --db PATH --tx TX_ID --contract PATH --source FILE [--attest-output] [--format text|json]` derives the compensating request from the contract's mapping, validates it against the compensating tool's own schema and rules, and writes one `compensation_calls` row (`COMPENSATION_PLANNED`) and one `COMPENSATION_PLANNED` event holding the request hash and, for a monetary compensation, the target amount. It sends nothing. A call can have only one live compensation: a new plan is refused while an earlier one is dispatched, in doubt, complete or partial.
4. **Run.** `rewind compensation run COMPENSATION_ID --db PATH --contract PATH --source FILE [--attest-output] [--timeout-ms N] [proxy environment options] --upstream COMMAND...` (`--upstream` last). It re-derives the request from the same contract and source and refuses if the request hash, the contract's compensation block or the monetary target changed since the plan. It starts the upstream with the proxy's environment rules, runs the handshake and discovery, and requires the compensating tool to be listed. Then it records the intent (`dispatch_recorded = 1`, `COMPENSATION_INTENT_RECORDED`) and `COMPENSATION_FORWARDED` in two fenced writes, and sends exactly one `tools/call` with a fresh id and no `_rewind` metadata. It waits up to `--timeout-ms` (default 30000, at most 600000). The upstream's stderr is discarded.
5. **Read the outcome.** A reply is classified by the contract (an error or `isError` is `FAILED` as reported by the upstream; `success_rule` true is `COMPLETE`, or for a monetary block `COMPLETE`, `PARTIAL` or `FAILED` from the reported reversed amount; anything else is `IN_DOUBT`) and written with evidence `RESPONSE_CONFIRMED`. A timeout, an upstream exit, end of file, a malformed reply (including one nested too deeply to decode) or a failed evidence write makes the compensation `COMPENSATION_IN_DOUBT` with a `COMPENSATION_TRANSPORT_LOST` event (evidence `TRANSPORT_LOST`). A reply that arrives after that is not recorded.
6. **Resolve what is in doubt.** Find out elsewhere what the upstream did, then `rewind compensation resolve COMPENSATION_ID --db PATH --decision DECISION [--reversed-minor N] [--evidence KIND] --note TEXT [--supersede] [--contract PATH]`. `COMP_CONFIRMED_COMPLETE`, `COMP_CONFIRMED_PARTIAL` and `COMP_CONFIRMED_FAILED` need `--evidence EXTERNALLY_RECONCILED` or `RESPONSE_CONFIRMED` and set the row's state; `COMP_CONFIRMED_PARTIAL` needs `--reversed-minor` with 0 < N < target for a monetary compensation, and for a non-monetary one is accepted only with `--contract` naming a contract whose block declares `partial_rule` and is the block the plan was made with (an edited block is refused) (it is then stored as `FAILED` with the outcome `PARTIAL_NON_MONETARY`). `COMP_ACCEPTED_UNKNOWN` takes no evidence and leaves the compensation in doubt. Only a `COMPENSATION_IN_DOUBT` compensation can be resolved; a terminal one is never edited. Each resolution is one append-only `operator_resolutions` row with `compensation_id` set plus one `COMPENSATION_RESOLVED` event.
7. **Record a supplemental reversal.** After a monetary `COMPENSATION_PARTIAL`, `rewind compensation supplement COMPENSATION_ID --db PATH --amount-minor N --evidence KIND --note TEXT` records money the operator established was reversed later: one `compensation_adjustments` row and one `COMPENSATION_ADJUSTED` event. The parent row and its snapshot are never rewritten. Zero, negative, non-integer and over-target amounts are refused. It moves no money and contacts no upstream. When adjustments bring the reversed total to the target, the effective status is `EFFECTIVELY_COMPLETE` (derived; the stored state stays `COMPENSATION_PARTIAL`).
8. **Report.** `rewind compensation list --db PATH [--format text|json|markdown] [--call CALL_ID --tx TX_ID]` and `rewind report compensation` (same options) print each compensation's effective status, stored state, evidence, monetary target, reversed and remaining amounts with currency, the event history and the operator resolutions, with planned and in-doubt entries first and monetary totals per currency (never summed across currencies). A monetary compensation with no established amount yet (planned, dispatched or in doubt) is not counted in the reversed and remaining totals; its target is shown apart as `unresolved_target_minor` with `unresolved_compensations`. Only hashes are printed, never a payload; notes and names are escaped as in reconciliation. `DISPATCHED_UNOBSERVED` is a dispatched compensation with no outcome yet: reports write nothing, so it keeps that name until the next `run`, `resolve` or `proxy` classifies it.

`compensation run` exit codes:

| Exit | Meaning |
| --- | --- |
| `0` | `COMPENSATION_COMPLETE` was observed and recorded |
| `1` | The intent was recorded and the outcome is `PARTIAL`, `FAILED`, `IN_DOUBT`, or could not be recorded (the next open classifies it as in doubt). One `rewind:` line says the outcome is unknown when it is |
| `2` | Refused before the intent was recorded: nothing was sent (wrong state, source or contract changed, upstream did not start or did not list the tool, the request does not fit in `--max-frame-bytes`, usage error, busy lock, damaged or older journal) |

Example (a scratch journal with one observed `create_order` call `c-1` of 10.00 EUR, the contract's block mapping it to `cancel_order` with a monetary rule, and the local test upstream replying `refunded_minor: 400`):

```console
$ rewind compensation plan c-1 --db ./journal.sqlite --tx t-comp --contract ./contract.yaml --source ./source.json
planned compensation_id=b4d9206c-a64f-403a-b3e4-9c59d1570f96 call_id=c-1 tool=cancel_order request_sha256=db287e7cfd4fbc7115763d0f371157cc991b57df12d1e009c7030a63f788a182
target=1000 EUR

$ rewind compensation run b4d9206c-a64f-403a-b3e4-9c59d1570f96 --db ./journal.sqlite \
    --contract ./contract.yaml --source ./source.json --upstream python3 fake_upstream.py
compensation outcome: COMPENSATION_PARTIAL compensation_id=b4d9206c-a64f-403a-b3e4-9c59d1570f96 evidence=RESPONSE_CONFIRMED reversed_minor=400 remaining_minor=600
reported by the upstream; REWIND has not verified that the compensation changed anything
$ echo $?
1

$ rewind compensation supplement b4d9206c-a64f-403a-b3e4-9c59d1570f96 --db ./journal.sqlite \
    --amount-minor 600 --evidence EXTERNALLY_RECONCILED --note "remaining 6.00 EUR refunded by hand, ticket 4411"
supplemented compensation_id=b4d9206c-a64f-403a-b3e4-9c59d1570f96 adjustment_id=1 amount_minor=600 evidence=EXTERNALLY_RECONCILED

$ rewind compensation list --db ./journal.sqlite
REWIND compensation report
schema_version: 4
...
status.EFFECTIVELY_COMPLETE: 1
...
total.EUR: target_minor=1000 reversed_minor=1000 remaining_minor=0 compensations=1 unresolved_compensations=0 unresolved_target_minor=0
exactly_once: false
automatic_retry: false
automatic_compensation: false
compensation_execution: operator-run
verified_by_rewind: false
compensation entries:
compensation_id=b4d9206c-a64f-403a-b3e4-9c59d1570f96 status=EFFECTIVELY_COMPLETE stored_state=COMPENSATION_PARTIAL dispatch_recorded=1 evidence=RESPONSE_CONFIRMED (reported by the upstream)
  call_id=c-1 tx_id=t-comp tool=cancel_order output_attested=false
  target_minor=1000 reversed_minor=1000 remaining_minor=0 currency=EUR exponent=2 adjustments=1
  event 1 COMPENSATION_PLANNED evidence=none outcome=none payload_sha256=db287e7c... created_at=2026-12-18T13:32:53Z
  event 2 COMPENSATION_INTENT_RECORDED ...
  event 3 COMPENSATION_FORWARDED ...
  event 4 COMPENSATION_RESPONSE_OBSERVED evidence=RESPONSE_CONFIRMED outcome=COMPENSATION_PARTIAL ...
  event 5 COMPENSATION_ADJUSTED evidence=EXTERNALLY_RECONCILED outcome=COMPENSATION_PARTIAL ...
...

$ rewind compensation supplement b4d9206c-a64f-403a-b3e4-9c59d1570f96 --db ./journal.sqlite \
    --amount-minor 1 --evidence EXTERNALLY_RECONCILED --note "x"
rewind: the supplemental amount would exceed the target
```

On a second scratch journal the test upstream exits after reading the compensating call:

```console
$ rewind compensation run b89e0912-bfc8-46e9-9cb6-2349d6355a34 ... --upstream python3 fake_upstream.py
rewind: compensation outcome unknown: the upstream closed its output; compensation_id=b89e0912-bfc8-46e9-9cb6-2349d6355a34 is COMPENSATION_IN_DOUBT and was not re-sent; record what you establish with 'rewind compensation resolve'
$ echo $?
1

$ rewind compensation run b89e0912-bfc8-46e9-9cb6-2349d6355a34 ... --upstream python3 fake_upstream.py
rewind: the compensation is COMPENSATION_IN_DOUBT (dispatch recorded: 1) and cannot be run
$ echo $?
2

$ rewind compensation resolve b89e0912-bfc8-46e9-9cb6-2349d6355a34 --db ./journal.sqlite \
    --decision COMP_CONFIRMED_PARTIAL --reversed-minor 250 --evidence EXTERNALLY_RECONCILED \
    --note "payment provider shows a 2.50 EUR refund"
resolved compensation_id=b89e0912-bfc8-46e9-9cb6-2349d6355a34 decision=COMP_CONFIRMED_PARTIAL evidence=EXTERNALLY_RECONCILED resolution_id=1 state=COMPENSATION_PARTIAL
```

The output above was produced by the commands shown, on scratch journals built for this page, with the local cooperative test upstream (`tests/support/fake_upstream.py`); elided lines and hashes are marked `...`. That upstream's receipt log for the first run shows `initialize`, `notifications/initialized`, `tools/list` and exactly one `tools/call` (`cancel_order`, no `_rewind` metadata). The second `run` sent nothing.

What to know:

- **Never retried, never re-sent.** No branch of `run` sends a second request. A dispatched compensation that a crash interrupted is classified `COMPENSATION_IN_DOUBT` (one `COMPENSATION_RESTART_IN_DOUBT` event) by the next `proxy`, `run` or `resolve`, which prints `rewind: restart classification: N compensation(s) set to COMPENSATION_IN_DOUBT` when N > 0. The only way forward from there is `resolve`.
- **`FAILED` is what the upstream reported.** It does not prove nothing changed. A failed compensation does not block a new plan for the same call; any other live compensation does (I24).
- **Supersession.** A later compensation resolution needs `--supersede`; both rows stay. Terminal compensations are never edited.
- **Call reports are unchanged.** `journal in-doubt` and `report reconciliation` leave out resolution rows that name a compensation.
- **Invariants.** `journal verify` reports I17 (a plan event first, on a call that was eligible at plan time), I18 (event numbering and path), I19 (intent before forward and outcome, once), I20 (terminal evidence), I21 (monetary snapshot matches the plan), I22 (adjustments pair with events and stay within the target), I23 (compensation resolutions pair with events and follow the evidence rule) and I24 (at most one live compensation per call). It is report-only.
- **What it cannot show.** REWIND records minor-unit integers; it moves no money and cannot see whether the world changed. The test upstream is cooperative and local.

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

A new journal is created at schema version 4. Versions 1 (Phase 1), 2 (Phase 2) and 3 (Phases 3 and 4) are older. `rewind proxy`, `rewind journal init`, the reconciliation commands and the compensation commands refuse them with `MigrationRequiredError`. A newer version fails closed with `UnsupportedSchemaVersionError` and is never modified. Migration is the explicit, forward-only command `rewind journal migrate --db PATH`.

Procedure (details and failure table in [migration.md](migration.md)):

1. Stop every process that uses the journal. A held lock makes `migrate` fail at once with exit 2.
2. Leave room next to the database for a full copy.
3. Run `rewind journal migrate --db PATH`. It takes the lock, writes and verifies one mandatory backup of the source version, `<db>.v<source>-backup-<UTC>-e<epoch>` (mode `0600`, refused if the name exists, never replaced), migrates to version 4 in one transaction (also from version 1 or 2), verifies the result and prints the new version, the epoch and the backup path.
4. Keep the backup until the new journal has been checked. REWIND never reads or deletes it.

Any failure rolls back and leaves a verified journal at its source version with its old epoch. A journal that already is version 4 is only adopted (epoch + 1): no DDL, no backup. There is no downgrade: a Phase 3 or Phase 4 build refuses a version 4 journal (unsupported version), and neither it nor an older build modifies it. Restore the backup to go back; later records, including operator resolutions and compensations, are not in it.

## State transitions

A tool-call row changes state only inside `BEGIN IMMEDIATE`, after the fencing epoch and token have been checked in that same transaction. The update is conditional (`WHERE state` is the expected state). The journal event is inserted in that transaction only when the update changes exactly one row. A mismatched state raises `StateTransitionError`, rolls back, and appends nothing.

The proxy records `FORWARDED` before it will record `RESPONSE_OBSERVED` for that call. An upstream response that arrives while the dispatch write is still in progress waits for that write. If the dispatch write does not commit, the response is not stored as `RESPONSE_OBSERVED` and is not forwarded as a successful result.

## Cancellation

`notifications/cancelled` is always forwarded upstream. When it names a pending `tools/call`, the row moves to `CANCEL_REQUESTED`. If the upstream replies anyway, that reply is not recorded as `RESPONSE_OBSERVED`: the client receives `-32603` / `EVIDENCE_NOT_RECORDED` and the row moves to `IN_DOUBT`, because a cancelled call is not treated as a confirmed completion (UD-15, kept in this release). The upstream's late response is withheld and not stored, so the operator has to establish the outcome elsewhere. `journal in-doubt` shows `cancel_requested: true` for such a call, and the last event is `TRANSPORT_LOST` or `RESTART_IN_DOUBT` after the `CANCEL_REQUESTED` event. A cancellation does not prove the side effect was cancelled.

## Evidence write failures

Seeing an upstream response and durably recording it are different. If the write that would store `RESPONSE_OBSERVED` with `RESPONSE_CONFIRMED` fails — disk full, `SQLITE_BUSY`, a constraint error, or any other `sqlite3.Error` — that transaction rolls back. The row is not left marked completed. The proxy then tries one conditional transition to `IN_DOUBT` with `TRANSPORT_LOST`. The client receives JSON-RPC `-32603` with `rewind_code` `EVIDENCE_NOT_RECORDED` and does not receive the upstream result. If the `IN_DOUBT` write also fails, the process still does not forward the result; it logs the second failure and stops the session. The same error is used when the post-dispatch `FORWARDED` write fails after the bytes were handed to the operating system: the call may have left the process, and it is not reported as completed.

## Diagnostics

Proxy messages are prefixed `rewind:` on stderr. Upstream stderr lines are prefixed `rewind: upstream stderr:`. Do not put secrets in contract files or in upstream arguments that would be copied into a process listing.
