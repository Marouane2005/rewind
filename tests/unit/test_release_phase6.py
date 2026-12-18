"""P6-01 to P6-12: release readiness guards for Phase 6 (version 0.6.0)."""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path
from typing import Any

import pytest

import rewind
from rewind.journal.integrity import SCHEMA_FILES

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
PYPROJECT = ROOT / "pyproject.toml"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _project() -> dict[str, Any]:
    return tomllib.loads(_text(PYPROJECT))["project"]  # type: ignore[no-any-return]


@pytest.fixture(scope="module")
def dist(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One sdist and one wheel built from this tree (skips where the build package is missing)."""

    if importlib.util.find_spec("build") is None:
        pytest.skip("the build package is not installed; the CI package job builds the sdist and wheel")
    # A copy without build/ or *.egg-info: a stale build/lib from an earlier build must not mask missing package data.
    source = tmp_path_factory.mktemp("source") / "rewind"
    leftovers = shutil.ignore_patterns(
        ".git", ".venv", "build", "dist", "*.egg-info", "__pycache__", ".*_cache", ".claude"
    )
    shutil.copytree(ROOT, source, ignore=leftovers)
    out = tmp_path_factory.mktemp("dist")
    done = subprocess.run(
        [sys.executable, "-m", "build", "--sdist", "--wheel", "--no-isolation", "--outdir", str(out), str(source)],
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:]
    return out


# --- P6-01, P6-02 ----------------------------------------------------------------------------------------


def test_p6_01_every_schema_file_is_package_data_and_on_disk() -> None:
    package_data = tomllib.loads(_text(PYPROJECT))["tool"]["setuptools"]["package-data"]["rewind"]
    assert "py.typed" in package_data
    for name in SCHEMA_FILES.values():
        assert f"journal/{name}" in package_data, name
        assert (ROOT / "src" / "rewind" / "journal" / name).is_file(), name


def test_p6_02_the_built_wheel_and_sdist_carry_every_runtime_file_and_no_test(dist: Path) -> None:
    wheels = sorted(dist.glob("*.whl"))
    sdists = sorted(dist.glob("*.tar.gz"))
    assert len(wheels) == 1 and len(sdists) == 1
    wheel_names = set(zipfile.ZipFile(wheels[0]).namelist())
    with tarfile.open(sdists[0]) as archive:
        sdist_names = {name.split("/", 1)[1] for name in archive.getnames() if "/" in name}
    for name in [*SCHEMA_FILES.values()]:
        assert f"rewind/journal/{name}" in wheel_names, name
        assert f"src/rewind/journal/{name}" in sdist_names, name
    assert "rewind/py.typed" in wheel_names
    assert "LICENSE" in sdist_names
    assert any(name.endswith("licenses/LICENSE") for name in wheel_names)
    assert not [name for name in wheel_names if name.startswith(("tests/", "benchmarks/", "examples/"))]


# --- P6-04, P6-05 ----------------------------------------------------------------------------------------


def test_p6_04_package_metadata_is_complete() -> None:
    project = _project()
    assert project["name"] == "rewind"
    assert project["readme"] == "README.md"
    assert project["requires-python"] == ">=3.11"
    assert project["license"] == "Apache-2.0"
    assert project["license-files"] == ["LICENSE"]
    assert project["authors"] and project["keywords"]
    assert project["scripts"] == {"rewind": "rewind.cli:main"}
    classifiers = set(project["classifiers"])
    for needed in (
        "Development Status :: 4 - Beta",
        "Environment :: Console",
        "Intended Audience :: Developers",
        "Operating System :: MacOS",
        "Operating System :: POSIX :: Linux",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3 :: Only",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Typing :: Typed",
    ):
        assert needed in classifiers, needed
    assert not [c for c in classifiers if c.startswith("License ::")]  # the SPDX expression replaces them
    assert not [c for c in classifiers if "Production/Stable" in c]  # UD-56
    urls = project["urls"]
    assert set(urls) >= {"Homepage", "Documentation", "Source", "Issues", "Changelog"}
    for url in urls.values():
        assert url.startswith("https://github.com/Marouane2005/rewind"), url


def test_p6_05_build_and_twine_are_dev_dependencies() -> None:
    dev = " ".join(_project()["optional-dependencies"]["dev"])
    assert "build" in dev and "twine" in dev


def test_p6_05_twine_check_strict_passes_on_a_fresh_build(dist: Path) -> None:
    if importlib.util.find_spec("twine") is None:
        pytest.skip("the twine package is not installed; the CI package job runs twine check")
    files = [str(path) for path in sorted(dist.iterdir())]
    done = subprocess.run(
        [sys.executable, "-m", "twine", "check", "--strict", *files], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("PASSED") == 2, done.stdout


# --- P6-06 to P6-08 --------------------------------------------------------------------------------------

WORKFLOWS = ROOT / ".github" / "workflows"
SMOKE_COMMANDS = (
    "rewind --version",
    "rewind contract validate",
    "rewind journal init",
    "rewind report schema",
    "rewind journal verify",
    "rewind journal in-doubt --db",
    "rewind journal in-doubt --help",
    "rewind journal resolve --help",
    "rewind journal migrate --help",
    "rewind report reconciliation --help",
    "rewind report compensation --help",
    "rewind compensation plan --help",
    "rewind compensation run --help",
    "rewind compensation resolve --help",
    "rewind compensation supplement --help",
    "rewind compensation list --help",
)


def _workflow(name: str) -> dict[Any, Any]:
    import yaml

    return yaml.safe_load(_text(WORKFLOWS / name))  # type: ignore[no-any-return]


def _triggers(workflow: dict[Any, Any]) -> Any:
    return workflow.get("on", workflow.get(True))  # YAML 1.1 reads a bare `on` key as true


def _script(job: dict[str, Any]) -> str:
    return "\n".join(str(step.get("run", "")) for step in job["steps"])


def test_p6_06_the_ci_package_job_smoke_tests_every_command_group_from_the_wheel() -> None:
    script = _script(_workflow("ci.yml")["jobs"]["package"])
    assert "twine check --strict dist/*" in script
    assert "/tmp/wheel-env/bin/pip install dist/*.whl" in script
    for command in SMOKE_COMMANDS:
        assert f"/tmp/wheel-env/bin/{command}" in script, command


def test_p6_07_release_runs_only_on_a_pushed_v_tag_with_read_only_defaults() -> None:
    workflow = _workflow("release.yml")
    assert _triggers(workflow) == {"push": {"tags": ["v*"]}}
    assert workflow["permissions"] == {"contents": "read"}
    build = workflow["jobs"]["build"]
    assert "permissions" not in build
    script = _script(build)
    assert 'test "$GITHUB_REF_NAME" = "v$version"' in script  # UD-58: a mismatched tag is refused
    assert "python -m build" in script
    assert "twine check --strict dist/*" in script
    assert "rewind --version" in script
    assert any(str(step.get("uses", "")).startswith("actions/upload-artifact@") for step in build["steps"])


def test_p6_08_release_and_publish_jobs_have_least_privilege_and_trusted_publishing() -> None:
    jobs = _workflow("release.yml")["jobs"]
    assert set(jobs) == {"build", "github-release", "pypi"}
    release = jobs["github-release"]
    assert release["needs"] == "build"
    assert release["permissions"] == {"contents": "write"}
    assert "gh release create" in _script(release)
    pypi = jobs["pypi"]
    assert pypi["needs"] == ["build", "github-release"]  # the irreversible step runs last
    assert pypi["environment"]["name"] == "pypi"
    assert pypi["permissions"] == {"id-token": "write"}
    uses = [str(step.get("uses", "")) for step in pypi["steps"]]
    assert "pypa/gh-action-pypi-publish@release/v1" in uses
    assert not [step for step in pypi["steps"] if "run" in step]  # download and publish only
    for step in pypi["steps"]:
        assert "password" not in step.get("with", {})


def test_p6_08_no_workflow_references_a_secret() -> None:
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = _text(path)
        assert "secrets." not in text, path.name
        assert "password" not in text.lower(), path.name


# --- P6-09 to P6-12 --------------------------------------------------------------------------------------

SPEC = DOCS / "PHASE_6_SPEC.md"
ACCEPTANCE = DOCS / "PHASE_6_ACCEPTANCE.md"
ADOPTED = (
    "Adopted (recommended option), owner instruction 2026-12-06 to complete the remaining phases; open to owner review"
)
FORBIDDEN = re.compile("|".join(["cla" + "ude", "anthro" + "pic", "ai-gener" + "ated", "copi" + "lot"]), re.IGNORECASE)
LABELLED = re.compile(r"^Linux, Python \d+\.\d+\.\d+, SQLite \d+\.\d+\.\d+, commit [0-9a-f]{7,40}: (pass|skipped) \(")


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _spec_ids() -> list[str]:
    return sorted(set(re.findall(r"^\| (P6-\d{2}) \|", _text(SPEC), flags=re.MULTILINE)))


def _section(text: str, heading: str) -> str:
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def test_p6_09_readme_has_a_status_section_with_every_phase_and_the_honest_limits() -> None:
    readme = _text(ROOT / "README.md")
    status = _section(readme, "\n## Status\n")
    for phase in range(1, 7):
        assert re.search(rf"^\| {phase} \|", status, flags=re.MULTILINE), phase
    for version in ("0.2.0", "0.3.0", "0.4.0", "0.5.0", "0.6.0"):
        assert version in status, version
    for pr in ("#4", "#5", "#6", "#7"):
        assert pr in status, pr
    assert "does not provide exactly-once" in status
    assert "IN_DOUBT" in status
    assert "not published" in status.lower()
    assert "not on PyPI" in _section(readme, "\n## Install\n")
    links = ("docs/release.md", "SECURITY.md", "CONTRIBUTING.md", "docs/PHASE_6_SPEC.md", "docs/PHASE_6_ACCEPTANCE.md")
    for target in links:
        assert target in readme, target


def test_p6_09_security_and_contributing_exist_and_say_the_essentials() -> None:
    security = _text(ROOT / "SECURITY.md")
    for needle in ("Supported versions", "Reporting a vulnerability", "docs/threat-model.md", "security advisory"):
        assert needle in security, needle
    contributing = _text(ROOT / "CONTRIBUTING.md")
    for needle in ("ruff check", "ruff format --check", "mypy", "pytest", "IN_DOUBT", "exactly-once", "CHANGELOG"):
        assert needle in contributing, needle


def test_p6_10_release_checklist_names_the_tag_ci_and_the_owner_only_pypi_setup() -> None:
    text = _text(DOCS / "release.md")
    for needle in (
        "git tag -a v",
        "git push origin v",
        "release.yml",
        "trusted publisher",
        "environment named `pypi`",
        "owner step",
        "twine check --strict",
        "not checked",
    ):
        assert needle in text, needle
    assert "secrets." not in text


def test_p6_11_changelog_traceability_and_acceptance_record_the_phase() -> None:
    changelog = _text(ROOT / "CHANGELOG.md")
    entry = changelog.split("### Phase 6", 1)[1].split("\n### ", 1)[0]
    for needle in ("0.6.0", "schema_v3.sql", "-32700", "release.yml", "Nothing was published"):
        assert needle in entry, needle
    trace = _section(_text(DOCS / "traceability.md"), "## Phase 6 requirements to tests")
    for number in range(1, 15):
        assert re.search(rf"\| P6-R{number} \|", trace), f"P6-R{number}"
    ids = _spec_ids()
    assert ids == [f"P6-{n:02d}" for n in range(1, 13)]
    for plan_id in ids:
        assert plan_id in trace, plan_id
    acceptance = _text(ACCEPTANCE)
    rows = {_cells(line)[0]: _cells(line) for line in acceptance.splitlines() if re.match(r"^\| P6-\d{2} \|", line)}
    assert sorted(rows) == ids
    for plan_id, cells in rows.items():
        assert LABELLED.match(cells[-2]), (plan_id, cells[-2])
        assert cells[-1] in {"not run", "see the PR's CI run"}, (plan_id, cells[-1])
    assert "## Not run" in acceptance
    assert "macOS" in _section(acceptance, "## Not run")


def test_p6_12_version_is_0_6_0_in_both_places() -> None:
    assert _project()["version"] == "0.6.0"
    assert rewind.__version__ == "0.6.0"


def test_p6_12_every_phase_6_decision_carries_the_adopted_status() -> None:
    section = _section(_text(SPEC), "## 7. Decisions")
    rows = [line for line in section.splitlines() if re.match(r"^\| UD-\d+ \|", line)]
    assert [_cells(row)[0] for row in rows] == [f"UD-{n}" for n in range(55, 62)]
    for row in rows:
        assert _cells(row)[-1] == ADOPTED, _cells(row)[0]


def test_p6_12_no_document_says_the_owner_reviewed_a_phase_6_item() -> None:
    claim = re.compile(r"owner (has )?(reviewed|approved)|(reviewed|approved) by the owner", re.IGNORECASE)
    phase_6 = [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "SECURITY.md", ROOT / "CONTRIBUTING.md"]
    phase_6 += [DOCS / "release.md", *sorted(DOCS.glob("PHASE_6_*.md"))]
    for path in phase_6:
        for number, line in enumerate(_text(path).splitlines(), 1):
            for match in claim.finditer(line):
                before = line[max(0, match.start() - 24) : match.start()]
                assert re.search(r"\b(no|not|never)\b", before, re.I), f"{path.name}:{number}: {line[:120]}"


def test_p6_12_no_forbidden_term_in_the_new_release_files() -> None:
    files = [ROOT / "SECURITY.md", ROOT / "CONTRIBUTING.md", DOCS / "release.md", *sorted(WORKFLOWS.glob("*.yml"))]
    files += [PYPROJECT, *sorted(DOCS.glob("PHASE_6_*.md"))]
    hits = [
        f"{path.name}:{number}"
        for path in files
        for number, line in enumerate(_text(path).splitlines(), 1)
        if FORBIDDEN.search(line)
    ]
    assert hits == []


PHASE_5_MERGE = "236f9f1"
GITHUB_COMMITTER = "noreply@github.com"


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout


def _phase_end(cwd: Path, base: str) -> str | None:
    """The commit that merged the phase after ``base`` into main, or None while the phase branch is unmerged.

    Pull requests are merged on GitHub, which commits the merge (as it did for 236f9f1). On the phase branch every
    commit after ``base`` belongs to the phase, so the working tree is compared; after the merge, only the merge is.
    """

    log = _git(cwd, "log", "--first-parent", "--reverse", "--format=%H %ce", f"{base}..HEAD") or ""
    for line in log.splitlines():
        commit, _, committer = line.partition(" ")
        if committer == GITHUB_COMMITTER:
            return commit
    return None


def test_p6_14_the_phase_range_ends_at_the_github_merge_and_later_commits_are_left_out(tmp_path: Path) -> None:
    """P6-14: P6-11 compares the working tree only until Phase 6 is merged; later changes are outside its range."""

    def git(*args: str, committer: str = "Dev <dev@example.invalid>") -> str:
        name, _, email = committer.partition(" <")
        env = {
            "GIT_AUTHOR_NAME": "Dev",
            "GIT_AUTHOR_EMAIL": "dev@example.invalid",
            "GIT_COMMITTER_NAME": name,
            "GIT_COMMITTER_EMAIL": email.rstrip(">"),
            "HOME": str(tmp_path),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        done = subprocess.run(["git", *args], cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "phase 5 merge")
    base = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "phase-6")
    git("commit", "-q", "--allow-empty", "-m", "phase 6 work")
    assert _phase_end(tmp_path, base) is None  # unmerged: the working tree is the end of the range
    git("checkout", "-q", "main")
    git("commit", "-q", "--allow-empty", "-m", "Phase 6 (#8)", committer=f"GitHub <{GITHUB_COMMITTER}>")
    merge = git("rev-parse", "HEAD")
    git("commit", "-q", "--allow-empty", "-m", "a later fix")
    git("commit", "-q", "--allow-empty", "-m", "Phase 7 (#9)", committer=f"GitHub <{GITHUB_COMMITTER}>")
    assert _phase_end(tmp_path, base) == merge


def test_p6_11_every_earlier_test_file_changed_by_phase_6_is_named_in_the_acceptance_record() -> None:
    if _git(ROOT, "rev-parse", "--verify", f"{PHASE_5_MERGE}^{{commit}}") is None:
        pytest.skip("not a git checkout that contains the Phase 5 merge commit")
    end = _phase_end(ROOT, PHASE_5_MERGE)  # None: still on the Phase 6 branch, compare the working tree (P6-14)
    status = _git(ROOT, "diff", "--name-status", PHASE_5_MERGE, *([end] if end else []), "--", "tests") or ""
    changed = [line.split("\t")[-1] for line in status.splitlines() if line.startswith("M\t")]
    changed = [path for path in changed if Path(path).name.startswith("test_")]
    assert changed, "Phase 6 updated earlier version pins (spec section 5); the diff should show them"
    section = _section(_text(ACCEPTANCE), "## Changes to earlier tests")
    assert [path for path in changed if path not in section] == []
