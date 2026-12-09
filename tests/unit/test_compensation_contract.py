"""P5-20 (old contracts load unchanged) and P5-21 (one defect each, one error, no partial load)."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from tests.support import comp_contracts as h13

from rewind.contracts.loader import load_contract, load_contract_text
from rewind.errors import CompensationContractError, ContractError

ROOT = Path(__file__).resolve().parents[2]


def test_p5_20_existing_contracts_load_unchanged_and_have_no_compensation() -> None:
    paths = sorted((ROOT / "examples" / "contracts").glob("*.yaml"))
    assert paths
    for path in paths:
        contract = load_contract(path)
        assert contract.contract_version == 1
        assert all(tool.compensation is None for tool in contract.tools)
        dumped = contract.model_dump(mode="json")
        assert all("compensation" in tool and tool["compensation"] is None for tool in dumped["tools"])
        # The file text with no compensation key parses to the same models.
        assert load_contract_text(path.read_text(encoding="utf-8")) == contract


def test_p5_20_valid_blocks_load() -> None:
    for block in (h13.NON_MONETARY_BLOCK, h13.MONETARY_BLOCK, h13.PARTIAL_BLOCK):
        contract = h13.load(block)
        tool = contract.tool("create_order")
        assert tool is not None and tool.compensation is not None
        assert tool.compensation.tool == "cancel_order"
    assert contract.contract_version == 1


def _with(block: dict[str, Any], **changes: Any) -> dict[str, Any]:
    out = copy.deepcopy(block)
    for key, value in changes.items():
        if value is _DELETE:
            out.pop(key, None)
        else:
            out[key] = value
    return out


_DELETE = object()


def _monetary(**changes: Any) -> dict[str, Any]:
    block = copy.deepcopy(h13.MONETARY_BLOCK)
    block["monetary"].update(changes)
    return block


def _arg(**changes: Any) -> dict[str, Any]:
    block = copy.deepcopy(h13.NON_MONETARY_BLOCK)
    block["arguments"] = changes
    return block


DEFECTS: dict[str, dict[str, Any]] = {
    "unknown-tool": _with(h13.NON_MONETARY_BLOCK, tool="nope"),
    "self-target": _with(h13.NON_MONETARY_BLOCK, tool="create_order"),
    "read-effect-target": _with(h13.NON_MONETARY_BLOCK, tool="peek"),
    "empty-arguments-needing-fields": _with(h13.NON_MONETARY_BLOCK, arguments={}),
    "two-of-path-const": _arg(order_id={"path": "$.input.sku", "const": "x"}, reason={"const": "r"}),
    "two-of-const-logic": _arg(order_id={"const": "x", "logic": {"var": "input.sku"}}, reason={"const": "r"}),
    "none-of-three": _arg(order_id={}, reason={"const": "r"}),
    "bad-root": _arg(order_id={"path": "$.other.sku"}, reason={"const": "r"}),
    "wildcard": _arg(order_id={"path": "$.input.items[*].sku"}, reason={"const": "r"}),
    "logic-too-many-nodes": _arg(order_id={"logic": {"cat": ["a"] * 70}}, reason={"const": "r"}),
    "logic-var-bad-root": _arg(order_id={"logic": {"var": "env.HOME"}}, reason={"const": "r"}),
    "success-rule-bad-root": _with(h13.NON_MONETARY_BLOCK, success_rule={"==": [{"var": "secrets.x"}, 1]}),
    "success-rule-operator": _with(h13.NON_MONETARY_BLOCK, success_rule={"nope": [1]}),
    "partial-with-monetary": _with(h13.MONETARY_BLOCK, partial_rule={"==": [1, 1]}),
    "bad-currency": _monetary(currency_code="eur"),
    "bad-currency-length": _monetary(currency_code="EURO"),
    "exponent-19": _monetary(minor_unit_exponent=19),
    "exponent-negative": _monetary(minor_unit_exponent=-1),
    "exponent-bool": _monetary(minor_unit_exponent=True),
    "reversed-path-under-input": _monetary(reversed_amount_path="$.input.amount_minor"),
    "target-path-bad-root": _monetary(target_amount_path="$.other.amount"),
    "unknown-key": _with(h13.NON_MONETARY_BLOCK, retries=3),
    "unknown-monetary-key": _monetary(rounding="up"),
    "non-string-tool": _with(h13.NON_MONETARY_BLOCK, tool=7),
    "success-rule-missing": _with(h13.NON_MONETARY_BLOCK, success_rule=_DELETE),
    "success-rule-not-object": _with(h13.NON_MONETARY_BLOCK, success_rule="yes"),
    "arguments-not-object": _with(h13.NON_MONETARY_BLOCK, arguments=["a"]),
}


@pytest.mark.parametrize("name", sorted(DEFECTS))
def test_p5_21_each_defect_is_one_compensation_contract_error(name: str) -> None:
    with pytest.raises(CompensationContractError) as caught:
        h13.load(DEFECTS[name])
    assert isinstance(caught.value, ContractError)
    assert "\n" not in str(caught.value)
    assert str(caught.value)


def test_p5_21_chain_is_refused() -> None:
    document = h13.contract_document(h13.NON_MONETARY_BLOCK)
    cancel = next(t for t in document["tools"] if t["name"] == "cancel_order")
    cancel["compensation"] = {
        "tool": "create_order",
        "arguments": {"sku": {"const": "x"}, "amount_minor": {"const": 1}},
        "success_rule": {"==": [1, 1]},
    }
    with pytest.raises(CompensationContractError, match="chain"):
        load_contract_text(yaml.safe_dump(document, sort_keys=False))


def test_p5_21_compensated_tool_must_be_mutating() -> None:
    document = h13.contract_document(h13.NON_MONETARY_BLOCK)
    document["tools"][0]["effect"] = "read"
    with pytest.raises(CompensationContractError, match="mutating"):
        load_contract_text(yaml.safe_dump(document, sort_keys=False))


def test_p5_21_empty_arguments_are_fine_when_the_schema_accepts_an_empty_object() -> None:
    document = h13.contract_document({**h13.NON_MONETARY_BLOCK, "arguments": {}})
    cancel = next(t for t in document["tools"] if t["name"] == "cancel_order")
    cancel["input_schema"] = {"type": "object"}
    contract = load_contract_text(yaml.safe_dump(document, sort_keys=False))
    assert contract.tool("create_order") is not None


def test_p5_21_unrelated_validation_errors_stay_plain_contract_errors() -> None:
    document = h13.contract_document(h13.NON_MONETARY_BLOCK)
    document["tools"][0]["name"] = "bad name!"
    with pytest.raises(ContractError) as caught:
        load_contract_text(yaml.safe_dump(document, sort_keys=False))
    assert not isinstance(caught.value, CompensationContractError)
