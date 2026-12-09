"""Dossier rendering: placeholder expansion, canonical JSON, and Markdown."""

from __future__ import annotations

from .json import dossier_dict, dossier_json
from .markdown import render_dossier
from .placeholders import (
    ExpandedText,
    PlaceholderError,
    PlaceholderResolver,
    compute_derived,
    expand_text,
)

__all__ = [
    "ExpandedText",
    "PlaceholderError",
    "PlaceholderResolver",
    "compute_derived",
    "dossier_dict",
    "dossier_json",
    "expand_text",
    "render_dossier",
]
