"""Shared four-option MCQ normalization rules."""
from __future__ import annotations


def normalize_mcq(options, answer) -> tuple[list[str], str] | None:
    """Return four unique options and a canonical answer, or reject the item."""
    if not isinstance(options, list):
        return None
    cleaned = [str(option or "").strip()[:1000] for option in options]
    if len(cleaned) != 4 or any(not option for option in cleaned):
        return None
    if len({option.casefold() for option in cleaned}) != 4:
        return None

    value = str(answer or "").strip()
    match = next((option for option in cleaned if option.casefold() == value.casefold()), None)
    if match:
        return cleaned, match
    if len(value) == 1 and value.upper() in "ABCD":
        return cleaned, cleaned[ord(value.upper()) - ord("A")]
    return None
