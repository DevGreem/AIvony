"""Confidence presentation for the Markdown and UI views.

The dossier JSON keeps the discrete ``low``/``medium``/``high`` enum because the
policy, the linter, and the schema operate on levels. Rendered views add the
percentage band of the policy rubric so a reader can see the width of the scale:

- ``low``: 0–40%
- ``medium``: 40–70%
- ``high``: 70–100%

These bands are the rubric ranges the policy defines; they are not calibrated
probabilities and MUST NOT be read as one.
"""

from __future__ import annotations

from typing import Final

from aivony.types import Confidence

_BANDS: Final[dict[str, str]] = {
    Confidence.LOW.value: "0–40%",
    Confidence.MEDIUM.value: "40–70%",
    Confidence.HIGH.value: "70–100%",
}


def confidence_band(value: Confidence | str) -> str | None:
    """Return the rubric band for a confidence level, or ``None`` if unknown."""
    return _BANDS.get(str(value))


def confidence_label(value: Confidence | str) -> str:
    """Render a confidence level with its rubric band, e.g. ``medium (40–70%)``.

    An unknown value passes through unchanged so rendering never crashes on a
    record that validation has not seen yet.
    """
    level = str(value)
    band = _BANDS.get(level)
    return level if band is None else f"{level} ({band})"


__all__ = ["confidence_band", "confidence_label"]
