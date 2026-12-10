"""Confidence presentation for the Markdown and UI views.

The dossier JSON keeps both the reviewer's integer percentage and the discrete
``low``/``medium``/``high`` level derived from it. Rendered views show the two
together so a reader can compare recommendations while the level keeps the
percentage from being read as a calibrated probability:

- ``low``: 0–39
- ``medium``: 40–69
- ``high``: 70–100
"""

from __future__ import annotations

from aivony.types import Confidence


def confidence_display(percent: int | None, level: Confidence | str | None) -> str:
    """Render ``<percent>% (<level>)``; legacy records fall back to the level.

    A record without a level has nothing to show, and a record without a
    percentage is a v1 dossier that only carried the level.
    """
    if level is None:
        return "-"
    if percent is None:
        return str(level)
    return f"{percent}% ({level})"


__all__ = ["confidence_display"]
