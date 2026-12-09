"""Dossier validation: pure rules, the linter, and deterministic repair."""

from __future__ import annotations

from .linter import lint, repair, write_validation
from .rules import (
    ALL_RULES,
    RuleContext,
    SpanResolver,
    check_basis_refs,
    check_confidence,
    check_evidence_requirements,
    check_locator_resolution,
    check_matrix,
    check_no_raw_numeric_literals,
    check_parse_quality,
    check_placeholder_resolution,
    check_policy_version,
    check_quarantine,
    check_recommendation,
    check_required_sections,
    check_schema,
    check_summary_word_count,
    check_too_long,
    check_type_disputes,
    check_verdict_vocabulary,
)

__all__ = [
    "ALL_RULES",
    "RuleContext",
    "SpanResolver",
    "check_basis_refs",
    "check_confidence",
    "check_evidence_requirements",
    "check_locator_resolution",
    "check_matrix",
    "check_no_raw_numeric_literals",
    "check_parse_quality",
    "check_placeholder_resolution",
    "check_policy_version",
    "check_quarantine",
    "check_recommendation",
    "check_required_sections",
    "check_schema",
    "check_summary_word_count",
    "check_too_long",
    "check_type_disputes",
    "check_verdict_vocabulary",
    "lint",
    "repair",
    "write_validation",
]
