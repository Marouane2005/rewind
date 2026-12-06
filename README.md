# REWIND

[![CI](https://github.com/Marouane2005/rewind/actions/workflows/ci.yml/badge.svg)](https://github.com/Marouane2005/rewind/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

REWIND is a transactional recovery and reconciliation proxy for MCP agents. It sits between an MCP client and one MCP server over stdio. Its long-term purpose is to preserve evidence about tool calls that may cause external side effects, so an uncertain outcome can be investigated instead of being blindly retried.

This repository is the MCP proxy (phase 1) with its durable journal (phase 2). It implements the stdio proxy, filesystem checks, strict contract loading, and a local, versioned, fenced SQLite journal. The journal can be migrated from version 1 to version 2, classifies tool calls that a crash left unfinished as `IN_DOUBT` when the proxy next starts, and states its durability limits plainly. It does not recover, retry, reconcile, or execute compensation.

Phase names: 0 research, 1 MCP proxy, 2 durable journal, 3 reconciliation, 4 deterministic chaos benchmark, 5 verified compensation, 6 release. Phase 2 is merged. Its acceptance record is [docs/PHASE_2_ACCEPTANCE.md](docs/PHASE_2_ACCEPTANCE.md). CI [run 47568194616](https://github.com/Marouane2005/rewind/actions/runs/47568194616) on `main` at 540d05b passed on all 7 jobs, including macOS arm64 and x86_64 (on Python 3.12). Linux-only tests are skipped on macOS and are not counted as passes.

REWIND does not provide exactly-once execution. A proxy cannot do that when the upstream system has no idempotency, lookup, or reconciliation support. If the outcome is not known, the journal state is `IN_DOUBT`.

This is not a production deployment and passing tests are not a production-readiness claim.

## Features

- **Stdio MCP proxy** pinned to protocol revision `2025-11-25`. Requests, responses, notifications, cancellation, progress, and server-initiated requests are relayed with JSON semantics preserved. Batches, malformed frames, reused ids, and oversized frames are rejected.
- **Contract gate for tool calls.** Every `tools/call` is checked against a YAML contract: the tool must be declared there and in the server's `tools/list`, arguments must match a JSON Schema (draft 2020-12), and optional rules in a bounded JSON logic subset must return `true`. Unknown tools are denied.
- **Write-ahead journal per tool call.** The intent is recorded before the call is forwarded, then `FORWARDED`, then `RESPONSE_OBSERVED` with a SHA-256 of the observed result. A lost upstream, failed write, or missed shutdown grace leaves the call `IN_DOUBT`, and the proxy never reports an unrecorded outcome as a success.
- **Business keys with explicit trust levels** (`UPSTREAM_ISSUED_ID`, `CONTRACT_DERIVED_KEY`, `CLIENT_SUPPLIED_KEY`, `CALL_ID_FALLBACK`), scoped as `tenant/server/tool/key` and stored on each row.
- **Fenced single writer.** A non-blocking `flock`, plus an epoch and token that are rechecked inside every `BEGIN IMMEDIATE` transaction. State changes are conditional and atomic with their event.
- **Schema integrity and versions.** An existing database is compared with the packaged schema for its version: inventory, canonical DDL fingerprints, columns, foreign keys, and indexes. A damaged database is refused, never rebuilt. New journals are schema version 2. A version 1 journal is upgraded only by the explicit `rewind journal migrate` command, after a mandatory verified backup, in one transaction. There is no downgrade.
- **Restart classification.** When `rewind proxy` starts on an existing journal, every call that an earlier process left in `INTENT_RECORDED`, `FORWARDED` or `CANCEL_REQUESTED` becomes `IN_DOUBT` with a `RESTART_IN_DOUBT` event, before the upstream starts. Nothing is re-sent, retried or resolved.
- **Durability and corruption handling.** `synchronous=FULL` is mandatory and read back, macOS also sets `fullfsync`, `PRAGMA quick_check` runs at `verify` and `proxy`, an orphan `-wal` file is never bootstrapped over, and every SQLite error becomes one `rewind:` line with exit 2 and no traceback. See [durability](docs/durability.md).
- **Filesystem allowlist.** Linux uses the directory descriptor's mount id from `/proc/self/fdinfo`. macOS uses `fstatfs` with an ABI-checked structure. Network and other unsupported filesystems are rejected.
- **Reports** in text, JSON, and Markdown.

## Requirements

- Python 3.11 or newer
- Linux or macOS
- A database directory on an allowed filesystem (see [platform support](docs/platform-support.md))

Windows is rejected.

## Install

```bash
git clone https://github.com/Marouane2005/rewind.git
cd rewind
python -m pip install -e ".[dev]"
```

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
rewind report schema --db ./rewind.sqlite --format text
rewind report schema --db ./rewind.sqlite --format json
rewind report schema --db ./rewind.sqlite --format markdown
rewind contract validate examples/contracts/echo.yaml
rewind fs check ./rewind.sqlite
```

Run `rewind COMMAND --help` for the options of one command.

`journal init` creates a new database (at schema version 2) or adopts an existing one. `journal migrate` upgrades a version 1 journal, writing a backup next to it first; see [migration](docs/migration.md). `rewind proxy` and `journal init` refuse a version 1 journal and name that command.

Opening an existing database acquires `<db>.lock` with a nonblocking exclusive flock and increments the fencing epoch. `verify` and `report schema` do that too. They are not side-effect-free reads.

A damaged existing database raises an error and is not deleted or recreated.

**Copy `<db>` together with `<db>-wal`.** The journal is the files `<db>`, `<db>-wal`, `<db>-shm` and `<db>.lock`. Committed records can exist only in the `-wal` file, so a copy of `<db>` alone can silently lose them. See [durability](docs/durability.md).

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

Unknown tools are denied. A mutating tool whose outcome cannot be verified must set `mutating_unverifiable: true` or the contract is rejected.

## Limitations

- No exactly-once execution. A proxy cannot provide that without upstream idempotency or reconciliation, and this build does not retry.
- No recovery engine, retry engine, reconciliation runtime, or compensation execution.
- No Streamable HTTP, SSE, dashboard, or multi-tenant control plane.
- Cancellation is forwarded. That does not prove the side effect was cancelled or rolled back.
- `CALL_ID_FALLBACK` records the JSON-RPC id. A new id for the same business payload is a different call. Phase 1 does not suppress duplicates or replay a stored result.
- A crash between the intent record and a completed response leaves a non-terminal row. The next `rewind proxy` start marks it `IN_DOUBT`. It does not decide what happened: the call may or may not have reached the upstream, and a killed proxy does not stop its upstream. Deciding is reconciliation (phase 3).
- Durability against power loss depends on the storage stack. REWIND sets `synchronous=FULL` (and `fullfsync` on macOS) and cannot tell whether a device honors flushes. The power-loss harness (P2-54) is optional and has not been run.
- Every open, including `journal verify` and `report schema`, increments the fencing epoch. Read-only inspection is deferred.
- No downgrade from schema version 2. A Phase 1 build reports a version 2 journal as damaged and does not modify it.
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
  journal/        schema (v2, frozen v1), bootstrap, migration and backup, integrity checks, fencing,
                  restart classification, SQLite error mapping, invariant report
  platform/       Linux mountinfo and Darwin fstatfs validation
tests/            unit, integration (in-memory sessions), and subprocess tests
examples/         contracts, an example MCP server, and a demo client
docs/             architecture, operations, schema, threat model, traceability
```

## Documentation

- [Architecture](docs/architecture.md): lifecycle, framing, journal flow
- [Operations](docs/operations.md): files, exit codes, restart classification, migration, epoch, shutdown, failure handling
- [Durability](docs/durability.md): what is and is not guaranteed, platform caveats, which files form the journal
- [Migration](docs/migration.md): upgrading a version 1 journal, the backup, no downgrade
- [Contract format](docs/contract-format.md)
- [Journal schema](docs/schema.md)
- [Platform support](docs/platform-support.md)
- [Threat model](docs/threat-model.md)
- [Phase 1 scope](docs/phase-1-scope.md), [acceptance](docs/PHASE_1_ACCEPTANCE.md), and [traceability](docs/traceability.md)
- Phase 2: [specification](docs/PHASE_2_SPEC.md), [test plan](docs/PHASE_2_TEST_PLAN.md), [architecture review](docs/PHASE_2_ARCHITECTURE_REVIEW.md), [acceptance record](docs/PHASE_2_ACCEPTANCE.md)
- [Developer guide](docs/developer.md)

## Development

```bash
python -m pip install -e ".[dev]"
python -m ruff check src tests examples
python -m ruff format --check src tests examples
python -m mypy
python -m pytest
```

The test suite is offline. It starts real subprocesses for the crash tests and takes about a minute and a half. The P2-50 test builds a small C library and skips without a C compiler. On Linux, `test_d11_live_overmount_rejects_hidden_descendant` needs unprivileged user namespaces and skips without them. See [docs/developer.md](docs/developer.md).

## Contributing

Issues and pull requests are welcome. Before opening a pull request:

1. Keep the change focused and explain the behaviour it changes.
2. Add or update tests. A change to journal states, contract semantics, or protocol handling needs a test that fails without it.
3. Run the commands under [Development](#development); CI runs the same checks on Linux and macOS.
4. Update the relevant page in `docs/` and the `Unreleased` section of [CHANGELOG.md](CHANGELOG.md).

Do not put real credentials in contracts, examples, or tests.

## License

Apache License 2.0. See [LICENSE](LICENSE).
