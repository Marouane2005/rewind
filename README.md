# REWIND

[![CI](https://github.com/Marouane2005/rewind/actions/workflows/ci.yml/badge.svg)](https://github.com/Marouane2005/rewind/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

REWIND is a transactional recovery and reconciliation proxy for MCP agents. It sits between an MCP client and one MCP server over stdio. Its long-term purpose is to preserve evidence about tool calls that may cause external side effects, so an uncertain outcome can be investigated instead of being blindly retried.

This repository is the MCP proxy (phase 1) with its durable journal (phase 2), operator reconciliation (phase 3), a deterministic chaos benchmark (phase 4) that runs from a source checkout and is not part of the wheel, and operator-run verified compensation (phase 5). It implements the stdio proxy, filesystem checks, strict contract loading, and a local, versioned, fenced SQLite journal. The journal can be migrated from version 1, 2 or 3 to version 4, classifies tool calls that a crash left unfinished as `IN_DOUBT` when the proxy next starts, lets an operator record what they established about an `IN_DOUBT` call, lets an operator plan and run one compensating call for a call whose outcome is established, and states its durability limits plainly. It never recovers, retries or re-sends a call, never runs a compensation by itself, and never verifies an outcome itself.

Phase names: 0 research, 1 MCP proxy, 2 durable journal, 3 reconciliation, 4 deterministic chaos benchmark, 5 verified compensation, 6 release. Phases 1 to 5 are merged. Phase 1 was merged as pull requests #2 and #3 and Phase 2 as #4; Phase 3 is implemented and was merged as pull request #5; Phases 4 and 5 were merged as #6 and #7. Phase 6 (version 0.6.0) prepares the first release. What each phase delivers, and what it does not, is in [Status](#status).

REWIND does not provide exactly-once execution. A proxy cannot do that when the upstream system has no idempotency, lookup, or reconciliation support. If the outcome is not known, the journal state is `IN_DOUBT`.

This is not a production deployment and passing tests are not a production-readiness claim.

## Status

Version 0.6.0 is a release candidate. It has not been tagged and is not published: there is no package on PyPI and no GitHub release yet. The release steps are an owner action, written down in [docs/release.md](docs/release.md). It is not 1.0.0, for the reasons in [docs/PHASE_6_SPEC.md](docs/PHASE_6_SPEC.md) section 6.

| Phase | What it delivers | Version | Pull request | Acceptance record |
| --- | --- | --- | --- | --- |
| 1 | Stdio MCP proxy, YAML contract gate, write-ahead journal row per tool call, filesystem allowlist | 0.1.0 | #2, #3 (hardening) | [PHASE_1_ACCEPTANCE.md](docs/PHASE_1_ACCEPTANCE.md) |
| 2 | Durable journal: schema versions, fencing epoch and token, verified backup and migration, restart classification to `IN_DOUBT`, integrity refusal | 0.2.0 | #4 | [PHASE_2_ACCEPTANCE.md](docs/PHASE_2_ACCEPTANCE.md) |
| 3 | Operator reconciliation: `journal in-doubt`, `journal resolve`, `report reconciliation`; append-only resolutions | 0.3.0 | #5 | [PHASE_3_ACCEPTANCE.md](docs/PHASE_3_ACCEPTANCE.md) |
| 4 | Deterministic chaos benchmark (source checkout only, not in the wheel) | 0.4.0 | #6 | [PHASE_4_ACCEPTANCE.md](docs/PHASE_4_ACCEPTANCE.md) |
| 5 | Operator-run verified compensation, schema version 4 | 0.5.0 | #7 | [PHASE_5_ACCEPTANCE.md](docs/PHASE_5_ACCEPTANCE.md) |
| 6 | Release readiness: complete package metadata, a wheel that carries every schema file, a tag-triggered release workflow with PyPI trusted publishing, security and contributing guides; fixes for a missing `schema_v3.sql` in the wheel and for deeply nested messages that escaped the parser, the encoder or the hash | 0.6.0 | not merged yet | [PHASE_6_ACCEPTANCE.md](docs/PHASE_6_ACCEPTANCE.md) |

What this means and what it does not:

- REWIND does not provide exactly-once execution, in this or any phase. It never retries or re-sends a call and never runs a compensation by itself. An outcome that REWIND did not observe and record stays `IN_DOUBT` (or `COMPENSATION_IN_DOUBT`) until an operator records evidence, and even then REWIND says it has not verified the outcome.
- Every upstream in the test suite is a local cooperative fake. No test shows the effect of a call or a compensation on a real system.
- The acceptance records give the local Linux results. macOS and the other Python versions ran only in CI on each phase's pull request; the Phase 3 to 5 records cite that as "see the PR's CI run" without a run id. The power-loss harness has never run, and every open still raises the fencing epoch (UD-13). The full list is under [Limitations](#limitations).

## Features

- **Stdio MCP proxy** pinned to protocol revision `2025-11-25`. Requests, responses, notifications, cancellation, progress, and server-initiated requests are relayed with JSON semantics preserved. Batches, malformed frames, reused ids, and oversized frames are rejected.
- **Contract gate for tool calls.** Every `tools/call` is checked against a YAML contract: the tool must be declared there and in the server's `tools/list`, arguments must match a JSON Schema (draft 2020-12), and optional rules in a bounded JSON logic subset must return `true`. Unknown tools are denied.
- **Write-ahead journal per tool call.** The intent is recorded before the call is forwarded, then `FORWARDED`, then `RESPONSE_OBSERVED` with a SHA-256 of the observed result. A lost upstream, failed write, or missed shutdown grace leaves the call `IN_DOUBT`, and the proxy never reports an unrecorded outcome as a success.
- **Business keys with explicit trust levels** (`UPSTREAM_ISSUED_ID`, `CONTRACT_DERIVED_KEY`, `CLIENT_SUPPLIED_KEY`, `CALL_ID_FALLBACK`), scoped as `tenant/server/tool/key` and stored on each row.
- **Fenced single writer.** A non-blocking `flock`, plus an epoch and token that are rechecked inside every `BEGIN IMMEDIATE` transaction. State changes are conditional and atomic with their event.
- **Schema integrity and versions.** An existing database is compared with the packaged schema for its version: inventory, canonical DDL fingerprints, columns, foreign keys, and indexes. A damaged database is refused, never rebuilt. New journals are schema version 4. A version 1, 2 or 3 journal is upgraded only by the explicit `rewind journal migrate` command, after a mandatory verified backup, in one transaction. There is no downgrade.
- **Restart classification.** When `rewind proxy` starts on an existing journal, every call that an earlier process left in `INTENT_RECORDED`, `FORWARDED` or `CANCEL_REQUESTED` becomes `IN_DOUBT` with a `RESTART_IN_DOUBT` event, before the upstream starts. A compensation that an earlier process left dispatched becomes `COMPENSATION_IN_DOUBT` in the same way. Nothing is re-sent, retried or resolved.
- **Operator reconciliation.** `rewind journal in-doubt` lists `IN_DOUBT` calls, `rewind journal resolve` records the operator's decision (`CONFIRMED_APPLIED`, `CONFIRMED_NOT_APPLIED` or `ACCEPTED_UNKNOWN`, with evidence and a note) as one append-only resolution row plus one `OPERATOR_RESOLVED` event, and `rewind report reconciliation` counts and lists them. The call stays `IN_DOUBT`; nothing is sent, retried or compensated; every output says REWIND has not verified any outcome. A wrong decision is superseded with `--supersede`, never edited. `journal verify` checks the resolution invariants I13 to I16. See [operations](docs/operations.md#reconciling-an-in_doubt-call).
- **Operator-run verified compensation.** A contract may give a mutating tool a `compensation` block naming the tool that undoes it, how to build its arguments (`path`, `const` or bounded JSON logic) and how to read its reply (`success_rule`, optional monetary amounts in integer minor units). `rewind compensation plan` checks the operator's source file against the journal's hashes and records a plan; `rewind compensation run` records the intent durably, then sends exactly one compensating `tools/call` and records the reply as `COMPLETE`, `PARTIAL` or `FAILED` as reported by the upstream, or `COMPENSATION_IN_DOUBT` when no reply was observed and recorded. It is never re-sent or retried. `rewind compensation resolve` and `rewind compensation supplement` record what an operator established, `rewind compensation list` and `rewind report compensation` show effective status and per-currency totals, and `journal verify` checks invariants I17 to I24. Nothing runs by itself: the proxy never reads the block. See [operations](docs/operations.md#running-a-compensation).
- **Durability and corruption handling.** `synchronous=FULL` is mandatory and read back, macOS also sets `fullfsync`, `PRAGMA quick_check` runs at `verify` and `proxy`, an orphan `-wal` file is never bootstrapped over, and every SQLite error becomes one `rewind:` line with exit 2 and no traceback. See [durability](docs/durability.md).
- **Filesystem allowlist.** Linux uses the directory descriptor's mount id from `/proc/self/fdinfo`. macOS uses `fstatfs` with an ABI-checked structure. Network and other unsupported filesystems are rejected.
- **Deterministic chaos benchmark** (`python -m benchmarks.chaos`, source checkout only). It runs the real proxy against a local cooperative fake upstream under a seeded list of injected faults (kills at every crash point, upstream exit, malformed frames, held and cancelled calls, injected journal errors, repeated restarts, resolutions), then counts violations from evidence the proxy did not write. The same seed gives the same instances and the same outcome digest. A clean run means no violation was observed in those scenarios; it is not a proof, a score or an exactly-once claim. See [docs/benchmark.md](docs/benchmark.md).
- **Reports** in text, JSON, and Markdown.

## Requirements

- Python 3.11 or newer
- Linux or macOS
- A database directory on an allowed filesystem (see [platform support](docs/platform-support.md))

Windows is rejected.

## Install

REWIND is not on PyPI yet (see [Status](#status)). Install it from a clone:

```bash
git clone https://github.com/Marouane2005/rewind.git
cd rewind
python -m pip install -e ".[dev]"
```

For a plain install without the development tools, use `python -m pip install .`, or build a wheel with `python -m build` and install the file from `dist/`.

The command-line program is `rewind`; `python -m rewind` is equivalent.

## Quick start

The repository includes a small stdlib-only MCP server, [`examples/echo_server.py`](examples/echo_server.py), that matches [`examples/contracts/echo.yaml`](examples/contracts/echo.yaml). The demo client starts the proxy in front of it, performs the MCP handshake, makes one allowed call and one call the contract rejects, then prints the journal:

```bash
python examples/demo_client.py
```

```text
>>> {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "hi"}}}
<<< {"jsonrpc": "2.0", "id": 3, "result": {"content": [{"type": "text", "text": "hi"}], "isError": false}}
>>> {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "echo", "arguments": {"txt": "x"}}}
<<< {"jsonrpc": "2.0", "id": 4, "error": {"code": -32010, "message": "Contract validation failed", "data": {"rewind_code": "CONTRACT_FAILED", "category": "CLIENT_PROTOCOL"}}}
proxy exited with 0

tool_calls:
  id=3 tool=echo state=RESPONSE_OBSERVED trust=CALL_ID_FALLBACK
journal_events:
  seq=1 INTENT_RECORDED evidence=None
  seq=2 FORWARDED evidence=None
  seq=3 RESPONSE_OBSERVED evidence=RESPONSE_CONFIRMED
```

The rejected call never reached the server and left no journal row.

## Run a proxy

```bash
rewind proxy \
  --db ./rewind.sqlite \
  --contract examples/contracts/echo.yaml \
  --upstream python examples/echo_server.py
```

Point an MCP client at that command instead of at the server. Stdout is reserved for newline-delimited JSON-RPC. Diagnostics go to stderr, prefixed `rewind:`. The pinned protocol revision is `2025-11-25`.

`--upstream` must be the last option. Everything after it is the server command.

### Environment

By default the upstream process inherits the proxy's environment.

`--replace-env` replaces that environment instead of merging it. Pair it with one or more `--env KEY=VALUE` entries. Variables that are not listed are absent, including `PATH`, unless you include them. `--env` without `--replace-env` is an error.

```bash
rewind proxy --db ./rewind.sqlite --contract examples/contracts/echo.yaml \
  --replace-env --env PATH=/usr/bin:/bin --env LANG=C.UTF-8 \
  --upstream "$(command -v python3)" examples/echo_server.py
```

Because `PATH` is replaced too, give the server command as an absolute path or make sure it is on the `PATH` you pass.

### Other proxy options

| Option | Default | Meaning |
| --- | --- | --- |
| `--allow-tmpfs` | off | Allow a `tmpfs` database directory |
| `--max-frame-bytes` | 10485760 | Maximum UTF-8 JSON payload per frame |
| `--shutdown-grace-ms` | 2000 | How long to drain replies after downstream EOF |
| `--discovery-timeout-ms` | 5000 | Internal `tools/list` budget |
| `--max-discovery-pages` | 50 | Internal discovery page cap |

REWIND reads no configuration files or environment variables of its own; everything is a command-line option. Exit codes are listed in [docs/operations.md](docs/operations.md#startup).

## Journal and reports

```bash
rewind journal init --db ./rewind.sqlite
rewind journal verify --db ./rewind.sqlite
rewind journal migrate --db ./rewind.sqlite
rewind journal in-doubt --db ./rewind.sqlite [--include-resolved] [--format text|json|markdown]
rewind journal resolve CALL_ID --db ./rewind.sqlite --tx TX_ID --decision CONFIRMED_NOT_APPLIED \
    --evidence EXTERNALLY_RECONCILED --note "checked the upstream ledger by hand" [--supersede]
rewind report reconciliation --db ./rewind.sqlite --format text
rewind compensation plan CALL_ID --db ./rewind.sqlite --tx TX_ID --contract ./contract.yaml --source ./source.json
rewind compensation run COMPENSATION_ID --db ./rewind.sqlite --contract ./contract.yaml --source ./source.json \
    [--timeout-ms N] --upstream python3 server.py
rewind compensation resolve COMPENSATION_ID --db ./rewind.sqlite --decision COMP_CONFIRMED_FAILED \
    --evidence EXTERNALLY_RECONCILED --note "the provider shows no refund"
rewind compensation supplement COMPENSATION_ID --db ./rewind.sqlite --amount-minor 600 \
    --evidence EXTERNALLY_RECONCILED --note "remainder refunded by hand"
rewind compensation list --db ./rewind.sqlite [--call CALL_ID --tx TX_ID] [--format text|json|markdown]
rewind report compensation --db ./rewind.sqlite --format markdown
rewind report schema --db ./rewind.sqlite --format text
rewind report schema --db ./rewind.sqlite --format json
rewind report schema --db ./rewind.sqlite --format markdown
rewind contract validate examples/contracts/echo.yaml
rewind fs check ./rewind.sqlite
```

Run `rewind COMMAND --help` for the options of one command.

`journal init` creates a new database (at schema version 4) or adopts an existing one. `journal migrate` upgrades a version 1, 2 or 3 journal, writing a backup next to it first; see [migration](docs/migration.md). `rewind proxy`, `journal init`, `journal in-doubt`, `journal resolve`, `report reconciliation`, `report compensation` and every `compensation` command refuse a version 1, 2 or 3 journal and name that command. `compensation run` exits 0 when the compensation is complete, 1 when it ran and is partial, failed or in doubt, and 2 when it was refused before anything was recorded or sent.

Opening an existing database acquires `<db>.lock` with a nonblocking exclusive flock and increments the fencing epoch. `verify`, `report schema`, `journal in-doubt`, `journal resolve`, `report reconciliation` and the compensation commands do that too, so none of them runs while a proxy holds the lock. They are not side-effect-free reads.

A damaged existing database raises an error and is not deleted or recreated.

**Copy `<db>` together with `<db>-wal`.** The journal is the files `<db>`, `<db>-wal`, `<db>-shm` and `<db>.lock`. Committed records can exist only in the `-wal` file, so a copy of `<db>` alone can silently lose them. See [durability](docs/durability.md).

## Chaos benchmark

```bash
python -m benchmarks.chaos --seed 4 --scenarios ci --list          # print the instances and the digest, run nothing
python -m benchmarks.chaos --seed 4 --scenarios ci --out /tmp/chaos.json   # run, write chaos.json and chaos.md
```

`--scenarios` takes `all`, `ci`, or a comma list of families and template ids. An existing `--out` is refused unless `--force`. Exit code 0 means every executed instance passed, 1 a violation or an expectation mismatch, 2 a usage error or a harness error. The benchmark claims nothing beyond the scenarios it ran: REWIND makes no exactly-once claim, and latency is shown for information only. How to read each number, and what it does not prove, is in [docs/benchmark.md](docs/benchmark.md). The specification and test plan are [docs/PHASE_4_SPEC.md](docs/PHASE_4_SPEC.md) and [docs/PHASE_4_TEST_PLAN.md](docs/PHASE_4_TEST_PLAN.md).

## Contracts

Example contracts live in `examples/contracts/`. They contain no real secrets. The contract format, business-key trust levels, JSON logic subset, and redaction grammar are described in [docs/contract-format.md](docs/contract-format.md).

```yaml
contract_version: 1
server_name: example-orders
tools:
  - name: create_order
    operation: create
    effect: mutating
    verification: verifiable
    mutating_unverifiable: false
    business_key: {trust: CONTRACT_DERIVED_KEY, fields: [order_id]}
    input_schema:
      type: object
      required: [order_id, amount]
      properties:
        order_id: {type: string}
        amount: {type: integer, minimum: 1}
    rules:
      - {">": [{"var": "input.amount"}, 0]}
```

Unknown tools are denied. A mutating tool whose outcome cannot be verified must set `mutating_unverifiable: true` or the contract is rejected. An optional `compensation` block on a tool is described in [docs/contract-format.md](docs/contract-format.md#compensation).

## Limitations

- No exactly-once execution. A proxy cannot provide that without upstream idempotency or reconciliation, and this build does not retry.
- No recovery engine, retry engine, automatic reconciliation, or automatic compensation. Reconciliation is an operator recording evidence; REWIND never probes an upstream, replays a call, or reclassifies a resolved one. `CONFIRMED_NOT_APPLIED` is a record, not permission to re-send. A compensation runs only on an explicit `rewind compensation run`, sends at most one request, and its `COMPLETE` means the upstream's reply matched the contract's rule, not that REWIND saw the world change. `FAILED` means the upstream reported failure. REWIND records minor-unit integers and moves no money.
- `rewind compensation plan` and `run` need the original call's input and result from the operator (`--source`), because the journal stores only their hashes.
- No Streamable HTTP, SSE, dashboard, or multi-tenant control plane.
- Cancellation is forwarded. That does not prove the side effect was cancelled or rolled back.
- `CALL_ID_FALLBACK` records the JSON-RPC id. A new id for the same business payload is a different call. Phase 1 does not suppress duplicates or replay a stored result.
- A crash between the intent record and a completed response leaves a non-terminal row. The next `rewind proxy` start marks it `IN_DOUBT`. It does not decide what happened: the call may or may not have reached the upstream, and a killed proxy does not stop its upstream. An operator can record a decision with `rewind journal resolve`; the call itself stays `IN_DOUBT`.
- Durability against power loss depends on the storage stack. REWIND sets `synchronous=FULL` (and `fullfsync` on macOS) and cannot tell whether a device honors flushes. The power-loss harness (P2-54) is optional and has not been run.
- Every open, including `journal verify`, `report schema` and the reconciliation commands, increments the fencing epoch (UD-13). Read-only inspection is deferred.
- UD-15 is kept: a response that arrives after `notifications/cancelled` is withheld (the client gets `-32603` / `EVIDENCE_NOT_RECORDED`) and the call becomes `IN_DOUBT`. The late response is not stored, so the operator must establish the outcome elsewhere. `journal in-doubt` shows `cancel_requested: true` for such a call.
- The chaos benchmark is a local, cooperative, single-machine harness. A report with zero violations means none was observed in the scenarios that ran, on that OS, Python and commit. The real disk-full scenario is not run (it is listed as `not_run` in every report that selects it), no power loss is injected, and the benchmark reports no external-outcome accuracy because REWIND classifies no external outcome.
- A resolution cannot be deleted. It can only be superseded; both rows stay. A direct SQL writer can bypass the write path, which is why `journal verify` checks I13 to I16.
- No downgrade from schema version 4. A Phase 3 or Phase 4 build refuses a version 4 journal, a Phase 2 build refuses a version 3 journal and a Phase 1 build reports a version 3 journal as damaged. None of them modifies it.
- The Phase 2 tests passed in CI on Linux (Python 3.11, 3.12, 3.13), macOS arm64 and macOS x86_64 (Python 3.12 only on macOS). 14 Linux-only tests are skipped on macOS by design. The CI evidence does not record the measured `F_FULLFSYNC` cost, and no power-loss test has been run.
- Semantic JSON transparency is required. Byte-for-byte transparency is not, because frames are decoded and re-serialized.
- The single-writer fence protects processes that use this library. A program that writes the SQLite file directly bypasses it. Database and lock files are created mode `0600`.
- An upstream response is not a completed journal record until `RESPONSE_OBSERVED` commits with its evidence. A failed evidence write is reported as `-32603` / `EVIDENCE_NOT_RECORDED` and the row stays non-terminal (`IN_DOUBT` when that follow-up write commits).
- CI runs `ubuntu-latest` (x86_64), `macos-15` (arm64), and `macos-15-intel` (x86_64). Live macOS `fstatfs` runs on the two macOS jobs and is skipped on Linux. A pass on one architecture is not a pass on the other.
- P1–P9, P11–P21, and D1–D6 are UNRESOLVED / SPECIFICATION DETAIL MISSING.

## Project structure

```text
src/rewind/
  cli.py          the `rewind` command
  proxy/          stdio session, framing, tool discovery
  contracts/      YAML loader, models, JSON logic, redaction, business keys
  journal/        schema (v4, frozen v3, v2 and v1), bootstrap, migration and backup, integrity checks, fencing,
                  restart classification, resolutions, compensations and read queries, SQLite error mapping,
                  invariant report
  compensation/   request derivation, reply classification and the one-shot `compensation run` runner
  platform/       Linux mountinfo and Darwin fstatfs validation
tests/            unit, integration (in-memory sessions), subprocess tests, and tests of the benchmark itself
benchmarks/       the deterministic chaos benchmark (outside the wheel); committed reports go in benchmarks/reports/
examples/         contracts, an example MCP server, and a demo client
docs/             architecture, operations, schema, threat model, traceability
```

## Documentation

- [Architecture](docs/architecture.md): lifecycle, framing, journal flow
- [Operations](docs/operations.md): files, exit codes, restart classification, reconciling an `IN_DOUBT` call, running a compensation, migration, epoch, shutdown, failure handling
- [Durability](docs/durability.md): what is and is not guaranteed, platform caveats, which files form the journal
- [Migration](docs/migration.md): upgrading a version 1, 2 or 3 journal to 4, the backup, no downgrade
- [Contract format](docs/contract-format.md)
- [Journal schema](docs/schema.md)
- [Platform support](docs/platform-support.md)
- [Threat model](docs/threat-model.md)
- [Phase 1 scope](docs/phase-1-scope.md), [acceptance](docs/PHASE_1_ACCEPTANCE.md), and [traceability](docs/traceability.md)
- Phase 2: [specification](docs/PHASE_2_SPEC.md), [test plan](docs/PHASE_2_TEST_PLAN.md), [architecture review](docs/PHASE_2_ARCHITECTURE_REVIEW.md), [acceptance record](docs/PHASE_2_ACCEPTANCE.md)
- Phase 3: [specification](docs/PHASE_3_SPEC.md), [test plan](docs/PHASE_3_TEST_PLAN.md), [acceptance record](docs/PHASE_3_ACCEPTANCE.md)
- Phase 4: [specification](docs/PHASE_4_SPEC.md), [test plan](docs/PHASE_4_TEST_PLAN.md), [acceptance record](docs/PHASE_4_ACCEPTANCE.md), and [how to run and read the benchmark](docs/benchmark.md)
- Phase 5: [specification](docs/PHASE_5_SPEC.md), [test plan](docs/PHASE_5_TEST_PLAN.md), [acceptance record](docs/PHASE_5_ACCEPTANCE.md), and the [operator compensation walkthrough](docs/operations.md#running-a-compensation)
- Phase 6: [specification](docs/PHASE_6_SPEC.md), [acceptance record](docs/PHASE_6_ACCEPTANCE.md), and the [release checklist](docs/release.md)
- [Developer guide](docs/developer.md)
- [Security policy](SECURITY.md) and [contributing guide](CONTRIBUTING.md)

## Development

```bash
python -m pip install -e ".[dev]"
python -m ruff check src tests examples benchmarks
python -m ruff format --check src tests examples benchmarks
python -m mypy
python -m pytest
```

The test suite is offline. It starts real subprocesses for the crash tests and takes about ten minutes on the Linux development machine (9 min 26 s in the final Phase 6 run, Python 3.13), much of it real-subprocess tests of the benchmark and the compensation commands. The P2-50 test builds a small C library and skips without a C compiler. On Linux, `test_d11_live_overmount_rejects_hidden_descendant` needs unprivileged user namespaces and skips without them. See [docs/developer.md](docs/developer.md).

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) has the setup, the four checks every change must pass, and the product rules a change must keep. Report a vulnerability privately as described in [SECURITY.md](SECURITY.md), not in a public issue.

Do not put real credentials in contracts, examples, or tests.

## License

Apache License 2.0. See [LICENSE](LICENSE).
