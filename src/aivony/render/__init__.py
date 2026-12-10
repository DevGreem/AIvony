"""Dossier, index, collection-summary, and run-log rendering."""

from __future__ import annotations

from .confidence import confidence_band, confidence_label
from .index import IndexEntry, render_index
from .json import dossier_dict, dossier_json
from .markdown import render_dossier
from .placeholders import (
    ExpandedText,
    PlaceholderError,
    PlaceholderResolver,
    compute_derived,
    expand_text,
)
from .run_log import (
    build_run_log,
    check_run_log_schema,
    run_log_json,
    run_log_json_schema,
    run_log_schema_bytes,
    write_run_log_schema,
)
from .summary import render_collection_summary

# Stable aliases that match the module names.
render_summary = render_collection_summary
render_run_log = run_log_json

__all__ = [
    "ExpandedText",
    "IndexEntry",
    "PlaceholderError",
    "PlaceholderResolver",
    "build_run_log",
    "check_run_log_schema",
    "compute_derived",
    "confidence_band",
    "confidence_label",
    "dossier_dict",
    "dossier_json",
    "expand_text",
    "render_collection_summary",
    "render_dossier",
    "render_index",
    "render_run_log",
    "render_summary",
    "run_log_json",
    "run_log_json_schema",
    "run_log_schema_bytes",
    "write_run_log_schema",
]
