"""P4-01 to P4-04: the seeded schedule is reproducible, seed-sensitive, free of ambient randomness and subset-stable."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

from benchmarks.chaos import metrics, schedule

CI_SEED = 4
SEEDS_DIFFER = (4, 5)
SCHEDULE_FILE = Path(schedule.__file__)


def _build(seed: int, spec: str = "all", rounds: int = 1) -> list[dict[str, object]]:
    return schedule.build_schedule(seed, spec, rounds)


def test_p4_01_same_seed_same_schedule_in_this_process_and_in_a_second_interpreter() -> None:
    first, second = _build(CI_SEED), _build(CI_SEED)
    assert first == second
    digest = metrics.schedule_digest(first)
    assert digest == metrics.schedule_digest(second)
    code = (
        "import json; from benchmarks.chaos import metrics, schedule; "
        f"s = schedule.build_schedule({CI_SEED}, 'all', 1); "
        "print(json.dumps([s, metrics.schedule_digest(s)]))"
    )
    root = SCHEDULE_FILE.parents[2]
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, check=True)
    other, other_digest = json.loads(out.stdout)
    assert other == first and other_digest == digest


def test_p4_01_the_catalogue_has_the_29_templates_of_the_spec() -> None:
    assert len(schedule.TEMPLATES) == 29
    assert len(_build(CI_SEED)) == 29
    assert len(_build(CI_SEED, rounds=2)) == 58
    assert [t.id for t in schedule.select("ci")] and len(schedule.select("ci")) == 12


def test_p4_02_different_seeds_differ_with_the_same_instances() -> None:
    a, b = _build(SEEDS_DIFFER[0]), _build(SEEDS_DIFFER[1])
    assert metrics.schedule_digest(a) != metrics.schedule_digest(b)
    assert sorted(str(i["id"]) for i in a) == sorted(str(i["id"]) for i in b)
    assert [i["id"] for i in a] != [i["id"] for i in b] or [i["params"] for i in a] != [i["params"] for i in b]
    assert [i["params"] for i in a] != [i["params"] for i in b]


def test_p4_03_the_schedule_module_uses_no_ambient_randomness_or_time() -> None:
    tree = ast.parse(SCHEDULE_FILE.read_text())
    banned = {"time", "datetime", "uuid", "secrets"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not {a.name.split(".")[0] for a in node.names} & banned
        if isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] not in banned
            assert node.module != "random", "import random as a module only"
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "random":
                assert node.attr == "Random", f"random.{node.attr}"
            if node.value.id == "os":
                assert node.attr != "urandom"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "hash"
        if isinstance(node, ast.For | ast.comprehension):
            target = node.iter
            assert not isinstance(target, ast.Set | ast.SetComp)
            assert not (isinstance(target, ast.Call) and getattr(target.func, "id", "") in {"set", "frozenset"})


def test_p4_04_selecting_a_subset_keeps_parameters_and_relative_order() -> None:
    everything = _build(CI_SEED, "all", rounds=2)
    subset = _build(CI_SEED, "ci", rounds=2)
    by_id = {i["id"]: i for i in everything}
    assert subset and all(by_id[i["id"]] == i for i in subset)
    in_all = [i["id"] for i in everything if i["id"] in {s["id"] for s in subset}]
    assert in_all == [i["id"] for i in subset]


def test_p4_04_selection_by_family_template_and_unknown_names() -> None:
    kill = _build(CI_SEED, "kill")
    assert {str(i["family"]) for i in kill} == {"kill"} and len(kill) == 9
    one = _build(CI_SEED, "kill.CP3,control.clean")
    assert sorted(str(i["template"]) for i in one) == ["control.clean", "kill.CP3"]
    try:
        schedule.select("no-such-template")
    except ValueError as exc:
        assert "no-such-template" in str(exc)
    else:
        raise AssertionError("an unknown selection must be refused")


def test_instance_ids_and_params_are_plain_json() -> None:
    for instance in _build(CI_SEED, rounds=2):
        assert str(instance["id"]) == f"{instance['template']}#{instance['round']}"
        assert json.loads(json.dumps(instance)) == instance
        params = instance["params"]
        assert isinstance(params, dict) and 0 <= params["pad"] <= 32 and params["restarts"] in (1, 2)
