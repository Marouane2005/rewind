# Developer guide

## Layout

```text
src/rewind/
  cli.py        command line entry point (`rewind`)
  constants.py  pinned limits, protocol revision, JSON-RPC error codes
  errors.py     public exception hierarchy
  reporting.py  text, JSON, and Markdown schema reports
  proxy/        stdio session, framing, discovery, process stdio adapters
  contracts/    YAML loader, models, JSON logic, redaction, business keys
  journal/      schema.sql, bootstrap, integrity, fencing
  platform/     Linux mountinfo and Darwin fstatfs
tests/
  unit/         pure functions and in-process CLI
  integration/  journal, schema, and in-memory proxy sessions
  subprocess/   the real `python -m rewind` process
  support/      fake upstream and subprocess helpers
benchmarks/
  chaos/        the deterministic chaos benchmark (`python -m benchmarks.chaos`); not in the wheel
  reports/      reports of executed full runs, with provenance (see its README)
tests/benchmarks/  tests of the benchmark itself (schedule, measures, scenarios, report, release guards)
examples/
  contracts/      example contracts (no real secrets)
  echo_server.py  stdlib-only MCP server matching contracts/echo.yaml
  demo_client.py  drives the proxy in front of echo_server.py
docs/
```

`schema.sql` is loaded from the package directory. It contains no PRAGMA statements. Bootstrap executes one complete statement at a time with `Connection.execute` inside an explicit transaction. `executescript` is not used.

## Commands

```bash
python -m pip install -e ".[dev]"
python -m ruff check src tests examples benchmarks
python -m ruff format --check src tests examples benchmarks
python -m mypy
python -m pytest
```

`mypy` runs in strict mode over `src/` (configured in `pyproject.toml`); `benchmarks/` and `tests/` are linted and formatted by ruff but not type-checked (UD-42). Subprocess tests launch `python -m rewind`, `tests/support/fake_upstream.py`, and the scripts in `examples/`. They are part of `pytest`, not a separate suite. The whole suite runs offline in about ten seconds.

## Test hook

`Journal.open(..., ddl_failure_at=N)` aborts bootstrap before statement `N` and rolls the transaction back. It exists so tests can prove a failed DDL leaves no partial objects. The CLI does not expose it.

`Journal.fail_next_mutation` raises inside the next fenced write, after the epoch check and before any change, so the transaction rolls back. `after` skips that many writes first. `Journal.sibling_writer` opens a second connection on the same lease so two transactions can contend. Neither hook is on the CLI.

## CI

GitHub Actions runs on every push and pull request. One job runs ruff (over `src`, `tests`, `examples` and `benchmarks`) and mypy (over `src`). The test job runs pytest on `ubuntu-latest` with Python 3.11, 3.12, and 3.13, and on `macos-15` (arm64) and `macos-15-intel` (x86_64) with Python 3.12. A package job builds the sdist and wheel, installs the wheel in a clean virtual environment, and runs the CLI against it. `fail-fast` is off. Pytest is invoked with `-rs`, so skip reasons are printed. Each job checks `uname -m` against that architecture before the tests. `REWIND_EXPECT_MACHINE` makes the live Darwin `fstatfs` test require the same machine string. That test runs only on Darwin and is skipped on Linux. The Linux job clears `kernel.apparmor_restrict_unprivileged_userns` and sets `REWIND_REQUIRE_LIVE_OVERMOUNT=1`, so `test_d11_live_overmount_rejects_hidden_descendant` must run there. A pass on one macOS architecture does not stand in for the other. `macos-14` and `macos-13` are retired images and are not used.

## Platform tests

Linux mount and `O_PATH` tests run only on Linux. The live Darwin `fstatfs` test runs only on Darwin and records `platform.machine()`. Unit tests for the `DarwinStatfs64` layout, NUL and UTF-8 failures, errno, and descriptor closure run on every host. Those unit tests do not mean a live Darwin call succeeded.

## Adding a contract field

Models use `extra=forbid` and strict types. A new field has to be added to the model, the loader's cross-checks, an example, and a test. Do not accept a string where a bool is required.

## The chaos benchmark

`benchmarks/chaos/` holds the Phase 4 benchmark: `schedule.py` (seeded instances and digests), `scenarios.py` (one function per template), `runner.py` (the instance harness, send guard, deadline and orphan cleanup), `metrics.py` (the detectors and the pass function), `upstream.py` (the fake upstream tap), `child.py` (the skip-count fault wrapper), `report.py` (provenance, totals, JSON and markdown) and `__main__.py` (the command line). It reuses `tests/support/` unchanged; `tests/benchmarks/test_harness.py` (P4-10) fails if a name it uses is renamed. Run `python -m benchmarks.chaos --help`, and read [benchmark.md](benchmark.md) before quoting a number. The full suite includes a CI-sized run of the benchmark (`tests/benchmarks/test_ci_run.py`, 12 instances with real subprocesses); its elapsed time is printed with `-rP`.
