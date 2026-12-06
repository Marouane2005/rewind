"""Child entry for a faulted proxy: the launcher's faults, plus an optional skip count (UD-44).

``tests/support/launcher.py`` fires a fault on the first call that matches. Here every fault may carry ``skip``:
the first ``skip`` matching calls run normally and the next one is faulted, so the call index of a session becomes
a seeded parameter. Nothing under ``tests/support`` is edited: the launcher's own wrapper is installed and a gate in
front of it decides whether a given call reaches it. The matching rule (positional or keyword argument equality)
repeats the launcher's.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any

from tests.support import launcher

ENV = "REWIND_CHAOS_FAULTS"
_FUNCTION_ACTIONS = ("kill", "raise", "log", "wait", "rewrite")


def _matches(fault: launcher.Fault, args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
    if fault.kwarg is not None and kwargs.get(fault.kwarg) != fault.kwarg_equals:
        return False
    return fault.arg_index is None or (len(args) > fault.arg_index and args[fault.arg_index] == fault.arg_equals)


def _wrap_skipping(fault: launcher.Fault, skip: int) -> None:
    owner, name = launcher._owner(fault.target)
    original = getattr(owner, name)
    launcher._wrap(fault)
    faulted = getattr(owner, name)
    seen = 0

    def gate(*args: Any, **kwargs: Any) -> Any:
        nonlocal seen
        if _matches(fault, args, kwargs):
            seen += 1
            if seen <= skip:
                return original(*args, **kwargs)
        return faulted(*args, **kwargs)

    setattr(owner, name, gate)


def child_main() -> None:
    for item in json.loads(os.environ.get(ENV, "[]")):
        fault = launcher.Fault(**item["fault"])
        skip = int(item.get("skip", 0))
        if skip:
            if fault.action not in _FUNCTION_ACTIONS:
                raise SystemExit(f"fault action {fault.action!r} cannot skip calls")
            _wrap_skipping(fault, skip)
        else:
            launcher._wrap(fault)
    from rewind.cli import main

    raise SystemExit(main(sys.argv[1:]))
