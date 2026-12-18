"""Pure classification of a compensating response (Phase 5 spec section 4, UD-50).

The outcome comes from the contract's own rules. Anything that cannot be classified is ``IN_DOUBT``;
REWIND never guesses. ``FAILED`` means the upstream reported failure, not that nothing was changed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from rewind.compensation.derive import is_amount
from rewind.contracts.jsonlogic import evaluate
from rewind.contracts.jsonpath import read_path
from rewind.contracts.models import CompensationModel
from rewind.errors import JsonLogicError

COMPLETE = "COMPENSATION_COMPLETE"
PARTIAL = "COMPENSATION_PARTIAL"
FAILED = "COMPENSATION_FAILED"
IN_DOUBT = "COMPENSATION_IN_DOUBT"


@dataclass(frozen=True)
class Classification:
    state: str
    reversed_minor: int | None = None
    remaining_minor: int | None = None
    partial_non_monetary: bool = False
    reason: str = ""


def classify_response(
    block: CompensationModel,
    response: Any,
    *,
    input_value: Any,
    target_amount_minor: int | None,
) -> Classification:
    """``response`` is ``{"result": ...}`` or ``{"error": ...}`` as the upstream sent it."""

    money = block.monetary
    if money is not None and target_amount_minor is None:
        return Classification(IN_DOUBT, reason="the monetary target is unknown")
    if not isinstance(response, Mapping):
        return Classification(IN_DOUBT, reason="the response is not an object")
    if "error" in response and "result" not in response:
        return _failed(money is not None, target_amount_minor, "the upstream returned an error")
    result = response.get("result")
    if "result" not in response or not isinstance(result, Mapping):
        return Classification(IN_DOUBT, reason="the response has no result object")
    if result.get("isError") is True:
        return _failed(money is not None, target_amount_minor, "the upstream reported isError")
    data = {"input": input_value, "output": result}
    try:
        success = evaluate(block.success_rule, data) is True
        partial = block.partial_rule is not None and evaluate(block.partial_rule, data) is True
    except JsonLogicError:
        return Classification(IN_DOUBT, reason="a contract rule could not be evaluated")
    if not success:
        if partial and money is None:
            return Classification(FAILED, partial_non_monetary=True, reason="the partial rule matched")
        return Classification(IN_DOUBT, reason="the success rule did not match")
    if money is None:
        return Classification(COMPLETE)
    assert target_amount_minor is not None
    found, reported = read_path({"output": result}, money.reversed_amount_path)
    if not found or not is_amount(reported) or reported > target_amount_minor:
        return Classification(IN_DOUBT, reason="the reported reversed amount is missing or invalid")
    assert isinstance(reported, int)
    remaining = target_amount_minor - reported
    if reported == target_amount_minor:
        return Classification(COMPLETE, reported, remaining)
    if reported == 0:
        return Classification(FAILED, 0, target_amount_minor, reason="the upstream reported nothing reversed")
    return Classification(PARTIAL, reported, remaining)


def _failed(monetary: bool, target: int | None, reason: str) -> Classification:
    if monetary:
        assert target is not None
        return Classification(FAILED, 0, target, reason=reason)
    return Classification(FAILED, reason=reason)
