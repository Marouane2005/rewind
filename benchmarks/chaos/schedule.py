"""The seeded schedule (docs/PHASE_4_SPEC.md P4-R3, UD-33).

Pure: the only source of randomness is ``random.Random`` instances seeded from a sha256 of the seed and an instance id.
No clock, no ``uuid``, no ``os.urandom``, no ``hash()`` of strings, no iteration over a set.

Order: the full universe (every template, every round) is put in order by one seeded shuffle of the sorted instance
ids, then filtered by the selection. The relative order of two instances therefore does not depend on which others
were selected (P4-04). Parameters come from a sub-seed per instance, so they do not depend on the selection either.
"""

from __future__ import annotations

import hashlib
import random
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_SEED = 2**63 - 1
CI_TEMPLATES = (
    "kill.CP3",
    "kill.CP4",
    "kill.CP5",
    "exit.pending",
    "malformed.garbage",
    "malformed.duplicate",
    "slow.eof",
    "cancel.held",
    "io.full",
    "restart.idempotent",
    "resolve.mixed",
    "control.clean",
)
# Not a template: listed as not_run in every report that selects it (UD-36).
REAL_DISK_FULL = {
    "template": "io.real-disk-full",
    "reason": (
        "real disk-full needs Linux user and mount namespaces; the existing harness supports it only for the migration"
    ),
}

# Statements of one tool-call transaction (docs/PHASE_4_SPEC.md section 6, kill.sql). Each point kills the proxy
# at the nth statement of that text. (contains, nth, when, journal row left behind, upstream tools/call receipts).
# The proxy writes the call to the upstream after the intent commits and before the FORWARDED mark (CP3).
SQL_POINTS: tuple[tuple[str, int, str, str | None, int], ...] = (
    ("INSERT INTO tool_calls", 1, "before", None, 0),
    ("INSERT INTO tool_calls", 1, "after", None, 0),
    ("SELECT COALESCE(MAX(seq)", 1, "before", None, 0),
    ("INSERT INTO journal_events", 1, "after", None, 0),
    ("UPDATE tool_calls SET state", 1, "before", "INTENT_RECORDED", 1),
    ("UPDATE tool_calls SET state", 1, "after", "INTENT_RECORDED", 1),
    ("INSERT INTO journal_events", 2, "after", "INTENT_RECORDED", 1),
    ("UPDATE tool_calls SET state", 2, "before", "FORWARDED", 1),
    ("INSERT INTO journal_events", 3, "after", "FORWARDED", 1),
)
# Injected SQLite errors (UD-36): (error name, class, code) and the journal function that fails before it runs.
IO_ERRORS = {
    "io.full": ("SQLITE_FULL", "OperationalError", 13),
    "io.io": ("SQLITE_IOERR_WRITE", "OperationalError", 778),
    "io.busy": ("SQLITE_BUSY", "OperationalError", 5),
}
IO_POINTS = ("intent", "forward", "observed")
MALFORMED_MODES = ("garbage-line", "unknown-id", "duplicate-response", "bad-id-type")
RESOLVE_CHOICES: tuple[tuple[str, str | None], ...] = (
    ("CONFIRMED_APPLIED", "EXTERNALLY_RECONCILED"),
    ("CONFIRMED_APPLIED", "RESPONSE_CONFIRMED"),
    ("CONFIRMED_NOT_APPLIED", "EXTERNALLY_RECONCILED"),
    ("CONFIRMED_NOT_APPLIED", "RESPONSE_CONFIRMED"),
    ("ACCEPTED_UNKNOWN", None),
)
RESTART_SOURCES = (
    "kill.CP3",
    "kill.CP4",
    "kill.CP5",
    "exit.pending",
    "malformed.garbage",
    "slow.eof",
    "cancel.held",
    "io.full",
    "control.clean",
)
MIXED_ORIGINS = ("CP2", "CP3", "CP4", "CP5")


@dataclass(frozen=True)
class Template:
    id: str
    family: str
    resolve: bool  # the spec's R column: a seeded Phase 3 resolution follows
    params: Callable[[random.Random], dict[str, Any]]
    requires: str | None = None  # a platform name, e.g. "linux"; the template is not_run elsewhere


def _common(rng: random.Random) -> dict[str, Any]:
    return {"pad": rng.randrange(0, 33), "restarts": rng.choice((1, 2))}


def _plan(rng: random.Random) -> list[dict[str, Any]]:
    """Up to four seeded resolution slots, applied in order to the ``IN_DOUBT`` rows by JSON-RPC id."""

    slots: list[dict[str, Any]] = []
    for index in range(4):
        selected = True if index == 0 else rng.random() < 0.7
        supersedes = rng.choice((0, 0, 1, 2))
        steps = [rng.choice(RESOLVE_CHOICES) for _ in range(1 + supersedes)]
        slots.append({"select": selected, "steps": [[d, e] for d, e in steps]})
    return slots


def _with_plan(rng: random.Random, **extra: Any) -> dict[str, Any]:
    params = _common(rng)
    params.update({key: value(rng) if callable(value) else value for key, value in extra.items()})
    params["plan"] = _plan(rng)
    return params


def _kill_cp(skip_max: int) -> Callable[[random.Random], dict[str, Any]]:
    def make(rng: random.Random) -> dict[str, Any]:
        return _with_plan(rng, skip=lambda r: r.randrange(0, skip_max + 1))

    return make


def _kill_sql(rng: random.Random) -> dict[str, Any]:
    index = rng.randrange(len(SQL_POINTS))
    contains, nth, when, _row, _calls = SQL_POINTS[index]
    return _with_plan(rng, point=index, contains=contains, nth=nth, when=when)


def _malformed(mode: str | None) -> Callable[[random.Random], dict[str, Any]]:
    def make(rng: random.Random) -> dict[str, Any]:
        extra: dict[str, Any] = {"at": lambda r: r.choice((1, 2))}
        if mode is not None:
            extra["mode"] = mode
        return _with_plan(rng, **extra)

    return make


def _io(rng: random.Random) -> dict[str, Any]:
    return _with_plan(rng, point=lambda r: r.choice(IO_POINTS), skip=lambda r: r.randrange(0, 2))


def _calls(low: int, high: int) -> Callable[[random.Random], dict[str, Any]]:
    def make(rng: random.Random) -> dict[str, Any]:
        params = _common(rng)
        params["calls"] = rng.randrange(low, high + 1)
        return params

    return make


def _plain(rng: random.Random) -> dict[str, Any]:
    return _with_plan(rng)


def _no_plan(rng: random.Random) -> dict[str, Any]:
    return _common(rng)


def _restart(rng: random.Random) -> dict[str, Any]:
    source = rng.choice(RESTART_SOURCES)
    sub = random.Random(rng.getrandbits(64))
    return {**_common(rng), "source": source, "source_params": TEMPLATES[source].params(sub)}


def _mixed(rng: random.Random) -> dict[str, Any]:
    order = list(MIXED_ORIGINS)
    rng.shuffle(order)
    return _with_plan(rng, order=order)


def _templates() -> dict[str, Template]:
    table: list[Template] = []
    for point in ("CP1", "CP2", "CP3", "CP4", "CP5", "CP6"):
        table.append(Template(f"kill.{point}", "kill", True, _kill_cp(1)))
    table.append(Template("kill.CP7", "kill", False, _calls(1, 3)))
    table.append(Template("kill.CP8", "kill", True, _kill_cp(0)))
    table.append(Template("kill.sql", "kill", True, _kill_sql))
    table.append(Template("exit.pending", "upstream-exit", True, _plain))
    table.append(Template("exit.after-init", "upstream-exit", False, _no_plan))
    table.append(Template("malformed.oversize", "malformed", True, _plain))
    table.append(Template("malformed.garbage", "malformed", True, _malformed("garbage-line")))
    table.append(Template("malformed.unknown-id", "malformed", True, _malformed("unknown-id")))
    table.append(Template("malformed.duplicate", "malformed", True, _malformed("duplicate-response")))
    table.append(Template("malformed.bad-id-type", "malformed", True, _malformed("bad-id-type")))
    table.append(Template("slow.release", "slow", False, _calls(1, 2)))
    table.append(Template("slow.eof", "slow", True, _plain))
    table.append(Template("slow.kill", "slow", True, _plain))
    table.append(Template("cancel.held", "cancel", True, _plain))
    table.append(Template("cancel.late", "cancel", False, _no_plan))
    table.append(Template("cancel.unknown", "cancel", False, _no_plan))
    table.append(Template("cancel.kill", "cancel", True, _plain))
    for name in IO_ERRORS:
        table.append(Template(name, "io-error", True, _io))
    table.append(Template("restart.idempotent", "restart", False, _restart))
    table.append(Template("resolve.mixed", "resolve", True, _mixed))
    table.append(Template("control.clean", "control", False, _calls(1, 3)))
    return {t.id: t for t in table}


TEMPLATES: dict[str, Template] = _templates()


def check_seed(seed: int) -> int:
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed <= MAX_SEED:
        raise ValueError(f"seed must be an integer from 0 to {MAX_SEED}")
    return seed


def _digest_int(text: str) -> int:
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def subseed(seed: int, instance_id: str) -> int:
    return _digest_int(f"{seed}:{instance_id}")


def select(spec: str) -> list[Template]:
    """``all``, ``ci``, or a comma list of family names and template ids, in catalogue order."""

    tokens = [token.strip() for token in spec.split(",") if token.strip()]
    if not tokens:
        raise ValueError("empty scenario selection")
    families = {t.family for t in TEMPLATES.values()}
    for token in tokens:
        if token not in {"all", "ci"} and token not in TEMPLATES and token not in families:
            raise ValueError(f"unknown scenario selection: {token}")

    def wanted(template: Template) -> bool:
        return any(
            token == "all" or (token == "ci" and template.id in CI_TEMPLATES) or token in (template.id, template.family)
            for token in tokens
        )

    return [t for t in TEMPLATES.values() if wanted(t)]


def build_schedule(seed: int, spec: str = "all", rounds: int = 1) -> list[dict[str, Any]]:
    check_seed(seed)
    if rounds < 1:
        raise ValueError("rounds must be at least 1")
    chosen = select(spec)
    wanted = {t.id for t in chosen}
    universe = sorted(f"{template}#{round_}" for template in TEMPLATES for round_ in range(rounds))
    random.Random(_digest_int(f"order:{seed}")).shuffle(universe)
    instances: list[dict[str, Any]] = []
    for instance_id in universe:
        template_id, _, round_text = instance_id.rpartition("#")
        if template_id not in wanted:
            continue
        template = TEMPLATES[template_id]
        params = template.params(random.Random(subseed(seed, instance_id)))
        instances.append(
            {
                "id": instance_id,
                "family": template.family,
                "template": template_id,
                "round": int(round_text),
                "params": params,
            }
        )
    return instances


def platform_name() -> str:
    return "darwin" if sys.platform == "darwin" else "linux" if sys.platform.startswith("linux") else sys.platform


def runnable(template: Template, platform: str | None = None) -> bool:
    return template.requires is None or template.requires == (platform or platform_name())


def not_run(selected: list[Template], platform: str | None = None) -> list[dict[str, str]]:
    """Templates that cannot run here, with the reason, plus the real disk-full scenario when io-error is selected."""

    where = platform or platform_name()
    listed = [
        {"template": t.id, "reason": f"needs {t.requires}; this platform is {where}"}
        for t in selected
        if not runnable(t, where)
    ]
    if any(t.family == "io-error" for t in selected):
        listed.append(dict(REAL_DISK_FULL))
    return listed
