"""H6 stand-in: an LD_PRELOAD tracer for write, pwrite, fsync and fdatasync (Linux only).

The test plan names ``strace`` for H6. It is not installed here, so this tracer interposes the same libc calls
(SQLite and the interpreter both reach the kernel through them) and appends one line per call for write-ahead log
files and pipes: ``pid op fd len path hex-of-first-300-bytes``. It observes the order in which the calls are
issued, exactly like ``strace -e trace=write,pwrite64,fsync,fdatasync``. It does not observe the kernel or the disk.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SOURCE = r"""
#define _GNU_SOURCE
#define _LARGEFILE64_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <unistd.h>

static void trace(const char *op, int fd, const void *buf, size_t len) {
    static __thread int busy;
    if (busy) return;
    busy = 1;
    int saved = errno;
    const char *out = getenv("REWIND_SYSCALL_TRACE");
    if (out) {
        char link[64], path[512], line[2048];
        snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
        ssize_t n = readlink(link, path, sizeof path - 1);
        if (n < 0) n = 0;
        path[n] = 0;
        int keep = (n >= 4 && strcmp(path + n - 4, "-wal") == 0) || strncmp(path, "pipe:", 5) == 0;
        if (keep) {
            int pos = snprintf(line, sizeof line, "%d %s %d %zu %s ", (int)getpid(), op, fd, len, path);
            const unsigned char *p = (const unsigned char *)buf;
            for (size_t i = 0; buf && i < len && i < 300; i++) pos += snprintf(line + pos, 4, "%02x", p[i]);
            line[pos++] = '\n';
            int tf = (int)syscall(SYS_openat, AT_FDCWD, out, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
            if (tf >= 0) {
                syscall(SYS_write, tf, line, pos);
                syscall(SYS_close, tf);
            }
        }
    }
    errno = saved;
    busy = 0;
}

ssize_t write(int fd, const void *buf, size_t n) {
    static ssize_t (*real)(int, const void *, size_t);
    if (!real) real = dlsym(RTLD_NEXT, "write");
    trace("write", fd, buf, n);
    return real(fd, buf, n);
}
ssize_t pwrite(int fd, const void *buf, size_t n, off_t off) {
    static ssize_t (*real)(int, const void *, size_t, off_t);
    if (!real) real = dlsym(RTLD_NEXT, "pwrite");
    trace("write", fd, buf, n);
    return real(fd, buf, n, off);
}
ssize_t pwrite64(int fd, const void *buf, size_t n, off64_t off) {
    static ssize_t (*real)(int, const void *, size_t, off64_t);
    if (!real) real = dlsym(RTLD_NEXT, "pwrite64");
    trace("write", fd, buf, n);
    return real(fd, buf, n, off);
}
int fsync(int fd) {
    static int (*real)(int);
    if (!real) real = dlsym(RTLD_NEXT, "fsync");
    trace("fsync", fd, NULL, 0);
    return real(fd);
}
int fdatasync(int fd) {
    static int (*real)(int);
    if (!real) real = dlsym(RTLD_NEXT, "fdatasync");
    trace("fsync", fd, NULL, 0);
    return real(fd);
}
"""


def tracer_available() -> bool:
    return sys.platform.startswith("linux") and shutil.which("cc") is not None


def build(directory: Path) -> Path:
    source = directory / "syscall_trace.c"
    library = directory / "libsyscalltrace.so"
    source.write_text(SOURCE)
    subprocess.run(
        ["cc", "-shared", "-fPIC", "-O1", "-o", str(library), str(source), "-ldl"],
        check=True,
        capture_output=True,
    )
    return library


@dataclass(frozen=True)
class Event:
    pid: int
    op: str
    fd: int
    length: int
    path: str
    data: bytes

    @property
    def is_wal(self) -> bool:
        return self.path.endswith("-wal")


def parse(trace_file: Path) -> list[Event]:
    events: list[Event] = []
    for line in trace_file.read_text().splitlines():
        parts = line.split(" ")
        pid, op, fd, length, path = parts[:5]
        data = bytes.fromhex(parts[5]) if len(parts) > 5 and parts[5] else b""
        events.append(Event(int(pid), op, int(fd), int(length), path, data))
    return events
