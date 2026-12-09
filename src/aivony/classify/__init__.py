"""Deterministic ingestion classification: names, headers, and manifests."""

from __future__ import annotations

from .manifests import PageManifests
from .pages import HeldRecord, classify_pages
from .rules import (
    PROHIBITED_LABELS,
    LabelResult,
    classify_file,
    classify_header,
    classify_name,
    is_instruction_like,
    redact_header,
)

__all__ = [
    "PROHIBITED_LABELS",
    "HeldRecord",
    "LabelResult",
    "PageManifests",
    "classify_file",
    "classify_header",
    "classify_name",
    "classify_pages",
    "is_instruction_like",
    "redact_header",
]
