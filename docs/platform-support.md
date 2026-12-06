# Platform support

| Host | Journal filesystem | Status in this tree |
| --- | --- | --- |
| Linux x86_64 | ext2, ext3, ext4, xfs, btrfs, zfs, f2fs, jfs, reiserfs | Implemented. Live checks run where the host is Linux. |
| Linux other architectures | same allowlist | The code is not architecture-specific. It has not been executed on non-x86_64 Linux in the initial run. |
| macOS arm64 | apfs, hfs, ufs, zfs | Implemented. The `macos-15` CI job runs live `fstatfs`. That pass is not an x86_64 pass. |
| macOS x86_64 | apfs, hfs, ufs, zfs | Same structure. The symbol is `fstatfs$INODE64`. The `macos-15-intel` CI job runs live `fstatfs`. |
| Windows | none | `UnsupportedPlatformError` |
| 32-bit Darwin | none | `UnsupportedPlatformError` |

`tmpfs` is allowed on Linux and macOS only with `--allow-tmpfs`. A tmpfs journal is never durable across a reboot, and `rewind report schema` says so (`power_loss_durable` is `false`).

## Durability statement

The journal protects recorded intent and evidence across a process crash on every supported platform: the intent is committed and flushed before a request is written upstream, and a result is delivered to the client only after its evidence is committed. Across power loss or a kernel panic the guarantee is only as strong as the storage stack. REWIND cannot see whether a device honors flushes, so `power_loss_durable` is never reported as `true`. Details: [durability.md](durability.md). REWIND makes no exactly-once claim on any platform.

| Platform | What REWIND does | What is and is not known |
| --- | --- | --- |
| Linux | `journal_mode=WAL`, `synchronous=FULL`, so SQLite flushes the WAL (`fsync` or `fdatasync`) after every commit. | A test on Linux observes the call order (WAL flush before the upstream write, and before the result is written to the client). It cannot observe the disk. Disabled barriers or flushes and unsafe virtual-disk cache modes void the guarantee and are not detected. Overlay and network filesystems are excluded by the allowlist. |
| macOS | Also sets `PRAGMA fullfsync=ON` (`F_FULLFSYNC`) and refuses to open if it does not read back as 1. The migration backup is flushed with `F_FULLFSYNC` too. | `fsync` alone does not reach stable storage on macOS. The code is written and its tests are guarded by platform checks. It was not run on a macOS host locally. The macOS arm64 and x86_64 CI jobs (Python 3.12) passed in run 47568194616 on `main` at 540d05b, and the Darwin-only tests ran there (14 Linux-only tests are skipped on macOS). The throughput cost of `F_FULLFSYNC` is measured by a macOS-only test and reported, not claimed. `dtruss` is blocked by SIP, so the system call itself is not observed. |
| tmpfs (either OS) | Allowed with `--allow-tmpfs`. | Not durable across a reboot. |

SQLite is the library each platform's Python links. The version is printed in the `durability` section of the report and in the CI log.

## Linux

The database directory is resolved with `os.path.realpath`. If it does not exist, the check walks up to the deepest existing ancestor. That directory is opened with `O_PATH | O_DIRECTORY | O_CLOEXEC`. There is no `O_RDONLY` fallback. If `os.O_PATH` is missing, validation fails.

`mnt_id` is read from `/proc/self/fdinfo/<fd>`. `/proc/self/mountinfo` is parsed in `resolve_linux_mount`. The directory's mount id selects the entry. Longest path-prefix matching is not used, so an overmount is not mistaken for a hidden descendant filesystem.

Mount ids must be positive and unique. `parent_id` may be 0 because some kernels use 0 for the namespace root. Negative parent ids, malformed escapes, and incomplete lines fail closed. Only `\040`, `\011`, `\012`, and `\134` are unescaped, and only once.

## macOS

Darwin uses `fstatfs` through `ctypes` and never reads `/proc` or runs `df`. The structure is `__DARWIN_STRUCT_STATFS64` from XNU `bsd/sys/mount.h` at tag `xnu-11215.81.4` (https://github.com/apple-oss-distributions/xnu/blob/xnu-11215.81.4/bsd/sys/mount.h). When `_DARWIN_FEATURE_64_BIT_INODE` is set, that macro is `struct statfs`. `MAXPATHLEN` is `PATH_MAX` (`bsd/sys/param.h`); Darwin defines `PATH_MAX` as 1024. The resulting LP64 layout is 2168 bytes, with `f_fstypename` at 72, `f_mntonname` at 88, `f_mntfromname` at 1112, `f_flags_ext` at 2136, and `f_reserved` at 2140. If ctypes does not produce that layout, `DarwinAbiError` is raised and the layout is not edited at runtime.

The symbol is not the same string on both architectures. `bsd/sys/cdefs.h` at that tag sets `__DARWIN_ONLY_64_BIT_INO_T` to 0 for `__x86_64__` and to 1 otherwise. `__DARWIN_INODE64(fstatfs)` therefore asm-renames the C call to `fstatfs$INODE64` on Intel and leaves it as `fstatfs` on arm64. `ctypes` looks up the literal symbol, so the Intel path binds `fstatfs$INODE64`, then `fstatfs64` if that older `struct statfs64` entry is the one exported. The plain `fstatfs` symbol on Intel is the legacy 32-bit-inode struct and is not called. arm64 exports only the 64-bit form, under `fstatfs`.

Names are taken from the fixed buffers only when a NUL is present, and they are decoded as strict UTF-8. The descriptor is closed on success and on failure. `f_flags` is part of the structure and is not an input to the filesystem allowlist.

The layout was not compared with an Apple SDK on the Linux host that produced the initial test run. The macOS arm64 and x86_64 CI jobs passed in run 47568194616 (live `fstatfs` was not skipped on them). Each verifies the architecture of its own runner only.

## Reporting

`rewind fs check PATH` prints the system, machine, bit width, and filesystem type it resolved. `rewind report schema` includes the same filesystem type after the journal is open.
