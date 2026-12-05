# Architecture

REWIND is a single-process stdio proxy plus a local SQLite journal. Phase 1 built the proxy and the fenced journal. Phase 2 made the journal durable and versioned: schema version 2, migration, restart classification, explicit durability settings and clean corruption handling.

```text
MCP client stdin/stdout
        |
        v
  rewind proxy
        |
        +--> upstream MCP server (subprocess, stdio)
        |
        +--> SQLite journal (WAL, fenced single writer)
```

The proxy is semantically transparent. It decodes each JSON-RPC frame and writes a new encoding. It does not aim for byte-for-byte identity.

## Protocol

The implementation is pinned to MCP revision `2025-11-25` and to newline-delimited stdio. Streamable HTTP and the older HTTP+SSE transport are out of scope.

Lifecycle:

1. The client sends `initialize` with `protocolVersion` `2025-11-25`.
2. The proxy forwards it. On a successful result with the same revision, `upstream_initialize_succeeded` becomes true.
3. The client sends `notifications/initialized`. The proxy does not synthesize that notification.
4. Tool discovery and ordinary calls wait until both flags are true.
5. `tools/list` and `tools/call` before that point return JSON-RPC `-32002`.

Internal discovery uses request ids `__rewind_int_<uuid4>`. Client ids with that prefix are rejected. Client `tools/list` is forwarded as-is and is not served from the discovery cache.

Discovery states are `UNINITIALIZED`, `DISCOVERING`, `VALID`, `STALE`, and `FAILED`. One discovery flight is shared with `asyncio.shield`. A generation counter drops a result if `notifications/tools/list_changed` arrives while it is in flight. Five invalidations in ten seconds fail discovery for the rest of the session.

## Framing

Frames are UTF-8 JSON objects separated by LF or CRLF. The size limit counts payload bytes after one delimiter is removed. The default limit is 10 MiB (`10485760`). An oversized frame stops that stream. The proxy does not scan ahead for the next newline.

Earlier complete frames in the same read are handled before the oversized frame. Bytes after it are discarded.

## Journal

The journal is opened before the pumps start. Schema creation and verification are described in [schema.md](schema.md). Every later mutation uses `Journal.write()`, which runs `BEGIN IMMEDIATE` and checks the fencing epoch, token, and lock inode in that transaction before changing data.

A tool call records intent before the bytes are written upstream, then marks `FORWARDED` after the write is accepted by the operating system, then `RESPONSE_OBSERVED` when a response arrives. A lost response becomes `IN_DOUBT`. REWIND does not retry and makes no exactly-once claim.

### Startup order

`rewind proxy` runs these steps in this order, and the upstream starts only after all of them succeed:

1. Validate the filesystem of the database directory.
2. Take the `flock` lease (a busy lock exits 2 at once).
3. Open the journal: configure and read back the PRAGMAs, refuse an orphan WAL, read the schema version (refuse version 1 with `MigrationRequiredError`, refuse a newer version), verify the schema exactly, run `quick_check`, and adopt the journal (new epoch, new fence token).
4. Classify orphaned rows: one fenced write that moves every `INTENT_RECORDED`, `FORWARDED` and `CANCEL_REQUESTED` row left by an earlier lease holder to `IN_DOUBT` and appends one `RESTART_IN_DOUBT` event for each. It only relabels. It must run before this session records its own transaction, because it treats every non-terminal row as orphaned.
5. Start the upstream, record this session's transaction and start the pumps.

`rewind journal verify`, `rewind report schema` and `rewind journal init` stop after step 3 and never classify. `rewind journal migrate` is a separate path: lease, mandatory backup, one migration transaction, verify as version 2.

### Source layout

- `journal/store.py`: `Journal` (open, adoption, fenced `write()`, state transitions, classification, status).
- `journal/migrate.py`, `journal/backup.py`: the version 1 to 2 migration and its backup.
- `journal/integrity.py`, `journal/canonical.py`, `journal/inventory.py`: exact schema verification per version.
- `journal/sqlerrors.py`: maps every SQLite error to a `RewindError` subclass with exit 2.
- `journal/invariants.py`: the report-only invariant check behind `journal verify`.

## Contracts

Contracts are YAML documents checked by a restricted loader and by Pydantic v2 models with extra fields forbidden. Tool arguments are checked with JSON Schema draft 2020-12 and a bounded JSON logic subset. Proxy-only `_rewind` metadata is validated and removed before the call is forwarded.

## Process exit

Downstream EOF closes the upstream stdin and drains pending replies for the grace period (default 2000 ms). Exit 0 means every forwarded client request completed. Otherwise each remaining id gets `-32014` and the process exits 1.

An unexpected upstream exit with pending requests emits `-32014`. An idle upstream exit logs to stderr, emits no invented JSON-RPC frame, and exits 1.
