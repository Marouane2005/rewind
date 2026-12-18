"""YAML contract loader.

Files are bounded, anchors and aliases are rejected, and duplicate keys are
rejected. Pydantic strict mode then rejects coerced nested types.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import jsonschema
import yaml
from pydantic import ValidationError

from rewind.constants import YAML_MAX_BYTES, YAML_MAX_DEPTH, YAML_MAX_NODES
from rewind.contracts.jsonlogic import evaluate, validate_logic
from rewind.contracts.jsonpath import parse_redaction_path
from rewind.contracts.models import CompensationModel, Contract, RewindMetadata, ToolContract
from rewind.errors import CompensationContractError, ContractError, JsonLogicError, JsonPathError

_NAME_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")


class _RejectingLoader(yaml.SafeLoader):
    """SafeLoader that refuses merge keys and duplicate keys.

    Anchors and aliases are rejected earlier, on the event stream.
    """


def _reject_merge(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    raise ContractError("YAML merge keys are not allowed")


def _reject_python_tag(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    raise ContractError("YAML python tags are not allowed")


_RejectingLoader.add_constructor("tag:yaml.org,2002:merge", _reject_merge)


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.Node, deep: bool = False) -> dict[Any, Any]:
    if not isinstance(node, yaml.MappingNode):
        raise ContractError("YAML mapping is malformed")
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ContractError(f"duplicate YAML key: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_RejectingLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_mapping,
)
_RejectingLoader.add_constructor("tag:yaml.org,2002:python/object", _reject_python_tag)


def load_contract(path: Path | str) -> Contract:
    file_path = Path(path)
    try:
        with file_path.open("rb") as handle:
            raw = handle.read(YAML_MAX_BYTES + 1)
    except OSError as exc:
        raise ContractError(f"cannot read contract: {exc.strerror}") from exc
    if len(raw) > YAML_MAX_BYTES:
        raise ContractError("contract YAML exceeds 256 KiB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ContractError("contract YAML is not UTF-8") from exc
    return load_contract_text(text)


def load_contract_text(text: str) -> Contract:
    if len(text.encode("utf-8")) > YAML_MAX_BYTES:
        raise ContractError("contract YAML exceeds 256 KiB")
    _reject_anchors_and_measure(text)
    try:
        document = yaml.load(text, Loader=_RejectingLoader)
    except ContractError:
        raise
    except yaml.YAMLError as exc:
        raise ContractError("contract YAML could not be parsed") from exc
    if not isinstance(document, dict):
        raise ContractError("contract YAML root must be a mapping")
    _check_compensation_shapes(document)
    try:
        contract = Contract.model_validate(document)
    except ValidationError as exc:
        raise ContractError("contract shape is invalid") from exc
    _validate_semantics(contract)
    return contract


def _reject_anchors_and_measure(text: str) -> None:
    nodes = 0
    depth = 0
    max_depth = 0
    documents = 0
    try:
        events = yaml.parse(text, Loader=yaml.SafeLoader)
        for event in events:
            if isinstance(event, yaml.AliasEvent):
                raise ContractError("YAML aliases are not allowed")
            if isinstance(event, yaml.NodeEvent) and event.anchor:
                raise ContractError("YAML anchors are not allowed")
            if isinstance(event, yaml.DocumentStartEvent):
                documents += 1
                if documents > 1:
                    raise ContractError("contract YAML must contain one document")
            if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
                depth += 1
                max_depth = max(max_depth, depth)
                nodes += 1
            elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
                depth -= 1
            elif isinstance(event, yaml.ScalarEvent):
                nodes += 1
    except ContractError:
        raise
    except yaml.YAMLError as exc:
        raise ContractError("contract YAML could not be parsed") from exc
    if documents == 0:
        raise ContractError("contract YAML is empty")
    if max_depth > YAML_MAX_DEPTH:
        raise ContractError("contract YAML exceeds nesting depth 16")
    if nodes > YAML_MAX_NODES:
        raise ContractError("contract YAML exceeds 2000 nodes")


def _validate_semantics(contract: Contract) -> None:
    if _NAME_RE.fullmatch(contract.tenant) is None or _NAME_RE.fullmatch(contract.server_name) is None:
        raise ContractError("tenant and server_name must be simple names")
    seen: set[str] = set()
    for tool in contract.tools:
        if tool.name in seen or _NAME_RE.fullmatch(tool.name) is None:
            raise ContractError(f"invalid or duplicate tool name: {tool.name!r}")
        seen.add(tool.name)
        _validate_tool(tool)
    for tool in contract.tools:
        if tool.compensation is not None:
            _validate_compensation(contract, tool, tool.compensation)


def _validate_tool(tool: ToolContract) -> None:
    unverifiable_mutation = tool.effect == "mutating" and tool.verification == "unverifiable"
    if tool.verification == "unverifiable" and tool.effect != "mutating":
        raise ContractError(f"{tool.name}: unverifiable verification requires a mutating effect")
    if unverifiable_mutation and not tool.mutating_unverifiable:
        raise ContractError(f"{tool.name}: mutating unverifiable tools require explicit opt-in")
    if tool.mutating_unverifiable and not unverifiable_mutation:
        raise ContractError(f"{tool.name}: mutating_unverifiable opt-in is not valid for this tool")
    _validate_business_key(tool)
    try:
        jsonschema.Draft202012Validator.check_schema(tool.input_schema)
    except jsonschema.SchemaError as exc:
        raise ContractError(f"{tool.name}: input_schema is not JSON Schema draft 2020-12") from exc
    for rule in tool.rules:
        try:
            validate_logic(rule)
        except JsonLogicError as exc:
            raise ContractError(f"{tool.name}: invalid JSON logic rule") from exc
    for path in tool.redact.input:
        _require_root(path, "input", tool.name)
    for path in tool.redact.output:
        _require_root(path, "output", tool.name)


def _check_compensation_shapes(document: dict[str, Any]) -> None:
    """Report a malformed ``compensation`` block as a compensation error, before the whole-contract check."""

    tools = document.get("tools")
    if not isinstance(tools, list):
        return
    for item in tools:
        if isinstance(item, dict) and "compensation" in item and item["compensation"] is not None:
            name = item.get("name")
            label = name if isinstance(name, str) else "<tool>"
            try:
                CompensationModel.model_validate(item["compensation"])
            except ValidationError as exc:
                raise CompensationContractError(f"{label}: compensation block is invalid") from exc


_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_LOGIC_ROOTS = ("input", "output")


def _logic_var_paths(expr: Any) -> list[Any]:
    """Every first operand of a ``var`` node, so the roots can be checked without evaluating anything."""

    found: list[Any] = []
    if isinstance(expr, dict):
        for key, value in expr.items():
            if key == "var":
                found.append(value[0] if isinstance(value, list) and value else value)
            else:
                found.extend(_logic_var_paths(value))
    elif isinstance(expr, list):
        for item in expr:
            found.extend(_logic_var_paths(item))
    return found


def _check_logic(name: str, label: str, expr: Any) -> None:
    try:
        validate_logic(expr)
    except JsonLogicError as exc:
        raise CompensationContractError(f"{name}: compensation {label} is not valid bounded JSON logic") from exc
    for var in _logic_var_paths(expr):
        if not isinstance(var, str) or var.split(".")[0] not in _LOGIC_ROOTS:
            raise CompensationContractError(f"{name}: compensation {label} may read only input and output")


def _check_path(name: str, label: str, path: str, roots: tuple[str, ...]) -> None:
    try:
        segments = parse_redaction_path(path)
    except JsonPathError as exc:
        raise CompensationContractError(f"{name}: compensation {label} is not a valid path") from exc
    if segments[0] not in roots:
        wanted = " or ".join(f"$.{root}" for root in roots)
        raise CompensationContractError(f"{name}: compensation {label} must start at {wanted}")


def _validate_compensation(contract: Contract, tool: ToolContract, block: CompensationModel) -> None:
    name = tool.name
    target = contract.tool(block.tool)
    if target is None:
        raise CompensationContractError(f"{name}: compensation tool {block.tool!r} is not declared")
    if target.name == name:
        raise CompensationContractError(f"{name}: a tool cannot compensate itself")
    if target.compensation is not None:
        raise CompensationContractError(f"{name}: compensation chains are not allowed ({target.name} has its own)")
    if tool.effect != "mutating" or target.effect != "mutating":
        raise CompensationContractError(f"{name}: both the compensated and the compensating tool must be mutating")
    if not block.arguments and not jsonschema.Draft202012Validator(target.input_schema).is_valid({}):
        raise CompensationContractError(f"{name}: compensation arguments are empty but {target.name} requires input")
    for key, argument in block.arguments.items():
        if not key:
            raise CompensationContractError(f"{name}: compensation argument names must not be empty")
        if argument.kind == "path":
            assert argument.path is not None
            _check_path(name, f"argument {key!r}", argument.path, _LOGIC_ROOTS)
        elif argument.kind == "logic":
            _check_logic(name, f"argument {key!r}", argument.logic)
    _check_logic(name, "success_rule", block.success_rule)
    if block.partial_rule is not None:
        _check_logic(name, "partial_rule", block.partial_rule)
    money = block.monetary
    if money is None:
        return
    if block.partial_rule is not None:
        raise CompensationContractError(f"{name}: a monetary compensation cannot declare partial_rule")
    if _CURRENCY_RE.fullmatch(money.currency_code) is None:
        raise CompensationContractError(f"{name}: currency_code must be three upper-case letters")
    if not 0 <= money.minor_unit_exponent <= 18:
        raise CompensationContractError(f"{name}: minor_unit_exponent must be 0 to 18")
    _check_path(name, "target_amount_path", money.target_amount_path, _LOGIC_ROOTS)
    _check_path(name, "reversed_amount_path", money.reversed_amount_path, ("output",))


def _validate_business_key(tool: ToolContract) -> None:
    fields = tool.business_key.fields
    for field in fields:
        if _FIELD_RE.fullmatch(field) is None:
            raise ContractError(f"{tool.name}: business-key field {field!r} is not a simple path")
    trust = tool.business_key.trust
    if trust == "UPSTREAM_ISSUED_ID":
        if tool.operation != "follow_up" or len(fields) != 1:
            raise ContractError(f"{tool.name}: UPSTREAM_ISSUED_ID requires a follow_up operation and one field")
    elif trust == "CONTRACT_DERIVED_KEY":
        if not fields:
            raise ContractError(f"{tool.name}: CONTRACT_DERIVED_KEY requires at least one field")
    elif trust in {"CLIENT_SUPPLIED_KEY", "CALL_ID_FALLBACK"}:
        if fields:
            raise ContractError(f"{tool.name}: {trust} does not take business-key fields")


def _require_root(path: str, root: str, tool_name: str) -> None:
    try:
        segments = parse_redaction_path(path)
    except JsonPathError as exc:
        raise ContractError(f"{tool_name}: invalid redaction path") from exc
    if not segments or segments[0] != root:
        raise ContractError(f"{tool_name}: redaction path must stay under $.{root}")


def validate_tool_arguments(tool: ToolContract, arguments: dict[str, Any]) -> None:
    validator = jsonschema.Draft202012Validator(tool.input_schema)
    errors = sorted(validator.iter_errors(arguments), key=lambda item: list(item.absolute_path))
    if errors:
        path = ".".join(str(part) for part in errors[0].absolute_path)
        suffix = f" at {path}" if path else ""
        raise ContractError(f"input does not match the contract schema{suffix}")
    for rule in tool.rules:
        try:
            result = evaluate(rule, {"input": arguments})
        except JsonLogicError as exc:
            raise ContractError("contract rule could not be evaluated") from exc
        if result is not True:
            raise ContractError("contract rule rejected the input")


def parse_rewind_metadata(value: Any) -> RewindMetadata:
    if value is None:
        return RewindMetadata()
    try:
        metadata = RewindMetadata.model_validate(value)
    except ValidationError as exc:
        raise ContractError("reserved _rewind metadata is invalid") from exc
    if metadata.business_op_key == "":
        raise ContractError("business_op_key must not be empty")
    if metadata.parent_call_id == "":
        raise ContractError("parent_call_id must not be empty")
    return metadata


def require_known_tool(contract: Contract, name: str) -> ToolContract:
    tool = contract.tool(name)
    if tool is None:
        raise ContractError(f"tool {name!r} is not declared")
    return tool


__all__ = [
    "load_contract",
    "load_contract_text",
    "parse_rewind_metadata",
    "require_known_tool",
    "validate_tool_arguments",
]
