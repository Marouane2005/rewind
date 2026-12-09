"""P5-22 (pure mapping), P5-23 (derived arguments are validated) and P5-27 (outcome classification)."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import time
from typing import Any

import pytest
import yaml
from tests.support import comp_contracts as h13

from rewind.compensation.classify import classify_response
from rewind.compensation.derive import derive_compensation_request
from rewind.compensation.hashing import canonical_sha256
from rewind.contracts.loader import load_contract_text
from rewind.errors import CompensationDerivationError
from rewind.proxy.session import _sha256

SOURCE: dict[str, Any] = {
    "input": {"sku": "widget", "amount_minor": 1000},
    "output": {"structuredContent": {"order_id": "o-1", "status": "created", "refunded_minor": 400}},
}


def test_p5_22_path_const_and_logic_are_mapped() -> None:
    contract = h13.load(h13.NON_MONETARY_BLOCK)
    derived = derive_compensation_request(contract, "create_order", SOURCE)
    assert derived.name == "cancel_order"
    assert derived.arguments == {"order_id": "o-1", "reason": "operator compensation", "tag": "widget-undo"}
    assert derived.target_amount_minor is None and derived.currency_code is None
    assert derived.request_sha256 == canonical_sha256({"name": "cancel_order", "arguments": derived.arguments})


def test_p5_22_hash_matches_the_proxy_hash_of_the_same_value() -> None:
    for value in ({}, {"a": [1, 2, {"b": None}]}, {"é": "ü", "z": 1, "a": 2}):
        assert canonical_sha256(value) == _sha256(value)
        assert (
            canonical_sha256(value)
            == hashlib.sha256(
                json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            ).hexdigest()
        )


def test_p5_22_monetary_target_comes_from_the_declared_path() -> None:
    contract = h13.load(h13.MONETARY_BLOCK)
    derived = derive_compensation_request(contract, "create_order", SOURCE)
    assert (derived.target_amount_minor, derived.currency_code, derived.minor_unit_exponent) == (1000, "EUR", 2)


def test_p5_22_missing_path_null_and_missing_output_are_errors_not_none() -> None:
    contract = h13.load(h13.NON_MONETARY_BLOCK)
    no_id = copy.deepcopy(SOURCE)
    del no_id["output"]["structuredContent"]["order_id"]
    with pytest.raises(CompensationDerivationError, match="order_id"):
        derive_compensation_request(contract, "create_order", no_id)
    nulled = copy.deepcopy(SOURCE)
    nulled["output"]["structuredContent"]["order_id"] = None
    with pytest.raises(CompensationDerivationError):  # null fails the compensating tool's own schema
        derive_compensation_request(contract, "create_order", nulled)
    with pytest.raises(CompensationDerivationError, match="output"):
        derive_compensation_request(contract, "create_order", {"input": SOURCE["input"]})
    with pytest.raises(CompensationDerivationError, match="no compensation"):
        derive_compensation_request(contract, "cancel_order", SOURCE)
    with pytest.raises(CompensationDerivationError, match="not declared"):
        derive_compensation_request(contract, "nope", SOURCE)


def test_p5_22_logic_that_cannot_produce_a_value_is_an_error() -> None:
    block = copy.deepcopy(h13.NON_MONETARY_BLOCK)
    block["arguments"]["tag"] = {"logic": {"var": "input.missing"}}
    with pytest.raises(CompensationDerivationError, match="tag"):
        derive_compensation_request(h13.load(block), "create_order", SOURCE)


@pytest.mark.parametrize("bad", [1.5, "1000", True, -1, None])
def test_p5_22_monetary_target_must_be_a_non_negative_integer(bad: object) -> None:
    source = copy.deepcopy(SOURCE)
    source["input"]["amount_minor"] = bad
    with pytest.raises(CompensationDerivationError, match="target"):
        derive_compensation_request(h13.load(h13.MONETARY_BLOCK), "create_order", source)


def test_p5_22_zero_target_is_accepted() -> None:
    source = copy.deepcopy(SOURCE)
    source["input"]["amount_minor"] = 0
    assert derive_compensation_request(h13.load(h13.MONETARY_BLOCK), "create_order", source).target_amount_minor == 0


_SUBPROCESS = """
import json, sys
from rewind.compensation.derive import derive_compensation_request
from rewind.contracts.loader import load_contract_text
contract = load_contract_text(sys.argv[1])
source = json.loads(sys.argv[2])
d = derive_compensation_request(contract, "create_order", source)
print(d.request_sha256, json.dumps(d.arguments, sort_keys=True))
"""


def test_p5_22_same_request_in_two_processes_with_different_hash_seeds() -> None:
    text = h13.contract_text(h13.NON_MONETARY_BLOCK)
    outputs = []
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        done = subprocess.run(
            [sys.executable, "-c", _SUBPROCESS, text, json.dumps(SOURCE)],
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        outputs.append(done.stdout)
    assert outputs[0] == outputs[1]
    here = derive_compensation_request(h13.load(h13.NON_MONETARY_BLOCK), "create_order", SOURCE)
    assert outputs[0].split()[0] == here.request_sha256


def test_p5_22_derivation_does_no_io_and_reads_no_clock_or_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    contract = h13.load(h13.MONETARY_BLOCK)

    def boom(*_a: object, **_k: object) -> None:
        raise AssertionError("derivation touched the clock, the environment or the filesystem")

    monkeypatch.setattr(time, "time", boom)
    monkeypatch.setattr(time, "monotonic", boom)
    monkeypatch.setattr(os, "getenv", boom)
    monkeypatch.setattr(os, "urandom", boom)
    monkeypatch.setattr("builtins.open", boom)
    derived = derive_compensation_request(contract, "create_order", SOURCE)
    assert derived.target_amount_minor == 1000


def test_p5_23_derived_arguments_must_pass_the_compensating_tool_schema() -> None:
    block = copy.deepcopy(h13.NON_MONETARY_BLOCK)
    block["arguments"]["order_id"] = {"const": 17}  # the schema wants a string
    with pytest.raises(CompensationDerivationError, match="schema"):
        derive_compensation_request(h13.load(block), "create_order", SOURCE)


def test_p5_23_derived_arguments_must_pass_the_compensating_tool_rules() -> None:
    document = h13.contract_document(h13.NON_MONETARY_BLOCK)
    cancel = next(t for t in document["tools"] if t["name"] == "cancel_order")
    cancel["rules"] = [{"!=": [{"var": "input.reason"}, "operator compensation"]}]
    contract = load_contract_text(yaml.safe_dump(document, sort_keys=False))
    with pytest.raises(CompensationDerivationError, match="rule"):
        derive_compensation_request(contract, "create_order", SOURCE)


# --- P5-27: classify_response (spec section 4 table) -------------------------------------------------


def _ok(status: str, **extra: Any) -> dict[str, Any]:
    return {"result": {"structuredContent": {"status": status, **extra}}}


def _classify(block_doc: dict[str, Any], response: Any, target: int | None = None) -> Any:
    block = h13.load(block_doc).tool("create_order").compensation  # type: ignore[union-attr]
    return classify_response(block, response, input_value=SOURCE["input"], target_amount_minor=target)


COMPLETE, PARTIAL, FAILED, DOUBT = (
    "COMPENSATION_COMPLETE",
    "COMPENSATION_PARTIAL",
    "COMPENSATION_FAILED",
    "COMPENSATION_IN_DOUBT",
)


def test_p5_27_non_monetary_table() -> None:
    nm = h13.NON_MONETARY_BLOCK
    assert _classify(nm, _ok("cancelled")).state == COMPLETE
    assert _classify(nm, {"error": {"code": -1, "message": "x"}}).state == FAILED
    assert _classify(nm, {"result": {"isError": True, "content": []}}).state == FAILED
    assert _classify(nm, _ok("something-else")).state == DOUBT  # success_rule false
    assert _classify(nm, {"result": {}}).state == DOUBT
    assert _classify(nm, {"result": "text"}).state == DOUBT
    assert _classify(nm, {}).state == DOUBT
    assert _classify(nm, None).state == DOUBT
    outcome = _classify(nm, _ok("cancelled"))
    assert outcome.reversed_minor is None and outcome.partial_non_monetary is False


def test_p5_27_partial_rule_only_when_declared() -> None:
    assert _classify(h13.NON_MONETARY_BLOCK, _ok("partly_cancelled")).state == DOUBT
    partial = _classify(h13.PARTIAL_BLOCK, _ok("partly_cancelled"))
    assert partial.state == FAILED and partial.partial_non_monetary is True
    assert _classify(h13.PARTIAL_BLOCK, _ok("cancelled")).state == COMPLETE
    assert _classify(h13.PARTIAL_BLOCK, _ok("nothing")).state == DOUBT


def test_p5_27_monetary_table() -> None:
    money = h13.MONETARY_BLOCK
    full = _classify(money, _ok("refunded", refunded_minor=1000), 1000)
    assert (full.state, full.reversed_minor, full.remaining_minor) == (COMPLETE, 1000, 0)
    part = _classify(money, _ok("refunded", refunded_minor=400), 1000)
    assert (part.state, part.reversed_minor, part.remaining_minor) == (PARTIAL, 400, 600)
    zero = _classify(money, _ok("refunded", refunded_minor=0), 1000)
    assert (zero.state, zero.reversed_minor, zero.remaining_minor) == (FAILED, 0, 1000)
    err = _classify(money, {"error": {"code": 1, "message": "no"}}, 1000)
    assert (err.state, err.reversed_minor, err.remaining_minor) == (FAILED, 0, 1000)
    flag = _classify(money, {"result": {"isError": True}}, 1000)
    assert (flag.state, flag.reversed_minor) == (FAILED, 0)
    for bad in (1.5, "400", True, -1, 1001, None):
        assert _classify(money, _ok("refunded", refunded_minor=bad), 1000).state == DOUBT, bad
    assert _classify(money, _ok("refunded"), 1000).state == DOUBT  # amount path missing
    assert _classify(money, _ok("nope", refunded_minor=1000), 1000).state == DOUBT  # success_rule false


def test_p5_27_is_pure_and_does_not_mutate_its_inputs() -> None:
    response = _ok("refunded", refunded_minor=400)
    before = copy.deepcopy(response)
    first = _classify(h13.MONETARY_BLOCK, response, 1000)
    second = _classify(h13.MONETARY_BLOCK, response, 1000)
    assert first == second and response == before


def test_p5_27_a_rule_that_cannot_be_evaluated_is_in_doubt() -> None:
    block = copy.deepcopy(h13.NON_MONETARY_BLOCK)
    block["success_rule"] = {"<": [{"var": "output.structuredContent.status"}, 3]}
    assert _classify(block, _ok("cancelled")).state == DOUBT
