"""P6-01 to P6-12: release readiness guards for Phase 6 (version 0.6.0)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path
from typing import Any

import pytest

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
    out = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [sys.executable, "-m", "build", "--sdist", "--wheel", "--no-isolation", "--outdir", str(out), str(ROOT)],
        check=True,
        capture_output=True,
    )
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
