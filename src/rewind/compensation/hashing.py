"""Canonical SHA-256 of a JSON value, the same encoding the proxy uses for ``arguments_sha256``."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from rewind.contracts.models import CompensationModel


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def block_sha256(block: CompensationModel) -> str:
    """Hash of a contract's compensation block, recorded at plan time and compared at run time (P5-R10)."""

    return canonical_sha256(block.model_dump(mode="json"))
