from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from rewind.journal.store import Journal
from tests.support.v1_fixture import V1Fixture, build_v1_fixture, extract_frozen_sources
from tests.support.v2_fixture import FROZEN_PHASE2_REF, build_v2_fixture

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "contracts"


@pytest.fixture
def journal(tmp_path: Path) -> Journal:
    opened = Journal.open(tmp_path / "journal.sqlite")
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture(scope="session")
def frozen_phase1_src(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Import root of the frozen Phase 1 sources (skipped when git history is unavailable)."""

    return extract_frozen_sources(tmp_path_factory.mktemp("frozen-phase1"))


@pytest.fixture(scope="session")
def v1_template(frozen_phase1_src: Path, tmp_path_factory: pytest.TempPathFactory) -> V1Fixture:
    return build_v1_fixture(frozen_phase1_src, tmp_path_factory.mktemp("v1-template") / "journal.sqlite")


@pytest.fixture
def v1_journal(v1_template: V1Fixture, tmp_path: Path) -> V1Fixture:
    """A fresh copy of the version 1 fixture; the copy is cleanly closed (a single file)."""

    target = tmp_path / "journal.sqlite"
    shutil.copy2(v1_template.path, target)
    return V1Fixture(target, v1_template.epoch)


@pytest.fixture(scope="session")
def frozen_phase2_src(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Import root of the frozen Phase 2 sources (skipped when git history is unavailable)."""

    return extract_frozen_sources(tmp_path_factory.mktemp("frozen-phase2"), FROZEN_PHASE2_REF)


@pytest.fixture(scope="session")
def v2_template(frozen_phase2_src: Path, tmp_path_factory: pytest.TempPathFactory) -> V1Fixture:
    return build_v2_fixture(frozen_phase2_src, tmp_path_factory.mktemp("v2-template") / "journal.sqlite")


@pytest.fixture
def v2_journal(v2_template: V1Fixture, tmp_path: Path) -> V1Fixture:
    """A fresh copy of the version 2 fixture (H9); the copy is cleanly closed (a single file)."""

    target = tmp_path / "journal.sqlite"
    shutil.copy2(v2_template.path, target)
    return V1Fixture(target, v2_template.epoch)
