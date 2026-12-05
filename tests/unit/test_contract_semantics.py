"""Contract loader cross-checks, argument validation, business keys, and redaction."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from rewind.contracts.business_key import derive_business_key
from rewind.contracts.jsonpath import parse_redaction_path, redact_document
from rewind.contracts.loader import (
    load_contract,
    load_contract_text,
    parse_rewind_metadata,
    require_known_tool,
    validate_tool_arguments,
)
from rewind.errors import ContractError, JsonPathError

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "contracts"


def _tool(**overrides: Any) -> dict[str, Any]:
    tool: dict[str, Any] = {
        "name": "t",
        "operation": "create",
        "effect": "read",
        "verification": "verifiable",
        "mutating_unverifiable": False,
        "business_key": {"trust": "CALL_ID_FALLBACK", "fields": []},
        "input_schema": {"type": "object"},
    }
    tool.update(overrides)
    return tool


def _contract(*tools: dict[str, Any], **top: Any) -> str:
    document: dict[str, Any] = {"contract_version": 1, "server_name": "srv", "tools": list(tools) or [_tool()]}
    document.update(top)
    return yaml.safe_dump(document, sort_keys=False)


# --- loader --------------------------------------------------------------


def test_minimal_contract_defaults() -> None:
    contract = load_contract_text(_contract())
    assert contract.tenant == "local"
    tool = contract.tools[0]
    assert tool.rules == []
    assert tool.redact.input == []
    assert tool.redact.output == []
    assert contract.tool("t") is tool
    assert contract.tool("absent") is None


@pytest.mark.parametrize(
    ("tool", "match"),
    [
        (_tool(verification="unverifiable"), "requires a mutating effect"),
        (_tool(effect="mutating", verification="unverifiable"), "explicit opt-in"),
        (_tool(mutating_unverifiable=True), "not valid for this tool"),
        (
            _tool(operation="create", business_key={"trust": "UPSTREAM_ISSUED_ID", "fields": ["id"]}),
            "follow_up",
        ),
        (
            _tool(operation="follow_up", business_key={"trust": "UPSTREAM_ISSUED_ID", "fields": ["a", "b"]}),
            "one field",
        ),
        (_tool(business_key={"trust": "CONTRACT_DERIVED_KEY", "fields": []}), "at least one field"),
        (_tool(business_key={"trust": "CALL_ID_FALLBACK", "fields": ["x"]}), "does not take"),
        (_tool(business_key={"trust": "CLIENT_SUPPLIED_KEY", "fields": ["x"]}), "does not take"),
        (_tool(business_key={"trust": "CONTRACT_DERIVED_KEY", "fields": ["a..b"]}), "simple path"),
        (_tool(input_schema={"type": "not-a-type"}), "draft 2020-12"),
        (_tool(rules=[{"eval": "1"}]), "invalid JSON logic"),
        (_tool(redact={"input": ["$.output.x"], "output": []}), r"under \$\.input"),
        (_tool(redact={"input": [], "output": ["$.input.x"]}), r"under \$\.output"),
        (_tool(redact={"input": ["$.input.*"], "output": []}), "invalid redaction path"),
        (_tool(name="has space"), "invalid or duplicate tool name"),
    ],
)
def test_semantic_cross_checks(tool: dict[str, Any], match: str) -> None:
    with pytest.raises(ContractError, match=match):
        load_contract_text(_contract(tool))


def test_duplicate_tool_names_are_rejected() -> None:
    with pytest.raises(ContractError, match="duplicate tool name"):
        load_contract_text(_contract(_tool(), _tool()))


def test_tenant_and_server_names_must_be_simple() -> None:
    with pytest.raises(ContractError, match="simple names"):
        load_contract_text(_contract(tenant="a/b"))
    with pytest.raises(ContractError, match="simple names"):
        load_contract_text(_contract(server_name=""))


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("", "empty"),
        ("- 1\n- 2\n", "root must be a mapping"),
        ("a: 1\n---\nb: 2\n", "one document"),
        ("a: [1\n", "could not be parsed"),
        ("base: {x: 1}\nchild:\n  <<: {y: 2}\n", "merge keys"),
        ("a: !!python/object:os.system {}\n", "could not be parsed"),
        ("a: !!python/object {}\n", "python tags"),
        ("contract_version: 1\nserver_name: s\ntools: 'abc'\n", "shape"),
        ("contract_version: '1'\nserver_name: s\ntools: []\n", "shape"),
    ],
)
def test_yaml_and_shape_failures(text: str, match: str) -> None:
    with pytest.raises(ContractError, match=match):
        load_contract_text(text)


def test_node_count_limit() -> None:
    text = "items:\n" + "".join(f"  - {index}\n" for index in range(2001))
    with pytest.raises(ContractError, match="2000 nodes"):
        load_contract_text(text)


def test_file_limits(tmp_path: Path) -> None:
    big = tmp_path / "big.yaml"
    big.write_bytes(b"a: " + b"x" * (256 * 1024))
    with pytest.raises(ContractError, match="256 KiB"):
        load_contract(big)
    latin = tmp_path / "latin.yaml"
    latin.write_bytes("server_name: caf\xe9\n".encode("latin-1"))
    with pytest.raises(ContractError, match="not UTF-8"):
        load_contract(latin)


# --- argument validation ------------------------------------------------


def test_arguments_follow_schema_and_rules() -> None:
    tool = load_contract(EXAMPLES / "create_order.yaml").tools[0]
    validate_tool_arguments(tool, {"order_id": "o-1", "amount": 3})
    with pytest.raises(ContractError, match="schema at amount"):
        validate_tool_arguments(tool, {"order_id": "o-1", "amount": "3"})
    with pytest.raises(ContractError, match="schema"):
        validate_tool_arguments(tool, {"order_id": "o-1"})
    with pytest.raises(ContractError, match="schema"):
        validate_tool_arguments(tool, {"order_id": "o-1", "amount": 1, "extra": True})


def test_rules_must_return_boolean_true() -> None:
    contract = load_contract_text(
        _contract(
            _tool(
                rules=[
                    {"in": [{"var": "input.currency"}, ["EUR", "USD"]]},
                ]
            )
        )
    )
    tool = contract.tools[0]
    validate_tool_arguments(tool, {"currency": "EUR"})
    with pytest.raises(ContractError, match="rejected the input"):
        validate_tool_arguments(tool, {"currency": "GBP"})

    truthy = load_contract_text(_contract(_tool(rules=[{"var": "input.n"}]))).tools[0]
    with pytest.raises(ContractError, match="rejected the input"):
        validate_tool_arguments(truthy, {"n": 1})  # truthy is not enough; it must be true

    failing = load_contract_text(_contract(_tool(rules=[{"/": [1, {"var": "input.n"}]}]))).tools[0]
    with pytest.raises(ContractError, match="could not be evaluated"):
        validate_tool_arguments(failing, {"n": 0})


def test_require_known_tool() -> None:
    contract = load_contract(EXAMPLES / "echo.yaml")
    assert require_known_tool(contract, "echo").name == "echo"
    with pytest.raises(ContractError, match="is not declared"):
        require_known_tool(contract, "rm_rf")


# --- _rewind metadata ---------------------------------------------------


def test_rewind_metadata() -> None:
    assert parse_rewind_metadata(None).business_op_key is None
    parsed = parse_rewind_metadata({"business_op_key": "op-1", "parent_call_id": "c-1"})
    assert (parsed.business_op_key, parsed.parent_call_id) == ("op-1", "c-1")
    for bad in ({"unknown": 1}, {"business_op_key": 5}, "string", ["list"]):
        with pytest.raises(ContractError, match="metadata is invalid"):
            parse_rewind_metadata(bad)
    with pytest.raises(ContractError, match="business_op_key must not be empty"):
        parse_rewind_metadata({"business_op_key": ""})
    with pytest.raises(ContractError, match="parent_call_id must not be empty"):
        parse_rewind_metadata({"parent_call_id": ""})


# --- business keys ------------------------------------------------------


def _derive(path: str, arguments: dict[str, Any], *, jsonrpc_id: Any = 1, client_key: str | None = None) -> Any:
    contract = load_contract(EXAMPLES / path)
    return derive_business_key(
        contract=contract,
        tool=contract.tools[0],
        arguments=arguments,
        jsonrpc_id=jsonrpc_id,
        client_key=client_key,
    )


def test_contract_derived_key_is_stable_across_ids() -> None:
    first = _derive("create_order.yaml", {"order_id": "o-1", "amount": 1}, jsonrpc_id=1)
    second = _derive("create_order.yaml", {"order_id": "o-1", "amount": 99}, jsonrpc_id="other")
    assert first.scope == second.scope == 'local/example-orders/create_order/"o-1"'
    other = _derive("create_order.yaml", {"order_id": "o-2", "amount": 1})
    assert other.scope != first.scope


def test_upstream_issued_id_on_follow_up() -> None:
    key = _derive("refund_order.yaml", {"payment_id": "pay_123"})
    assert key.trust == "UPSTREAM_ISSUED_ID"
    assert key.key == '"pay_123"'


@pytest.mark.parametrize(
    ("arguments", "match"),
    [
        ({"amount": 1}, "order_id is missing"),
        ({"order_id": None, "amount": 1}, "order_id is missing"),
        ({"order_id": {"nested": 1}, "amount": 1}, "must be a scalar"),
        ({"order_id": ["a"], "amount": 1}, "must be a scalar"),
    ],
)
def test_derived_key_field_errors(arguments: dict[str, Any], match: str) -> None:
    with pytest.raises(ContractError, match=match):
        _derive("create_order.yaml", arguments)


def test_client_supplied_key_is_required() -> None:
    for missing in (None, ""):
        with pytest.raises(ContractError, match="required by the contract"):
            _derive("send_notice.yaml", {"message": "hi"}, client_key=missing)


def test_call_id_fallback_encodes_the_id_type() -> None:
    numeric = _derive("echo.yaml", {}, jsonrpc_id=1)
    text = _derive("echo.yaml", {}, jsonrpc_id="1")
    assert numeric.key == "1"
    assert text.key == '"1"'
    assert numeric.scope != text.scope


def test_dotted_business_key_fields() -> None:
    contract = load_contract_text(
        _contract(_tool(business_key={"trust": "CONTRACT_DERIVED_KEY", "fields": ["order.id", "line"]}))
    )
    key = derive_business_key(
        contract=contract,
        tool=contract.tools[0],
        arguments={"order": {"id": "A"}, "line": 2},
        jsonrpc_id=1,
        client_key=None,
    )
    assert key.key == '"A"\x1f2'


# --- redaction paths ----------------------------------------------------


@pytest.mark.parametrize(
    ("path", "segments"),
    [
        ("$.input", ["input"]),
        ("$.output.items[12]", ["output", "items", 12]),
        ('$.input["a.b"]', ["input", "a.b"]),
        ('$.input["say \\"hi\\""]', ["input", 'say "hi"']),
        ('$.input["back\\\\slash"]', ["input", "back\\slash"]),
        ("$.input._x9", ["input", "_x9"]),
    ],
)
def test_redaction_path_grammar(path: str, segments: list[Any]) -> None:
    assert parse_redaction_path(path) == segments


@pytest.mark.parametrize(
    "path",
    [
        "input.x",
        "$.",
        "$.secret",
        "$.input.",
        "$.input.9x",
        "$.input.é",
        "$.input[",
        "$.input[-1]",
        "$.input[1",
        '$.input["x"',
        '$.input["x\\n"]',
        '$.input["x\n"]',
        '$.input["x"y]',
        "$.input[0:2]",
        "$.input['x']",
        "$.input x",
    ],
)
def test_redaction_path_rejections(path: str) -> None:
    with pytest.raises(JsonPathError):
        parse_redaction_path(path)


def test_redaction_replaces_only_present_values_and_does_not_mutate() -> None:
    document = {"input": {"card": "4111", "items": ["keep", "secret"]}, "output": {"token": "t"}}
    redacted = redact_document(
        document,
        ["$.input.card", "$.input.items[1]", "$.input.items[9]", "$.input.absent.deeper", "$.output.token"],
    )
    assert redacted == {
        "input": {"card": "<redacted>", "items": ["keep", "<redacted>"]},
        "output": {"token": "<redacted>"},
    }
    assert document["input"]["card"] == "4111"
