"""The operator-supplied source file of a compensation (Phase 5 spec P5-R8).

REWIND stores neither a call's arguments nor its response, so ``plan`` and ``run`` read them from a file the
operator supplies. The file is bounded, checked against the journal's hashes, used once and never stored.
Refusal messages name the failed check and never echo the file's content.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from rewind.compensation.hashing import canonical_sha256
from rewind.constants import YAML_MAX_DEPTH
from rewind.errors import CompensationRefusedError

SOURCE_MAX_BYTES = 256 * 1024
_ALLOWED_KEYS = frozenset({"input", "result", "error"})


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise CompensationRefusedError("the source file has a duplicate JSON key")
        seen[key] = value
    return seen


def _no_constant(_name: str) -> Any:
    raise CompensationRefusedError("the source file contains NaN or Infinity, which is not JSON")


def _deeper_than(value: Any, limit: int) -> bool:
    """True when ``value`` nests containers more than ``limit`` levels deep. Iterative: no recursion limit."""

    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict | list):
            if level > limit:
                return True
            children = item.values() if isinstance(item, dict) else item
            stack.extend((child, level + 1) for child in children)
    return False


def _looks_like_an_error(result: Any) -> bool:
    """A JSON-RPC error object: ``code`` and ``message`` and nothing but an optional ``data``."""

    return (
        isinstance(result, dict) and {"code", "message"} <= set(result) and set(result) <= {"code", "message", "data"}
    )


def _refuse_failed_result(result: Any) -> None:
    # The proxy hashes a result and an error object with the same encoding, so a matching hash cannot tell
    # an error filed under "result" from a real result. Neither an error nor a reported tool failure
    # (isError) says that anything was applied, so neither can be compensated.
    if _looks_like_an_error(result):
        raise CompensationRefusedError(
            "the source result has the shape of a JSON-RPC error object; the journal's hash cannot tell a result "
            "from an error, so it is refused: nothing was reported applied"
        )
    if isinstance(result, dict) and result.get("isError") is True:
        raise CompensationRefusedError(
            "the source result says the tool call failed (isError: true): nothing was applied"
        )


def parse_source(raw: bytes) -> dict[str, Any]:
    """Parse and bound the source: UTF-8 JSON object with ``input`` and one of ``result`` or ``error``."""

    if len(raw) > SOURCE_MAX_BYTES:
        raise CompensationRefusedError("the source file is larger than 256 KiB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CompensationRefusedError("the source file is not UTF-8") from None
    try:
        document = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except CompensationRefusedError:
        raise
    except (ValueError, RecursionError):
        raise CompensationRefusedError("the source file is not valid JSON") from None
    if not isinstance(document, dict):
        raise CompensationRefusedError("the source file must be a JSON object")
    if _deeper_than(document, YAML_MAX_DEPTH):
        raise CompensationRefusedError(f"the source file is nested deeper than {YAML_MAX_DEPTH} levels")
    unknown = set(document) - _ALLOWED_KEYS
    if unknown:
        raise CompensationRefusedError("the source file may contain only input, result and error")
    if "input" not in document:
        raise CompensationRefusedError("the source file has no input")
    if "result" in document and "error" in document:
        raise CompensationRefusedError("the source file has both result and error")
    return document


def load_source_file(path: Path | str) -> dict[str, Any]:
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(SOURCE_MAX_BYTES + 1)
    except OSError as exc:
        raise CompensationRefusedError(f"cannot read the source file: {exc.strerror}") from exc
    return parse_source(raw)


def check_against_journal(
    source: dict[str, Any],
    *,
    arguments_sha256: str | None,
    observed_sha256: str | None,
    in_doubt: bool,
    attest_output: bool,
) -> bool:
    """Check the hashes before anything is written. Returns ``output_attested``.

    ``observed_sha256`` is the ``RESPONSE_OBSERVED`` payload hash (``None`` for an ``IN_DOUBT`` call, which
    has no response to compare with, so a supplied ``result`` is the operator's attestation).
    """

    if arguments_sha256 is None:
        raise CompensationRefusedError("the call has no recorded input hash to check the source against")
    if canonical_sha256(source["input"]) != arguments_sha256:
        raise CompensationRefusedError("the source input does not match the call's recorded input hash")
    if "error" in source:
        raise CompensationRefusedError("an error response cannot be compensated: nothing was reported applied")
    if in_doubt:
        if "result" not in source:
            return False
        if not attest_output:
            raise CompensationRefusedError(
                "the call is IN_DOUBT, so a supplied result is operator-attested: pass --attest-output"
            )
        _refuse_failed_result(source["result"])
        return True
    if "result" not in source:
        raise CompensationRefusedError("the source needs the observed result to be checked against the journal")
    if observed_sha256 is None or canonical_sha256(source["result"]) != observed_sha256:
        raise CompensationRefusedError("the source result does not match the observed response hash")
    _refuse_failed_result(source["result"])
    return False
