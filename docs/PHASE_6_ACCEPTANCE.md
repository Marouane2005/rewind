# REWIND Phase 6 acceptance record

Phase 6 is release readiness (version 0.6.0). This record states what was run and what was not. Nothing was published: no tag was pushed, no GitHub release was created and nothing was uploaded to PyPI. REWIND makes no exactly-once claim.

## How to read this record

Results were produced on Linux only. Each local result cell gives the platform, Python, SQLite and commit of the run and counts the pytest items whose function name starts with the id (`test_p6_03_...`). The final run used commit da70547 (after the step 2 review fixes) with this record present in the working tree; the record is committed in the next commit (1298e11), which changes only this file and the measured runtime in the README; a later docs commit changes only this sentence. P6-11 reads this file, so it could not run without it. macOS (arm64 and x86_64) and Python 3.11 and 3.12 were not run here: their cells say `see the PR's CI run` (the Phase 6 pull request). A skipped test is a skip, not a pass.

## Checks run on the final commit

Run on Linux x86_64, Python 3.13.5, SQLite 3.46.1, on commit da70547 with this record in the working tree.

```
.venv/bin/python -m pytest -q -rs --junitxml=...
  1623 tests: 1618 passed, 5 skipped, 0 failed, 0 errors (junit time 566.2 s; wall time 9 min 26 s)
.venv/bin/ruff check src tests examples                 All checks passed!
.venv/bin/ruff format --check src tests examples        144 files already formatted
.venv/bin/mypy                                          Success: no issues found in 46 source files
.venv/bin/python -m build                               Successfully built rewind-0.6.0.tar.gz and rewind-0.6.0-py3-none-any.whl
.venv/bin/python -m twine check --strict dist/*         both files PASSED (dist/ deleted afterwards)
grep -rniE (the four forbidden terms of the project instructions) src tests docs examples README.md CHANGELOG.md   no output
```

The 5 skips, with the reasons pytest printed: `test_scenarios.py:71` (CP8 cancels one call: the call index is fixed at 0 by the template); `test_scenarios.py:123` (malformed.oversize has a fixed shape); `test_durability.py:53` (fullfsync is required on macOS only); `test_durability.py:61` (the macOS cost of F_FULLFSYNC is measured on macOS only); `test_darwin_abi.py:131` (live Darwin fstatfs requires macOS). These are skips, not passes. The Phase 5 run had a sixth skip (the build package was not installed); with `build` in the dev extra, P4-70 and P6-02 now build a wheel locally.

The step 1 run on commit ce22605 (1619 tests: 1614 passed, 5 skipped, 0 failed) is replaced by the run above. An earlier full run on commit 2d1e3f1 had two failures: P6-11 (this record did not exist yet) and P5-72 (it compared against the working tree; fixed in ce22605, see below).

## Changes to earlier tests

Spec section 5 lists them. `git diff --name-status 236f9f1 -- tests` shows these earlier test files as modified:

- `tests/benchmarks/test_release.py`: P4-71 expects version 0.6.0 (was 0.5.0).
- `tests/unit/test_release_docs.py`: the Phase 2 and P3-70 version guards expect 0.6.0.
- `tests/unit/test_release_phase5.py`: P5-70 expects 0.6.0 and its function name no longer pins a version; P5-72 compares `6395c2c` with `236f9f1` instead of with the working tree, which had made any later change to an earlier test file fail it.
- `tests/integration/test_session_lifecycle.py`: three P6-03 tests and three P6-13 tests added, and `import pytest`; no existing test changed.

`tests/unit/test_release_phase6.py` is new.

## Defects found and fixed

| Defect | Present since | Fix | Test |
| --- | --- | --- | --- |
| `schema_v3.sql` missing from wheel and sdist; an installed wheel could not load the version 3 schema | 0.5.0 (the file was added in 0.5.0; 0.3.0 and 0.4.0 named the version 3 schema `schema.sql`, which was packaged) | listed in package data | P6-01, P6-02 |
| `parse_frame` raised `RecursionError` on a deeply nested frame within the size limit, escaping the proxy's frame handlers | Phase 1 | classified as `parse` (UD-60) | P6-03 |
| P5-72 failed on any later change to an earlier test file | 0.5.0 | diff pinned to the Phase 5 range | P5-72, P6-11 |
| A message that decoded but was too deep to encode or hash raised `RecursionError` out of the proxy's frame handlers (Python 3.11; reasoned, not reproduced: Python 3.11 was not run) | Phase 1 | `encode_frame` returns `None`; arguments refused before the intent; reply not recorded, call `IN_DOUBT` (P6-R15) | P6-13 |
| P6-11 (step 1) compared the Phase 5 merge with the working tree, the flaw it had just fixed in P5-72 | 0.6.0 step 1 | the range ends at the Phase 6 merge once GitHub has committed it | P6-11, P6-14 |
| P6-02 built in place, so a stale `build/lib` could carry a file that package data no longer lists | 0.6.0 step 1 | builds from a copy of the tree without dot directories, `build/` or `*.egg-info` | P6-02 |

## Not run

- macOS arm64 and macOS x86_64: not run here. See the PR's CI run.
- Python 3.11 and 3.12: not run here (the local virtual environment is Python 3.13.5). See the PR's CI run.
- The CI `package` job and its new smoke commands: not run here as a workflow. The same build, `twine check --strict` and wheel contents were checked locally (P6-02, P6-05, and the commands under "Checks").
- `.github/workflows/release.yml`: never run. It runs only on a pushed `v*` tag and no tag was pushed. Its structure is checked by P6-07 and P6-08; that is not a run.
- PyPI trusted publishing: not configured and not run (owner step, `docs/release.md`). Whether the name `rewind` is free on PyPI was not checked.
- The from-wheel check of an actual version 3 journal (verify or migrate): not run; P6-02 checks that the file is in the wheel.
- Power-loss injection: not run, and not part of this phase.

## Requirements

| Requirement | Tests | Result |
| --- | --- | --- |
| P6-R1 | P6-01, P6-02 | pass |
| P6-R2 | P6-03 | pass |
| P6-R3 | P6-04 | pass |
| P6-R4 | P6-02, P6-05 | pass |
| P6-R5 | P6-06 | pass (structure only; the job was not run here) |
| P6-R6, P6-R7 | P6-07 | pass (structure only; the workflow was not run) |
| P6-R8, P6-R9 | P6-08 | pass (structure only; the workflow was not run) |
| P6-R10, P6-R12 | P6-09 | pass |
| P6-R11 | P6-10 | pass |
| P6-R13 | P6-11, P6-14 | pass |
| P6-R14 | P6-12 | pass |
| P6-R15 | P6-13 | pass (Python 3.13 only; the Python 3.11 failure is simulated, see P6-13) |

## Code review (step 2)

`/code-review` ran once on `git diff origin/main...HEAD` (the Phase 6 changes) at commit d58ce29. It reported six findings; each was checked against the code:

| Finding | Verdict | Action |
| --- | --- | --- |
| P6-11 diffed against the working tree, so a later change to an earlier test would fail it | real | P6-11 ends at the GitHub-committed Phase 6 merge; P6-14 |
| Encoder and hash could still raise `RecursionError` on Python 3.11 | real (reasoned; Python 3.11 not available here) | P6-R15, P6-13 |
| CHANGELOG and this record said `schema_v3.sql` was missing "since 0.3.0" | real: it was added in 0.5.0 | corrected to 0.5.0 |
| `pypi` needed `build` and `github-release`, the spec said `build` only; "Re-run all jobs" after a `pypi` failure fails at `gh release create` | real mismatch | the order is kept (the upload stays last); P6-R9 now says so and `docs/release.md` says to use "Re-run failed jobs" |
| P6-02 built in place and could reuse a stale `build/lib`; build output was hidden on failure | real | builds from a clean copy and shows the output on failure |
| README intro named Phase 3 alone among the merged phases | real (wording) | the sentence names every phase's pull request; P3-70 still finds its phrase |

## Decisions

UD-55 to UD-61 are in `docs/PHASE_6_SPEC.md` section 7. Each is adopted under its Recommendation column by owner instruction 2026-12-06 to complete the remaining phases and is open to owner review; the owner has not reviewed any individual item. The version is 0.6.0 (UD-55) for the reasons in spec section 6.

## Test results

| ID | Procedure | Linux (local) | macOS and other Python versions |
| --- | --- | --- | --- |
| P6-01 | Every `SCHEMA_FILES` entry is in package data and on disk | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P6-02 | Build sdist and wheel; every schema file, `py.typed` and the license are inside; no test, benchmark or example file in the wheel | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P6-03 | `parse_frame` on a too-deep frame; downstream gets `-32700` and the session serves the next call; upstream takes the fatal path, call `IN_DOUBT`, not re-sent | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P6-04 | Metadata fields, classifiers (Beta, no Production/Stable, no license classifier) and URLs | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P6-05 | `build` and `twine` in the dev extra; `twine check --strict` on a fresh build reports two PASSED | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P6-06 | CI package job runs `twine check --strict` and every smoke command of P6-R5 | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P6-07 | `release.yml` trigger is only `push: tags: v*`, default `contents: read`, build job checks tag against version, builds, checks, installs, uploads | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P6-08 | Jobs `build`, `github-release`, `pypi`; per-job permissions; `pypi` environment; trusted publishing action; no `run` step in the publish job; no secret in any workflow | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P6-09 | README status section, install note and links; `SECURITY.md` and `CONTRIBUTING.md` content | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P6-10 | `docs/release.md` names tag, push, workflow, trusted publisher, `pypi` environment, owner step, `twine check --strict`, the unchecked name | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
| P6-11 | CHANGELOG entry, traceability section, this record (one labelled row per id, Not run section), earlier test files changed by Phase 6 listed | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (2 passed, 0 skipped, 0 failed of 2) | see the PR's CI run |
| P6-12 | Version 0.6.0 in both places; UD-55 to UD-61 carry the adopted status; no owner-review claim; no forbidden term in the new files | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (4 passed, 0 skipped, 0 failed of 4) | see the PR's CI run |
| P6-13 | `encode_frame` of a message too deep to encode is `None`; arguments too deep to hash get `-32602`, no row, nothing forwarded; a reply too deep to hash leaves the call `IN_DOUBT` with `EVIDENCE_NOT_RECORDED`, not re-sent (hash failure simulated) | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (3 passed, 0 skipped, 0 failed of 3) | see the PR's CI run |
| P6-14 | The P6-11 range ends at the working tree before the merge and at the GitHub-committed merge after it (scratch repository) | Linux, Python 3.13.5, SQLite 3.46.1, commit da70547: pass (1 passed, 0 skipped, 0 failed of 1) | see the PR's CI run |
