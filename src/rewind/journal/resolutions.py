"""The operator-resolution vocabulary and its argument rules (Phase 3 spec section 4, P3-R5, P3-R7).

A resolution is an operator's recorded statement about an ``IN_DOUBT`` call. REWIND never decides an outcome
itself. The vocabulary is enforced here and by ``rewind journal verify``; it is deliberately not a SQL CHECK,
so a later phase can add a decision without rebuilding ``operator_resolutions`` (UD-24).
"""

from __future__ import annotations

from rewind.errors import ResolutionRefusedError

CONFIRMED_APPLIED = "CONFIRMED_APPLIED"
CONFIRMED_NOT_APPLIED = "CONFIRMED_NOT_APPLIED"
ACCEPTED_UNKNOWN = "ACCEPTED_UNKNOWN"
DECISIONS = (CONFIRMED_APPLIED, CONFIRMED_NOT_APPLIED, ACCEPTED_UNKNOWN)
CONFIRMED_DECISIONS = (CONFIRMED_APPLIED, CONFIRMED_NOT_APPLIED)
EVIDENCE_VALUES = ("EXTERNALLY_RECONCILED", "RESPONSE_CONFIRMED")
NOTE_MAX_LENGTH = 2000


def _is_control(char: str) -> bool:
    return ord(char) < 0x20 or ord(char) == 0x7F


def require_text(name: str, value: str) -> None:
    """Refuse a string that cannot be stored as UTF-8 (a command-line argument may carry lone surrogates)."""

    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ResolutionRefusedError(f"{name} is not valid UTF-8 text") from None


def validate_resolution(decision: str, evidence: str | None, note: str) -> None:
    """Raise ``ResolutionRefusedError`` unless the arguments follow the vocabulary. Nothing is written here.

    Messages never echo the note, so a refusal cannot put a control character on the terminal.
    """

    if decision not in DECISIONS:
        raise ResolutionRefusedError(f"unknown decision (expected one of {', '.join(DECISIONS)})")
    if decision == ACCEPTED_UNKNOWN:
        if evidence is not None:
            raise ResolutionRefusedError("ACCEPTED_UNKNOWN records no established outcome and takes no evidence")
    elif evidence not in EVIDENCE_VALUES:
        raise ResolutionRefusedError(f"{decision} requires evidence, one of {', '.join(EVIDENCE_VALUES)}")
    require_text("the note", note)
    if not note.strip():
        raise ResolutionRefusedError("a note is required and must not be empty")
    if len(note) > NOTE_MAX_LENGTH:
        raise ResolutionRefusedError(f"the note is longer than {NOTE_MAX_LENGTH} characters")
    if any(_is_control(char) for char in note):
        raise ResolutionRefusedError("the note contains a control character (U+0000 to U+001F or U+007F)")
