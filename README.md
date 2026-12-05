# REWIND

[![CI](https://github.com/Marouane2005/rewind/actions/workflows/ci.yml/badge.svg)](https://github.com/Marouane2005/rewind/actions/workflows/ci.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

REWIND is a transactional recovery and reconciliation proxy for MCP agents. It sits between an MCP client and one MCP server over stdio. Its long-term purpose is to preserve evidence about tool calls that may cause external side effects, so an uncertain outcome can be investigated instead of being blindly retried.

This repository is the MCP proxy (phase 1). It implements the stdio proxy, filesystem checks, the local fenced SQLite journal that the proxy uses, and strict contract loading. It does not recover, retry, reconcile, or execute compensation.

Phase names: 0 research, 1 MCP proxy, 2 durable journal, 3 reconciliation, 4 deterministic chaos benchmark, 5 verified compensation, 6 release. Phase 2 has not started.

REWIND does not provide exactly-once execution. A proxy cannot do that when the upstream system has no idempotency, lookup, or reconciliation support. If the outcome is not known, the journal state is `IN_DOUBT`.

Phase 1 is not a production deployment and passing tests are not a production-readiness claim.

## Features

- **Stdio MCP proxy** pinned to protocol revision `2025-11-25`. Requests, responses, notifications, cancellation, progress, and server-initiated requests are relayed with JSON semantics preserved. Batches, malformed frames, reused ids, and oversized frames are rejected.
- **Contract gate for tool calls.** Every `tools/call` is checked against a YAML contract: the tool must be declared there and in the server's `tools/list`, arguments must match a JSON Schema (draft 2020-12), and optional rules in a bounded JSON logic subset must return `true`. Unknown tools are denied.
- **Write-ahead journal per tool call.** The intent is recorded before the call is forwarded, then `FORWARDED`, then `RESPONSE_OBSERVED` with a SHA-256 of the observed result. A lost upstream, failed write, or missed shutdown grace leaves the call `IN_DOUBT`, and the proxy never reports an unrecorded outcome as a success.
- **Business keys with explicit trust levels** (`UPSTREAM_ISSUED_ID`, `CONTRACT_DERIVED_KEY`, `CLIENT_SUPPLIED_KEY`, `CALL_ID_FALLBACK`), scoped as `tenant/server/tool/key` and stored on each row.
- **Fenced single writer.** A non-blocking `flock`, plus an epoch and token that are rechecked inside every `BEGIN IMMEDIATE` transaction. State changes are conditional and atomic with their event.
- **Schema integrity.** An existing database is compared with the packaged schema: inventory, canonical DDL fingerprints, columns, foreign keys, and indexes. A damaged database is refused, never rebuilt.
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
rewind report schema --db ./rewind.sqlite --format text
rewind report schema --db ./rewind.sqlite --format json
rewind report schema --db ./rewind.sqlite --format markdown
rewind contract validate examples/contracts/echo.yaml
rewind fs check ./rewind.sqlite
```

Run `rewind COMMAND --help` for the options of one command.

`journal init` creates a new database or adopts an existing one. Opening an existing database acquires `<db>.lock` with a nonblocking exclusive flock and increments the fencing epoch. `verify` and `report schema` do that too. They are not side-effect-free reads.

A damaged existing database raises an error and is not deleted or recreated.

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
- A crash between the intent record and a completed response can leave a non-terminal row. Phase 1 will not decide that row for you.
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
  journal/        schema.sql, bootstrap, integrity checks, fencing
  platform/       Linux mountinfo and Darwin fstatfs validation
tests/            unit, integration (in-memory sessions), and subprocess tests
examples/         contracts, an example MCP server, and a demo client
docs/             architecture, operations, schema, threat model, traceability
```

## Documentation

- [Architecture](docs/architecture.md): lifecycle, framing, journal flow
- [Operations](docs/operations.md): files, exit codes, epoch, shutdown, failure handling
- [Contract format](docs/contract-format.md)
- [Journal schema](docs/schema.md)
- [Platform support](docs/platform-support.md)
- [Threat model](docs/threat-model.md)
- [Phase 1 scope](docs/phase-1-scope.md), [acceptance](docs/PHASE_1_ACCEPTANCE.md), and [traceability](docs/traceability.md)
- [Developer guide](docs/developer.md)

## Development

```bash
python -m pip install -e ".[dev]"
python -m ruff check src tests examples
python -m ruff format --check src tests examples
python -m mypy
python -m pytest
```

The test suite is offline and finishes in about ten seconds. On Linux, `test_d11_live_overmount_rejects_hidden_descendant` needs unprivileged user namespaces and skips without them. See [docs/developer.md](docs/developer.md).

## Contributing

Issues and pull requests are welcome. Before opening a pull request:

1. Keep the change focused and explain the behaviour it changes.
2. Add or update tests. A change to journal states, contract semantics, or protocol handling needs a test that fails without it.
3. Run the commands under [Development](#development); CI runs the same checks on Linux and macOS.
4. Update the relevant page in `docs/` and the `Unreleased` section of [CHANGELOG.md](CHANGELOG.md).

Do not put real credentials in contracts, examples, or tests.

## License

Apache License 2.0. See [LICENSE](LICENSE).
