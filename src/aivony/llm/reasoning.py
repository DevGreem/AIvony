"""Defensive extraction and bounding of provider reasoning traces.

Providers disagree on how they expose reasoning: some use a
``reasoning_content`` string, others a ``reasoning`` field, and some return a
list of text parts. The extractor accepts every documented shape and never
raises, because a reasoning trace is optional metadata: a malformed value must
degrade to an empty string instead of failing a successful completion.
"""

from __future__ import annotations

from typing import Final, cast

from ..types import MAX_REASONING_CHARS_PER_CALL

_REASONING_ATTRIBUTES: Final[tuple[str, str]] = ("reasoning_content", "reasoning")
_TRUNCATION_MARKER: Final[str] = "\n[reasoning truncated]"


def extract_reasoning(message: object) -> str:
    """Return the normalized reasoning text of one chat message, or ``""``.

    ``reasoning_content`` wins over ``reasoning``. A string is used as is; a
    list is joined with newlines after keeping only string items, items with a
    string ``text`` attribute, and mappings with a string ``"text"`` value.
    Every other shape is ignored, and an unexpected object never raises.
    """

    try:
        for attribute in _REASONING_ATTRIBUTES:
            text = _normalize(getattr(message, attribute, None)).strip()
            if text:
                return text
    except Exception:  # noqa: BLE001 - optional metadata must never raise
        # Reasoning is optional metadata; an exotic object must not break a
        # successful provider response.
        return ""
    return ""


def truncate_reasoning(text: str) -> tuple[str, bool]:
    """Bound one reasoning trace, reporting whether it was truncated."""

    if len(text) > MAX_REASONING_CHARS_PER_CALL:
        return text[:MAX_REASONING_CHARS_PER_CALL] + _TRUNCATION_MARKER, True
    return text, False


def _normalize(value: object) -> str:
    """Flatten one reasoning value into plain text without raising."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in cast(list[object], value):
            part = _part_text(item)
            if part:
                parts.append(part)
        return "\n".join(parts)
    return ""


def _part_text(item: object) -> str:
    """Read one reasoning list item as text, ignoring unknown shapes."""
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        text = cast(dict[str, object], item).get("text")
        return text if isinstance(text, str) else ""
    attribute = getattr(item, "text", None)
    return attribute if isinstance(attribute, str) else ""
