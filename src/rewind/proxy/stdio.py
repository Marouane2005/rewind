"""Process stdio adapters for the proxy.

asyncio pipe transports accept only pipes, sockets, and character devices.
When stdin or stdout is a regular file (``rewind proxy ... > replies.jsonl``)
the proxy uses a small direct adapter instead. Reads and writes on a regular
file never wait for a peer, so issuing them from the event loop is safe.
"""

from __future__ import annotations

import asyncio
import os
import stat
from typing import BinaryIO, Protocol


class ByteReader(Protocol):
    async def read(self, n: int = -1) -> bytes: ...


class ByteWriter(Protocol):
    def write(self, data: bytes) -> None: ...

    async def drain(self) -> None: ...

    def is_closing(self) -> bool: ...

    def close(self) -> None: ...

    async def wait_closed(self) -> None: ...


def is_stream_fd(fd: int) -> bool:
    """True when asyncio's pipe transports can wrap ``fd``."""

    mode = os.fstat(fd).st_mode
    return stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) or stat.S_ISCHR(mode)


class FileReader:
    """Reads a regular file descriptor directly."""

    def __init__(self, fd: int) -> None:
        self._fd = fd

    async def read(self, n: int = -1) -> bytes:
        return os.read(self._fd, n if n > 0 else 65536)


class FileWriter:
    """Writes a regular file descriptor directly.

    ``close`` only marks the writer closed. The descriptor belongs to the
    process and is left open.
    """

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._closed = False

    def write(self, data: bytes) -> None:
        if self._closed:
            raise RuntimeError("writer is closed")
        view = memoryview(data)
        while view:
            written = os.write(self._fd, view)
            view = view[written:]

    async def drain(self) -> None:
        return None

    def is_closing(self) -> bool:
        return self._closed

    def close(self) -> None:
        self._closed = True

    async def wait_closed(self) -> None:
        return None


async def open_reader(stream: BinaryIO) -> ByteReader:
    fd = stream.fileno()
    if not is_stream_fd(fd):
        return FileReader(fd)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), stream)
    return reader


async def open_writer(stream: BinaryIO) -> ByteWriter:
    fd = stream.fileno()
    if not is_stream_fd(fd):
        return FileWriter(fd)
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.connect_write_pipe(_WriteProtocol, stream)
    return asyncio.StreamWriter(transport, protocol, None, loop)


class _WriteProtocol(asyncio.streams.FlowControlMixin, asyncio.Protocol):
    """Flow-controlled protocol for a write-only pipe transport."""

    def __init__(self) -> None:
        super().__init__()
        self._closed: asyncio.Future[None] = asyncio.get_running_loop().create_future()

    def connection_lost(self, exc: Exception | None) -> None:
        super().connection_lost(exc)
        if not self._closed.done():
            self._closed.set_result(None)

    def _get_close_waiter(self, stream: asyncio.StreamWriter) -> asyncio.Future[None]:
        return self._closed
