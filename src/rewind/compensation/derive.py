"""Pure derivation of a compensating request from a recorded call (Phase 5 spec P5-R3).

``derive_compensation_request`` reads only ``source = {"input": ..., "output": ...}``. It has no clock,
randomness, environment or I/O, so two processes derive the same request and the same hash.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from rewind.compensation.hashing import canonical_sha256
from rewind.contracts.jsonlogic import evaluate
from rewind.contracts.jsonpath import read_path
from rewind.contracts.loader import validate_tool_arguments
from rewind.contracts.models import CompensationModel, Contract
from rewind.errors import CompensationDerivationError, ContractError, JsonLogicError


@dataclass(frozen=True)
class DerivedRequest:
    name: str
    arguments: dict[str, Any]
    request_sha256: str
    target_amount_minor: int | None = None
    currency_code: str | None = None
    minor_unit_exponent: int | None = None

    @property
    def params(self) -> dict[str, Any]:
        return {"name": self.name, "arguments": self.arguments}


def is_amount(value: Any) -> bool:
    """A monetary amount is a non-negative integer. ``bool`` is an ``int`` in Python and is refused."""

    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def derive_compensation_request(contract: Contract, tool_name: str, source: Mapping[str, Any]) -> DerivedRequest:
    tool = contract.tool(tool_name)
    if tool is None:
        raise CompensationDerivationError(f"tool {tool_name!r} is not declared in the contract")
    block = tool.compensation
    if block is None:
        raise CompensationDerivationError(f"tool {tool_name!r} declares no compensation")
    target_tool = contract.tool(block.tool)
    if target_tool is None:  # the loader refuses this; kept so a hand-built Contract cannot slip through
        raise CompensationDerivationError(f"compensating tool {block.tool!r} is not declared in the contract")
    document = {"input": source.get("input"), "output": source.get("output")}
    arguments: dict[str, Any] = {}
    for key, argument in block.arguments.items():
        if argument.kind == "path":
            assert argument.path is not None
            found, value = read_path(_present(document), argument.path)
            if not found:
                raise CompensationDerivationError(f"argument {key!r}: {_missing_reason(document, argument.path)}")
            arguments[key] = value
        elif argument.kind == "const":
            arguments[key] = argument.const
        else:
            arguments[key] = _evaluate_logic(key, argument.logic, document)
    try:
        validate_tool_arguments(target_tool, arguments)
    except ContractError as exc:
        raise CompensationDerivationError(f"derived arguments for {block.tool} were refused: {exc}") from exc
    target, currency, exponent = _monetary_target(block, document)
    return DerivedRequest(
        name=block.tool,
        arguments=arguments,
        request_sha256=canonical_sha256({"name": block.tool, "arguments": arguments}),
        target_amount_minor=target,
        currency_code=currency,
        minor_unit_exponent=exponent,
    )


def _present(document: dict[str, Any]) -> dict[str, Any]:
    """Drop roots the plan did not supply, so a path under them is "missing" and never a stored ``null``."""

    return {key: value for key, value in document.items() if value is not None}


def _missing_reason(document: dict[str, Any], path: str) -> str:
    root = path.split(".")[1].split("[")[0]
    if document.get(root) is None:
        return f"the {root} was not supplied"
    return "the path is not present in the source"


def _evaluate_logic(key: str, expr: Any, document: dict[str, Any]) -> Any:
    try:
        value = evaluate(expr, _present(document))
    except JsonLogicError as exc:
        raise CompensationDerivationError(f"argument {key!r}: logic could not be evaluated") from exc
    if value is None:
        raise CompensationDerivationError(f"argument {key!r}: logic produced no value")
    return value


def _monetary_target(block: CompensationModel, document: dict[str, Any]) -> tuple[int | None, str | None, int | None]:
    money = block.monetary
    if money is None:
        return None, None, None
    found, value = read_path(_present(document), money.target_amount_path)
    if not found:
        raise CompensationDerivationError(f"target amount: {_missing_reason(document, money.target_amount_path)}")
    if not is_amount(value):
        raise CompensationDerivationError("target amount is not a non-negative integer")
    assert isinstance(value, int)
    return value, money.currency_code, money.minor_unit_exponent
