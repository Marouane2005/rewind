"""The upstream runner of ``rewind compensation run`` (Phase 5 spec P5-R10 and P5-R11).

One upstream process, one handshake, one discovery, then exactly one ``tools/call``. Nothing in this module
loops over the call or sends it a second time, in any branch: a response that was not observed and recorded
leaves the compensation ``IN_DOUBT``. The journal writes of the sequence (intent, forwarded, outcome or lost)
are made here, in that order, and each one is its own fenced ``Journal`` transaction.

Failures before the intent is recorded are refusals (``CompensationRefusedError``): nothing was sent and
nothing was written. Failures after it are never exceptions to the caller; they become a ``RunResult``.
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from rewind import MCP_PROTOCOL_VERSION, __version__
from rewind.compensation.classify import Classification, classify_response
from rewind.compensation.hashing import canonical_sha256
from rewind.constants import (
    DEFAULT_DISCOVERY_TIMEOUT_MS,
    DEFAULT_MAX_DISCOVERY_PAGES,
    DEFAULT_MAX_FRAME_BYTES,
    DEFAULT_SHUTDOWN_GRACE_MS,
)
from rewind.errors import CompensationRefusedError, RewindError
from rewind.journal.compensations import PreparedRun
from rewind.journal.store import Journal
from rewind.proxy.discovery import DiscoveryController, DiscoveryFailed
from rewind.proxy.framing import Frame, FrameDecoder, encode_frame
from rewind.proxy.jsonrpc import parse_frame

DEFAULT_CALL_TIMEOUT_MS = 30_000
MAX_CALL_TIMEOUT_MS = 600_000
_READ_SIZE = 65_536


@dataclass(frozen=True)
class RunnerConfig:
    max_frame_bytes: int = DEFAULT_MAX_FRAME_BYTES
    shutdown_grace_ms: int = DEFAULT_SHUTDOWN_GRACE_MS
    discovery_timeout_ms: int = DEFAULT_DISCOVERY_TIMEOUT_MS
    max_discovery_pages: int = DEFAULT_MAX_DISCOVERY_PAGES
    call_timeout_ms: int = DEFAULT_CALL_TIMEOUT_MS


@dataclass(frozen=True)
class RunResult:
    """What ``run`` established.

    ``observed``: a response was classified and its outcome durably recorded.
    ``lost``: no recorded response; the row is ``COMPENSATION_IN_DOUBT`` with a ``TRANSPORT_LOST`` event.
    ``unrecorded``: the evidence write itself failed; the next open classifies the row (P5-R12).
    """

    kind: Literal["observed", "lost", "unrecorded"]
    classification: Classification | None = None
    reason: str = ""


class ResponseLost(Exception):
    """The reply to the one ``tools/call`` was not observed (timeout, exit, EOF or a malformed frame)."""


class _Upstream:
    def __init__(self, process: asyncio.subprocess.Process, max_frame_bytes: int) -> None:
        self.process = process
        self.decoder = FrameDecoder(max_frame_bytes)
        self.max_frame_bytes = max_frame_bytes
        self.queue: list[bytes] = []
        self.eof = False

    @classmethod
    async def start(cls, command: list[str], environment: dict[str, str] | None, max_frame_bytes: int) -> _Upstream:
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=environment,
            )
        except OSError as exc:
            raise CompensationRefusedError(f"failed to start the upstream: {exc.strerror or exc}") from exc
        return cls(process, max_frame_bytes)

    async def send(self, message: dict[str, Any]) -> bool:
        frame = encode_frame(message, self.max_frame_bytes)
        stdin = self.process.stdin
        if frame is None or stdin is None:
            return False
        try:
            stdin.write(frame)
            await stdin.drain()
        except (BrokenPipeError, ConnectionResetError, RuntimeError, OSError):
            return False
        return True

    async def next_payload(self, deadline: float) -> bytes:
        """The next frame payload; ``ResponseLost`` on timeout, EOF, an oversized frame or a read error."""

        stdout = self.process.stdout
        assert stdout is not None
        while not self.queue:
            if self.eof:
                raise ResponseLost("the upstream closed its output")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ResponseLost("the upstream did not reply before the timeout")
            try:
                data = await asyncio.wait_for(stdout.read(_READ_SIZE), timeout=remaining)
            except TimeoutError:
                raise ResponseLost("the upstream did not reply before the timeout") from None
            except (OSError, ValueError):
                raise ResponseLost("the upstream output could not be read") from None
            if data == b"":
                self.eof = True
                if self.decoder.finish() is not None:
                    raise ResponseLost("the upstream sent an incomplete or oversized frame")
                continue
            for decoded in self.decoder.feed(data):
                if not isinstance(decoded, Frame):
                    raise ResponseLost("the upstream sent an oversized frame")
                self.queue.append(decoded.payload)
        return self.queue.pop(0)

    async def request(self, method: str, params: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        """Send one request and return the response with the same id. Other frames are ignored."""

        request_id = f"__rewind_comp_{uuid.uuid4()}"
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params:
            message["params"] = params
        if not await self.send(message):
            raise ResponseLost("the request could not be written to the upstream")
        return await self.wait_for_response(request_id, time.monotonic() + timeout_s)

    async def wait_for_response(self, request_id: str, deadline: float) -> dict[str, Any]:
        while True:
            payload = await self.next_payload(deadline)
            try:
                kind, value = parse_frame(payload)
            except RecursionError:
                # Valid JSON nested deeper than the interpreter can decode: unreadable, so not observed.
                raise ResponseLost("the upstream sent a frame nested too deeply to read") from None
            if kind == "response":
                if value.get("id") == request_id:
                    return value  # type: ignore[no-any-return]
                continue
            if kind == "request" and value.get("method") == "ping":
                await self.send({"jsonrpc": "2.0", "id": value["id"], "result": {}})
                continue
            if kind in {"notification", "request"}:
                continue
            raise ResponseLost("the upstream sent a malformed frame")

    async def close(self, grace_ms: int) -> None:
        """Close stdin, give the upstream the grace period to exit, then terminate it. Reads nothing more."""

        process = self.process
        if process.stdin is not None and not process.stdin.is_closing():
            process.stdin.close()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, RuntimeError, OSError):
                await process.stdin.wait_closed()
        if process.returncode is None:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(process.wait(), timeout=grace_ms / 1000)
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=1)
            except TimeoutError:
                process.kill()
                await process.wait()


async def await_response(upstream: _Upstream, request_id: str, timeout_s: float) -> dict[str, Any]:
    """Wait for the reply to the one ``tools/call`` (a crash-point seam: it is called after the bytes are written)."""

    return await upstream.wait_for_response(request_id, time.monotonic() + timeout_s)


async def _handshake(upstream: _Upstream, tool: str, config: RunnerConfig) -> None:
    timeout_s = config.discovery_timeout_ms / 1000
    try:
        init = await upstream.request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "rewind-compensation", "version": __version__},
            },
            timeout_s,
        )
        result = init.get("result")
        if "error" in init or not isinstance(result, dict) or result.get("protocolVersion") != MCP_PROTOCOL_VERSION:
            raise CompensationRefusedError("the upstream refused or did not complete the initialize handshake")
        if not await upstream.send({"jsonrpc": "2.0", "method": "notifications/initialized"}):
            raise CompensationRefusedError("the upstream closed during the handshake")

        async def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
            return await upstream.request(method, params, timeout_s)

        discovery = DiscoveryController(
            rpc, timeout_ms=config.discovery_timeout_ms, max_pages=config.max_discovery_pages
        )
        tools = await discovery.await_tools()
    except ResponseLost as exc:
        raise CompensationRefusedError(f"the upstream handshake failed: {exc}") from exc
    except DiscoveryFailed as exc:
        raise CompensationRefusedError(f"tool discovery failed: {exc}") from exc
    if tool not in tools:
        raise CompensationRefusedError("the upstream does not offer the compensating tool")


async def run_compensation(
    journal: Journal,
    prepared: PreparedRun,
    command: list[str],
    environment: dict[str, str] | None,
    config: RunnerConfig,
    log: Callable[[str], None],
) -> RunResult:
    upstream = await _Upstream.start(command, environment, config.max_frame_bytes)
    try:
        await _handshake(upstream, prepared.request.name, config)
        request_id = f"__rewind_comp_{uuid.uuid4()}"
        request = {"jsonrpc": "2.0", "id": request_id, "method": "tools/call", "params": prepared.request.params}
        if encode_frame(request, config.max_frame_bytes) is None:
            # A request that cannot be framed would never be sent; refuse before the intent rather than leave
            # a compensation in doubt that certainly did not leave the process.
            raise CompensationRefusedError(
                "the compensating request is larger than --max-frame-bytes; nothing was recorded or sent"
            )
        # Intent before forward (P5-R10 step 4). A refusal or write error here is an exception: nothing was sent.
        journal.record_compensation_intent(prepared.compensation_id, prepared.request.request_sha256)
        return await _dispatch(journal, prepared, upstream, request, config, log)
    finally:
        await upstream.close(config.shutdown_grace_ms)


async def _dispatch(
    journal: Journal,
    prepared: PreparedRun,
    upstream: _Upstream,
    request: dict[str, Any],
    config: RunnerConfig,
    log: Callable[[str], None],
) -> RunResult:
    compensation_id = prepared.compensation_id
    try:
        journal.record_compensation_forwarded(compensation_id)
    except (sqlite3.Error, RewindError):
        return _lost(journal, compensation_id, "the forwarded record could not be written; nothing was sent", log)
    request_id = str(request["id"])
    if not await upstream.send(request):
        return _lost(journal, compensation_id, "the request could not be confirmed as written", log)
    try:
        reply = await await_response(upstream, request_id, config.call_timeout_ms / 1000)
    except ResponseLost as exc:
        return _lost(journal, compensation_id, str(exc), log)
    kind = "result" if "result" in reply else "error"
    body = reply[kind]
    try:
        classification = classify_response(
            prepared.block,
            {kind: body},
            input_value=prepared.input_value,
            target_amount_minor=prepared.request.target_amount_minor,
        )
        body_sha256 = canonical_sha256(body)
    except RecursionError:
        # A reply that cannot be classified and hashed cannot be recorded as evidence: not observed.
        return _lost(journal, compensation_id, "the reply was too deeply nested to classify and record", log)
    try:
        journal.record_compensation_outcome(compensation_id, classification, body_sha256)
    except (sqlite3.Error, RewindError):
        # The write is not retried (spec section 9). The reply was observed but is not durable, so it counts as lost.
        return _lost(journal, compensation_id, "the outcome could not be recorded", log)
    return RunResult("observed", classification)


def _lost(journal: Journal, compensation_id: str, reason: str, log: Callable[[str], None]) -> RunResult:
    """Unobserved means in doubt (P5-R11): one fenced write; if that fails too, the next open classifies the row."""

    try:
        journal.record_compensation_transport_lost(compensation_id)
    except (sqlite3.Error, RewindError):
        log("the in-doubt record could not be written; the next command classifies the compensation")
        return RunResult("unrecorded", reason=reason)
    return RunResult("lost", reason=reason)
