"""Helpers shared by the command modules."""

from __future__ import annotations

import argparse
import sys

HELP_FLAGS = frozenset({"-h", "--help"})


def stderr(message: str) -> None:
    print(f"rewind: {message}", file=sys.stderr)


def parse(parser: argparse.ArgumentParser, argv: list[str]) -> argparse.Namespace | int:
    """Parse ``argv``; return an exit code instead of raising ``SystemExit``.

    ``--help`` exits 0 and a usage error exits 2, as argparse intends.
    """

    try:
        return parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2


def safe_stdout() -> None:
    """Never fail on a character the terminal encoding lacks; the reports escape what is unsafe to show."""

    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(errors="backslashreplace")


def parse_environment(replace_env: bool, items: list[str]) -> dict[str, str] | int | None:
    """The upstream environment of ``--replace-env``/``--env``: a dict, ``None`` (inherit) or an exit code of 2."""

    if items and not replace_env:
        stderr("--env requires --replace-env and does not merge")
        return 2
    if not replace_env:
        return None
    environment: dict[str, str] = {}
    for item in items:
        if "=" not in item:
            stderr("--env values must be KEY=VALUE")
            return 2
        key, value = item.split("=", 1)
        if not key:
            stderr("--env key is empty")
            return 2
        environment[key] = value
    return environment
