# Release checklist

This is how a REWIND release is made. Nothing in this repository publishes by itself: a release starts only when the owner pushes a `v*` tag, and PyPI publishing works only after the owner step in [One-time owner setup](#one-time-owner-setup). At version 0.6.0 no tag has been pushed, no GitHub release exists and nothing is on PyPI.

## What the release workflow does

`.github/workflows/release.yml` runs only on a pushed tag matching `v*`. It has no branch, pull request, schedule or manual trigger, and its default token permission is `contents: read`.

1. **build**: checks that the tag is exactly `v` followed by the `version` in `pyproject.toml` and stops if not (UD-58), builds the sdist and wheel with `python -m build`, runs `twine check --strict dist/*`, installs the wheel into a clean virtual environment, runs `rewind --version`, and uploads `dist/` as an artifact.
2. **github-release** (after build; `contents: write` for this job only): creates the GitHub release for the tag with the `gh` CLI and attaches the sdist and wheel. `--verify-tag` makes it fail if the tag is not on GitHub.
3. **pypi** (after both; `id-token: write` only, environment named `pypi`): downloads the artifact and publishes it with `pypa/gh-action-pypi-publish` through PyPI trusted publishing. No token or password is stored anywhere; the job proves its identity to PyPI with a short-lived OIDC token.

The release workflow does not run the test suite. That is why step 3 of the checklist requires green CI on the exact commit you tag.

## One-time owner setup

This is an owner step. It needs the owner's PyPI and GitHub accounts, and it has not been done.

1. **Check the name.** Confirm that the distribution name `rewind` is free on PyPI, or that you control it. This was not checked when the workflow was written. If the name is taken, change `name` in `pyproject.toml` and the `url` of the `pypi` environment in `release.yml` before the first release.
2. **PyPI trusted publisher.** On PyPI, add a trusted publisher (for a new project, a "pending" publisher) with: owner `Marouane2005`, repository `rewind`, workflow file `release.yml`, environment `pypi`.
3. **GitHub environment.** In the repository settings, create an environment named `pypi`. Recommended: require a reviewer, and allow deployments only from tags matching `v*`.
4. **Tag protection.** Recommended: a ruleset that lets only maintainers create or move tags matching `v*`.
5. **Private vulnerability reporting.** Turn it on (Settings, Code security) so the route in [SECURITY.md](../SECURITY.md) works.

Until steps 2 and 3 are done, the `pypi` job cannot publish: PyPI refuses the upload, or the job waits for the environment. The build and GitHub release jobs still run.

## Checklist for each release

1. **Version.** Set the same version in `pyproject.toml` and `src/rewind/__init__.py` (`__version__`), and update the release guard tests that pin it.
2. **Changelog.** Move the `Unreleased` entries under a heading for the version. Say what the release does not claim; REWIND makes no exactly-once claim.
3. **CI on `main`.** Merge, then wait for the CI workflow on the merge commit: lint and types, the five test jobs (Linux Python 3.11, 3.12 and 3.13, macOS arm64, macOS x86_64) and the package job. Record the run id in the acceptance record. Do not tag a red or unfinished commit.
4. **Local package check** (optional, the workflow repeats it):

   ```bash
   .venv/bin/python -m build
   .venv/bin/python -m twine check --strict dist/*
   rm -rf dist
   ```

5. **Tag and push.** On the merge commit:

   ```bash
   git checkout main && git pull --ff-only
   git tag -a v0.6.0 -m "REWIND 0.6.0"
   git push origin v0.6.0
   ```

6. **Watch the release workflow.** If the build job refuses the tag (version mismatch), delete the tag on GitHub, fix the version through a normal pull request, and tag again. Never move a tag that has been published to PyPI: PyPI does not accept the same version twice. If only the `pypi` job failed (for example because the trusted publisher was not set up yet), fix the cause and use "Re-run failed jobs", not "Re-run all jobs": the GitHub release already exists, so a full re-run fails at `gh release create` and skips `pypi`.
7. **Check the result.** The GitHub release has the sdist and the wheel. If PyPI is set up, `pip install rewind==<version>` in a clean environment works and `rewind --version` prints the version.

## What a release does not promise

A release means that the checks above passed on that commit. It is not a production-readiness claim, and it does not change the limits in the README: no exactly-once execution, no automatic retry, re-send or compensation, and an outcome REWIND did not observe stays `IN_DOUBT` until an operator records evidence.
