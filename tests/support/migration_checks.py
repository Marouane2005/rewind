"""Post-condition checks shared by the migration tests."""

from __future__ import annotations

from tests.support import snapshots
from tests.support.invariants import assert_valid
from tests.support.v1_fixture import V1Fixture


class Snapshot:
    """What a journal at ``version`` looked like before a migration that must leave it untouched."""

    def __init__(self, fixture: V1Fixture, version: int = 1) -> None:
        self.fixture = fixture
        self.version = version
        self.sha = snapshots.file_sha256(fixture.path)
        self.digests = snapshots.preserved_digests(fixture.path)
        self.lease = snapshots.lease_row(fixture.path)
        self.meta = snapshots.meta_row(fixture.path)

    def assert_logically_unchanged(self) -> None:
        db = self.fixture.path
        snapshots.verify_version(db, self.version)
        assert snapshots.preserved_digests(db) == self.digests
        assert snapshots.lease_row(db) == self.lease  # the whole row, epoch still E
        assert snapshots.meta_row(db) == self.meta
        assert not any(name.endswith(("_v1", "_v2")) for name in snapshots.object_names(db))
        assert_valid(db, expect_epoch=self.fixture.epoch, legacy_compensation_rows=True)

    def assert_byte_unchanged(self) -> None:
        assert snapshots.file_sha256(self.fixture.path) == self.sha
        self.assert_logically_unchanged()
