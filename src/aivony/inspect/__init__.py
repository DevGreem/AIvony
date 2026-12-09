"""Deterministic data and code inspection: templates, matching, and verdict application."""

from __future__ import annotations

from .apply import apply_checks
from .checks import NO_TEMPLATE_ID, TEMPLATE_IDS, not_run_checks, run_checks

__all__ = [
    "NO_TEMPLATE_ID",
    "TEMPLATE_IDS",
    "apply_checks",
    "not_run_checks",
    "run_checks",
]
