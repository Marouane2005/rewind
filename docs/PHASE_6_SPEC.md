# REWIND Phase 6 — Release readiness: Specification

Status: ADOPTED FOR IMPLEMENTATION, open to owner review. Implemented in step 1 (version 0.6.0); the results are in `docs/PHASE_6_ACCEPTANCE.md`.
Revision: 2026-12-18. Every decision in section 7 is adopted under its Recommendation column by owner instruction 2026-12-06 to complete the remaining phases. The owner has not reviewed any individual item.
Baseline: `main` at `236f9f1` (Phase 5 merged as pull request #7, package version 0.5.0, schema version 4).
Tests: `P6-nn`, listed in section 8. There is no separate test plan; section 8 is the plan.

Constraints C1 to C15 of `docs/PHASE_2_SPEC.md` section 1.2 bind this phase. Phase 6 changes no journal state, schema, contract field or command. It prepares a release; **nothing is tagged, uploaded or published by this phase.**

## 1. Goal

Make the tree releasable: an sdist and a wheel that contain everything the code loads at run time, complete package metadata, a CI smoke test of the installed wheel that reaches every command group, a release workflow that runs only when the owner pushes a `v*` tag, and documentation that says what each phase delivers and what it does not. REWIND still makes no exactly-once claim, never retries or re-sends, and an uncertain outcome stays `IN_DOUBT` until an operator records evidence.

## 2. What was found before this phase **[MEASURED 2026-12-18 on `236f9f1`]**

Two checks of the released 0.5.0 tree, run while writing this document:

| Probe | Result |
| --- | --- |
| `python -m build`, then list the wheel and sdist | Both lack `rewind/journal/schema_v3.sql`. `pyproject.toml` package-data lists `schema.sql`, `schema_v1.sql` and `schema_v2.sql` only, but `rewind.journal.integrity.SCHEMA_FILES[3]` loads `schema_v3.sql`. From an installed wheel, checking or migrating a version 3 journal cannot load its schema. The CI smoke test did not catch it because it only creates a new (version 4) journal. |
| `parse_frame(b"[" * 100000 + b"]" * 100000)` | Raises `RecursionError` (Python's decoder recursion limit). `parse_frame` catches only `UnicodeDecodeError` and `ValueError`, and the proxy session calls it for every downstream and upstream frame, so a 200 KB frame, well under the 10 MiB frame limit, escapes the frame handler. The compensation runner already catches it (P5-36). |

Both are defects in delivered code. They are fixed here (UD-59) and are the main reason for UD-55.

## 3. Scope

In scope: the two fixes in section 2 and the review fix P6-R15; package metadata; `build` and `twine` in the dev extra; the CI wheel smoke test; `.github/workflows/release.yml`; README status section, `docs/release.md`, `SECURITY.md`, `CONTRIBUTING.md`, CHANGELOG, traceability, `docs/PHASE_6_ACCEPTANCE.md`; version 0.6.0.

Out of scope: any new journal state, schema version or command; Streamable HTTP; read-only open without an epoch bump (UD-13 stays); a power-loss harness; publishing to PyPI, creating a tag or a GitHub release (owner steps, `docs/release.md`); rewriting earlier acceptance records (they are history; section 6 says what they leave open).

## 4. Requirements

### 4.1 Fixes

- **P6-R1** Every file named in `SCHEMA_FILES` is listed in `[tool.setuptools.package-data]` and is present in a built wheel and sdist.
- **P6-R2** `parse_frame` returns `("parse", None)` for a frame its decoder cannot read because of nesting depth, never raises. Downstream, the client gets the usual `-32700` / `PARSE_ERROR` reply and the session goes on. Upstream, the frame is malformed, so the existing fatal-upstream path runs: pending calls become `IN_DOUBT` and nothing is re-sent. The compensation runner keeps treating it as not observed (`COMPENSATION_IN_DOUBT`).
- **P6-R15** (added in step 2 after the code review of this phase) A message that decoded but that the encoder or the canonical hash cannot handle because of nesting depth never raises out of a frame handler. On Python 3.11 the decoder and encoder share the interpreter recursion limit, and the encoder runs a few stack frames deeper, so such a message exists there. `encode_frame` returns `None` (unencodable, never written). In the proxy, a `tools/call` whose arguments cannot be hashed is refused with `-32602` / `INVALID_PARAMS` before any intent is recorded and is not forwarded. A reply that cannot be hashed is not recorded as evidence: the call becomes `IN_DOUBT` (`EVIDENCE_NOT_RECORDED` to the client) and is not re-sent.

### 4.2 Packaging

- **P6-R3** `pyproject.toml` has name, version, description, `readme` (markdown), `requires-python = ">=3.11"`, SPDX `license` and `license-files`, authors, keywords, classifiers (development status per UD-56, environment console, intended audience developers, OS, Python 3.11 to 3.13 plus `Python :: 3 :: Only`, topics, `Typing :: Typed`), URLs (Homepage, Documentation, Source, Issues, Changelog), the `rewind` script, and `py.typed` in package data.
- **P6-R4** The dev extra contains `build` and `twine`. `python -m build` produces exactly one sdist and one wheel, and `twine check --strict dist/*` passes. The wheel contains no test or benchmark file.
- **P6-R5** The CI `package` job runs `twine check --strict`, then, from the installed wheel: `--version`, `contract validate`, `journal init`, `report schema`, `journal verify`, and `--help` of `journal in-doubt`, `journal resolve`, `journal migrate`, `report reconciliation`, `report compensation`, `compensation plan`, `run`, `resolve`, `supplement` and `list`, plus `journal in-doubt` on the new journal.

### 4.3 Release workflow

- **P6-R6** `.github/workflows/release.yml` runs only on `push` of tags matching `v*` (no branch, pull request, schedule or manual trigger). Top-level permissions are `contents: read`.
- **P6-R7** A `build` job checks that the tag equals `v` + the `pyproject.toml` version (UD-58) and refuses otherwise, runs `python -m build` and `twine check --strict`, installs the wheel into a clean environment, runs `rewind --version`, and uploads `dist/` as an artifact.
- **P6-R8** A `github-release` job (needs `build`, `contents: write` for that job only) creates the GitHub release for the tag with the `gh` CLI and attaches the sdist and wheel. Release notes point to the CHANGELOG; nothing claims a test result.
- **P6-R9** A `pypi` job (needs `build` and `github-release`, so the irreversible upload runs last) runs in the environment named `pypi`, has `id-token: write` and only that, and publishes with `pypa/gh-action-pypi-publish` through PyPI trusted publishing. There is no token, password or secret reference anywhere in the repository. Until the owner registers the trusted publisher and creates the `pypi` environment, this job fails or waits for approval; it never publishes by itself (`docs/release.md`). After a failed `pypi` job, the owner uses "Re-run failed jobs": "Re-run all jobs" would fail at `gh release create` because the release already exists, and `pypi` would then be skipped. (Changed in step 2: the first draft of this requirement said "needs `build`"; the workflow was written with both, and the requirement now says so.)

### 4.4 Documentation and release records

- **P6-R10** README has a `## Status` section with one row per phase (what it delivers, version, pull request), the honest limits, the no exactly-once statement and a link to `docs/release.md`. Install instructions say the package is not on PyPI yet.
- **P6-R11** `docs/release.md` is the release checklist: version bump, CHANGELOG, green CI on `main`, tag `vX.Y.Z` and push, what the workflow does, and the owner-only PyPI trusted publisher and `pypi` environment setup (including checking that the distribution name is free on PyPI, which this phase did not check).
- **P6-R12** `SECURITY.md` (how to report a vulnerability privately, supported versions, scope, what REWIND does not protect against with a link to the threat model) and `CONTRIBUTING.md` (setup, the four checks, tests-first, the product rules) exist and are linked from the README.
- **P6-R13** CHANGELOG has a Phase 6 entry (0.6.0) that names the two fixes and says nothing was published. `docs/traceability.md` has a Phase 6 section. `docs/PHASE_6_ACCEPTANCE.md` has one row per `P6-nn` id with a labelled local result, and says what did not run.
- **P6-R14** Version 0.6.0 in `pyproject.toml` and `rewind.__version__`. Earlier release guards that pinned 0.5.0 are updated (an observable change to earlier tests, listed in the acceptance record).

## 5. Observable changes to earlier behaviour

- A deeply nested downstream frame now gets `-32700`; before, the exception escaped the frame handler. A deeply nested upstream frame now goes through the fatal-upstream path.
- The compensation runner's "nested too deeply" message for a deep upstream reply becomes the generic "malformed frame" message; the outcome (`COMPENSATION_IN_DOUBT`, exit 1) is unchanged.
- Tests that pinned version 0.5.0 (`test_release_docs.py`, `test_release_phase5.py`, `tests/benchmarks/test_release.py`) expect 0.6.0.
- P5-72 compared the Phase 4 merge with the working tree, so any later change to an earlier test file failed it. It now compares the Phase 4 merge (`6395c2c`) with the Phase 5 merge (`236f9f1`), the range Phase 5 is about; P6-11 checks the Phase 6 changes the same way.
- `tests/integration/test_session_lifecycle.py` gains the P6-03 and P6-13 tests; no existing test in it changes.
- Added in step 2: a `tools/call` whose arguments are too deep to hash now gets `-32602` before the intent, and a reply too deep to hash leaves the call `IN_DOUBT` (P6-R15); before, the exception escaped the frame handler (Python 3.11 only; not reproducible on Python 3.13).
- Added in step 2: P6-11 compares the Phase 5 merge with the working tree only until Phase 6 is merged; once GitHub has committed the Phase 6 merge, it compares the Phase 5 merge with that commit, so a later change to an earlier test file cannot fail it (P6-14). P6-02 builds from a copy of the tree without `build/` or `*.egg-info`, so stale build output cannot hide a missing file.

## 6. Why not 1.0.0

The phase prompt allows 1.0.0 only if no earlier acceptance record has an open blocker. That condition does not hold:

1. The two defects in section 2 were open in delivered code. They are fixed here, but they were found only by this phase's probes, which says the earlier acceptance evidence missed them.
2. The Phase 3, 4 and 5 acceptance records give their macOS and Python 3.11/3.13 cells as "see the PR's CI run" and record no run id. The pull requests' CI runs were green (orchestration notes), but the records do not show it.
3. The release workflow and the PyPI trusted publisher have never run. A 1.0.0 should come from a pipeline that has run at least once.
4. P1–P9, P11–P21 and D1–D6 remain UNRESOLVED / SPECIFICATION DETAIL MISSING (README), the power-loss harness was never run, and every open still raises the epoch (UD-13).

A later 1.0.0 is an owner decision, once a `v0.6.0` tag has gone through the workflow and the CI evidence is recorded.

## 7. Decisions

Status of every row: **Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review.**

| ID | Decision | Options | Recommendation (adopted) | Trade-off | Status |
| --- | --- | --- | --- | --- | --- |
| UD-55 | Release version. | (a) 1.0.0; (b) 0.6.0 | (b) | Section 6: the 1.0.0 condition does not hold. (b) delays a stable-API promise; it does not delay a usable release. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-56 | Development status classifier. | (a) keep `3 - Alpha`; (b) `4 - Beta`; (c) `5 - Production/Stable` | (b) | Every phase of the map is implemented and tested, so Alpha understates it. (c) contradicts "not a production deployment". | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-57 | How a release is published. | (a) one tag-triggered workflow: build, GitHub release, PyPI trusted publishing behind the `pypi` environment; (b) publish from CI on every merge to `main`; (c) manual `twine upload` with an API token secret | (a) | (b) publishes without an explicit owner act. (c) needs a long-lived secret. (a) needs a one-time owner setup on PyPI and GitHub. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-58 | Tag and version mismatch. | (a) refuse the release; (b) publish what the tag says; (c) publish what `pyproject.toml` says | (a) | Costs a re-tag after a mistake; never publishes a version the tag did not name. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-59 | The two defects of section 2. | (a) fix them in Phase 6 with tests; (b) record them and defer | (a) | They change no state or schema and each has a one-line fix; releasing a wheel that cannot read a version 3 journal would be wrong. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-60 | How a too-deep frame is classified. | (a) `parse` (`-32700`); (b) `invalid` (`-32600`); (c) close the session | (a) | The frame was not decoded, so "parse error" is what is known. (c) punishes the whole session for one frame. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |
| UD-61 | Tool that creates the GitHub release. | (a) the preinstalled `gh` CLI; (b) a third-party release action | (a) | (b) hands a write token to more third-party code. (a) is a few shell lines. | Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review |

UD-1 to UD-54 keep their earlier status.

## 8. Tests

| ID | Requirement | Test |
| --- | --- | --- |
| P6-01 | R1 | Every `SCHEMA_FILES` entry is in package data and on disk. |
| P6-02 | R1, R4 | A wheel and sdist built from a clean copy of the tree contain every schema file and `py.typed`, and no test or benchmark file (skips without `build`). |
| P6-03 | R2 | `parse_frame` on a too-deep frame returns `parse`; a downstream too-deep frame gets `-32700` and the session then serves a normal request; an upstream one takes the fatal path. |
| P6-04 | R3 | Metadata fields, classifiers and URLs are present and consistent. |
| P6-05 | R4 | `build` and `twine` are in the dev extra; `twine check --strict` passes on a fresh build (skips without them). |
| P6-06 | R5 | The CI `package` job runs `twine check` and every command listed in R5. |
| P6-07 | R6, R7 | `release.yml` triggers only on `v*` tags, top-level `contents: read`, the build job checks the tag against the version. |
| P6-08 | R8, R9 | Release and PyPI jobs: per-job permissions, `pypi` environment, trusted publishing action, no secret reference in any workflow. |
| P6-09 | R10, R12 | README status section, install note, no exactly-once claim, links to release, security and contributing docs. |
| P6-10 | R11 | `docs/release.md` names the tag, CI, the trusted publisher setup and says it is an owner step. |
| P6-11 | R13 | CHANGELOG 0.6.0 entry; traceability Phase 6 section; acceptance has one labelled row per id and a "Not run" section. |
| P6-12 | R14 | Version 0.6.0 in both places; decisions UD-55 to UD-61 carry the adopted status; no document claims an owner review of a Phase 6 item; no forbidden term. |
| P6-13 | R15 | `encode_frame` of a message too deep to encode returns `None`; arguments too deep to hash get `-32602` with no journal row and nothing forwarded; a reply too deep to hash leaves the call `IN_DOUBT` with `EVIDENCE_NOT_RECORDED`, not re-sent (the hash failure is simulated, as Python 3.13 cannot produce it from a decoded frame). |
| P6-14 | R13 | The P6-11 range ends at the first GitHub-committed commit after the Phase 5 merge on the first-parent chain, and at the working tree before that merge (checked in a scratch repository). |
