"""H13: compensation contract texts (non-monetary, monetary, partial_rule, path/const/logic mapping)."""

from __future__ import annotations

import copy
from typing import Any

import yaml

from rewind.contracts.loader import load_contract_text
from rewind.contracts.models import Contract

_CREATE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["sku", "amount_minor"],
    "properties": {"sku": {"type": "string"}, "amount_minor": {"type": "integer"}},
}
_CANCEL_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["order_id", "reason"],
    "properties": {"order_id": {"type": "string"}, "reason": {"type": "string"}, "tag": {"type": "string"}},
}


def _tool(name: str, schema: dict[str, Any], **extra: Any) -> dict[str, Any]:
    tool: dict[str, Any] = {
        "name": name,
        "operation": "create",
        "effect": "mutating",
        "verification": "verifiable",
        "mutating_unverifiable": False,
        "business_key": {"trust": "CALL_ID_FALLBACK", "fields": []},
        "input_schema": schema,
        "rules": [],
        "redact": {"input": [], "output": []},
    }
    tool.update(extra)
    return tool


NON_MONETARY_BLOCK: dict[str, Any] = {
    "tool": "cancel_order",
    "arguments": {
        "order_id": {"path": "$.output.structuredContent.order_id"},
        "reason": {"const": "operator compensation"},
        "tag": {"logic": {"cat": [{"var": "input.sku"}, "-undo"]}},
    },
    "success_rule": {"==": [{"var": "output.structuredContent.status"}, "cancelled"]},
}

MONETARY_BLOCK: dict[str, Any] = {
    "tool": "cancel_order",
    "arguments": {
        "order_id": {"path": "$.output.structuredContent.order_id"},
        "reason": {"const": "operator compensation"},
    },
    "success_rule": {"==": [{"var": "output.structuredContent.status"}, "refunded"]},
    "monetary": {
        "currency_code": "EUR",
        "minor_unit_exponent": 2,
        "target_amount_path": "$.input.amount_minor",
        "reversed_amount_path": "$.output.structuredContent.refunded_minor",
    },
}

PARTIAL_BLOCK: dict[str, Any] = {
    **NON_MONETARY_BLOCK,
    "partial_rule": {"==": [{"var": "output.structuredContent.status"}, "partly_cancelled"]},
}


def contract_document(block: dict[str, Any] | None = None) -> dict[str, Any]:
    """A contract with ``create_order`` (carrying ``block`` when given) and its compensating ``cancel_order``."""

    create = _tool("create_order", copy.deepcopy(_CREATE_SCHEMA))
    if block is not None:
        create["compensation"] = copy.deepcopy(block)
    return {
        "contract_version": 1,
        "tenant": "local",
        "server_name": "orders",
        "tools": [
            create,
            _tool("cancel_order", copy.deepcopy(_CANCEL_SCHEMA)),
            _tool("peek", {"type": "object"}, effect="read"),
        ],
    }


def contract_text(block: dict[str, Any] | None = None) -> str:
    return yaml.safe_dump(contract_document(block), sort_keys=False)


def load(block: dict[str, Any] | None = None) -> Contract:
    return load_contract_text(contract_text(block))
