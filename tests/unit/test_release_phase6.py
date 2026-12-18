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
