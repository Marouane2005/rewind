# Contributing to REWIND

Thank you for helping. This page says how to set up, what every change must pass, and which rules a change must not break.

## Setup

Python 3.11 or newer on Linux or macOS.

```bash
git clone https://github.com/Marouane2005/rewind.git
cd rewind
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

## The four checks

Every pull request must pass these, and CI runs the same on Linux (Python 3.11 to 3.13) and macOS (arm64 and x86_64):

```bash
.venv/bin/python -m pytest -q -rs
.venv/bin/ruff check src tests examples benchmarks
.venv/bin/ruff format --check src tests examples benchmarks
.venv/bin/mypy
```

The full test suite starts real subprocesses and takes several minutes. Run one file with `.venv/bin/python -m pytest -q tests/path/to/test_file.py`. Some tests skip without a C compiler, without unprivileged user namespaces (Linux), or on the other operating system; a skip is not a pass, and a test that only makes sense on one OS must skip on the other with a stated reason. More detail is in [docs/developer.md](docs/developer.md).

To check the package as CI does:

```bash
.venv/bin/python -m build
.venv/bin/python -m twine check --strict dist/*
```

## How to make a change

1. Keep the change focused, and say in the pull request which behaviour it changes.
2. Tests first: write the test that fails without your change, then make it pass. A change to journal states, the schema, contract semantics or protocol handling always needs such a test.
3. Update the relevant page in `docs/` and add a line to the `Unreleased` section of [CHANGELOG.md](CHANGELOG.md).
4. Use small commits with conventional messages (`feat:`, `fix:`, `test:`, `docs:`).
5. Do not put real credentials, tokens or customer data in contracts, examples, tests or journals you attach.

## Product rules a change must keep

These come from `docs/PHASE_2_SPEC.md` section 1.2 (constraints C1 to C15) and bind every change:

- REWIND makes no exactly-once claim, and no text may suggest one.
- Nothing is retried or re-sent automatically, and no compensation runs by itself.
- An outcome that REWIND did not observe and record stays `IN_DOUBT` (or `COMPENSATION_IN_DOUBT`) until an operator records evidence.
- Evidence is append-only. History is never rewritten; a wrong resolution is superseded, not edited.
- Every journal write goes through the fenced `Journal.write()` path inside `BEGIN IMMEDIATE`.
- A damaged database is refused, never repaired.
- A result that was not produced by running something is written as "not run", never as a pass.

## Security

Do not report a vulnerability in a public issue. See [SECURITY.md](SECURITY.md).
