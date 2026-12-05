"""The bounded JSON logic subset used by contract rules."""

from __future__ import annotations

from typing import Any

import pytest

from rewind.contracts.jsonlogic import (
    JsonLogicError,
    evaluate,
    is_truthy,
    lookup,
    validate_logic,
    values_equal,
)

DATA = {
    "input": {
        "amount": 42,
        "currency": "EUR",
        "tags": ["a", "b"],
        "items": [{"qty": 1}, {"qty": 3}],
        "empty": [],
        "nested": {"flag": True},
    }
}


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ({"var": "input.amount"}, 42),
        ({"var": "input.items.1.qty"}, 3),
        ({"var": "input.items.9.qty"}, None),
        ({"var": ["input.absent", "fallback"]}, "fallback"),
        ({"var": ""}, DATA),
        ({"missing": ["input.amount", "input.absent"]}, ["input.absent"]),
        ({"missing": "input.amount"}, []),
        ({"missing_some": [1, ["input.amount", "input.absent"]]}, []),
        ({"missing_some": [2, ["input.amount", "input.absent"]]}, ["input.absent"]),
        ({"if": [{"var": "input.nested.flag"}, "yes", "no"]}, "yes"),
        ({"if": [False, 1, False, 2, 3]}, 3),
        ({"if": [False, 1]}, None),
        ({"==": [{"var": "input.currency"}, "EUR"]}, True),
        ({"===": [1, 1.0]}, True),
        ({"!=": ["a", "b"]}, True),
        ({"!==": [None, None]}, False),
        ({"==": [[1, [2, "x"]], [1, [2, "x"]]]}, True),
        ({"in": [{"var": "input.currency"}, ["USD", "EUR"]]}, True),
        ({"in": [{"var": "input.currency"}, ["USD", "GBP"]]}, False),
        ({"in": ["b", [{"var": "input.tags.0"}, {"cat": ["b"]}]]}, True),
        ({"!": [{"var": "input.empty"}]}, True),
        ({"!!": [{"var": "input.tags"}]}, True),
        ({"and": [True, 0, "never"]}, 0),
        ({"and": [1, "last"]}, "last"),
        ({"or": [0, "", "first"]}, "first"),
        ({"or": [0, ""]}, ""),
        ({">": [{"var": "input.amount"}, 10]}, True),
        ({">=": [2, 2]}, True),
        ({"<": ["a", "b"]}, True),
        ({"<=": [3, 2]}, False),
        ({"+": [1, 2, 3.5]}, 6.5),
        ({"-": [5]}, -5),
        ({"-": [5, 7]}, -2),
        ({"*": [6, 7]}, 42),
        ({"/": [7, 2]}, 3.5),
        ({"%": [7, 3]}, 1),
        ({"min": [3, 1, 2]}, 1),
        ({"max": [3, 1, 2]}, 3),
        ({"cat": ["a", "b", "c"]}, "abc"),
        ({"substr": ["rewind", 2]}, "wind"),
        ({"substr": ["rewind", -4, 2]}, "wi"),
        ({"substr": ["ab", -9]}, "ab"),
        ({"in": ["EU", {"var": "input.currency"}]}, True),
        ({"in": ["c", {"var": "input.tags"}]}, False),
        ({"all": [{"var": "input.items"}, {">": [{"var": "qty"}, 0]}]}, True),
        ({"all": [{"var": "input.empty"}, {">": [{"var": "qty"}, 0]}]}, False),
        ({"some": [{"var": "input.items"}, {">": [{"var": "qty"}, 2]}]}, True),
        ({"some": [{"var": "input.empty"}, True]}, False),
        ({"none": [{"var": "input.items"}, {">": [{"var": "qty"}, 5]}]}, True),
        ({"none": [{"var": "input.empty"}, True]}, True),
    ],
)
def test_operators(expr: dict[str, Any], expected: Any) -> None:
    assert evaluate(expr, DATA) == expected


def test_short_circuit_does_not_evaluate_the_untaken_branch() -> None:
    # The second branch divides by zero; it must not run.
    assert evaluate({"and": [False, {"/": [1, 0]}]}, {}) is False
    assert evaluate({"or": [True, {"/": [1, 0]}]}, {}) is True
    assert evaluate({"if": [True, "ok", {"/": [1, 0]}]}, {}) == "ok"


@pytest.mark.parametrize(
    ("expr", "match"),
    [
        ({"/": [1, 0]}, "division by zero"),
        ({"%": [1, 0]}, "modulo by zero"),
        ({"+": [1, "2"]}, "number"),
        ({"*": [True, 2]}, "number"),
        ({">": [1, "2"]}, "two numbers or two strings"),
        ({"cat": ["a", 1]}, "cat expects strings"),
        ({"in": [1, "abc"]}, "string item"),
        ({"in": ["a", 5]}, "string or a list"),
        ({"var": [1]}, "var path must be a string"),
        ({"all": ["not-a-list", True]}, "expects a list"),
        ({"substr": ["abc", "1"]}, "integer start"),
        ({"substr": ["abc", 0, -1]}, "non-negative"),
        ({"missing_some": ["1", ["a"]]}, "integer"),
        ({"missing_some": [1, [2]]}, "list of strings"),
        ({"missing_some": [1, "a"]}, "list of strings"),
        ({"missing": [1]}, "string keys"),
    ],
)
def test_runtime_errors(expr: dict[str, Any], match: str) -> None:
    with pytest.raises(JsonLogicError, match=match):
        evaluate(expr, DATA)


@pytest.mark.parametrize(
    ("expr", "match"),
    [
        ({"eval": "1"}, "not allowed"),
        ({"==": [1, 1], "!=": [1, 2]}, "exactly one operator"),
        ([1, 2], "bare list"),
        ({"in": ["a", [{"eval": "x"}]]}, "not allowed"),
        ({"==": [1]}, "expects 2 arguments"),
        ({"!": [1, 2]}, "expects 1 arguments"),
        ({"+": [1]}, "at least 2"),
        ({"-": [1, 2, 3]}, "1 or 2"),
        ({"if": [True]}, "at least 2"),
        ({"substr": ["a"]}, "2 or 3"),
        ({"var": ["a", 1, 2]}, "1 or 2"),
        ({"and": []}, "at least 1"),
        ({"missing": []}, "at least 1"),
        ({"==": [float("nan"), 1]}, "non-finite"),
        ({"==": [{1, 2}, 1]}, "not JSON serializable|unsupported"),
    ],
)
def test_validation_rejects_bad_shapes(expr: Any, match: str) -> None:
    with pytest.raises((JsonLogicError, TypeError), match=match):
        validate_logic(expr)


def test_size_limits() -> None:
    validate_logic({"cat": ["x"] * 60})
    with pytest.raises(JsonLogicError, match="64 nodes"):
        validate_logic({"cat": ["x"] * 64})
    with pytest.raises(JsonLogicError, match="16384 bytes"):
        validate_logic({"==": ["x" * 17_000, "y"]})


def test_equality_never_coerces_types() -> None:
    assert values_equal(1, 1.0)
    assert not values_equal(True, 1)
    assert not values_equal(0, None)
    assert not values_equal("1", 1)
    assert not values_equal([1], [1, 2])
    assert not values_equal({"a": 1}, {"b": 1})


def test_truthiness() -> None:
    for value in (None, False, 0, 0.0, "", [], {}):
        assert is_truthy(value) is False
    for value in (True, 1, -0.5, "x", [0], {"a": None}):
        assert is_truthy(value) is True
    with pytest.raises(JsonLogicError):
        is_truthy(object())


def test_lookup_distinguishes_missing_from_null() -> None:
    assert lookup({"a": None}, "a") == (True, None)
    assert lookup({"a": None}, "b") == (False, None)
    assert lookup({"a": [10, 20]}, "a.1") == (True, 20)
    assert lookup({"a": [10, 20]}, "a.-1") == (False, None)
