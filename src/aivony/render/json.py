"""Canonical JSON rendering for a dossier record.

The public artifact truncates every evidence quote to the same 25-word cap used
by Markdown. The in-memory ``DossierRecord`` keeps the full stored text so the
linter can still verify it against the span.
"""

from __future__ import annotations

import json
from typing import Any, cast

from aivony.types import DossierRecord

_MAX_QUOTE_WORDS = 25


def dossier_dict(record: DossierRecord) -> dict[str, Any]:
    """Serialize a dossier to its public JSON mapping with stable field order."""
    payload: dict[str, Any] = record.model_dump(mode="json")
    _truncate_evidence_quotes(payload)
    return payload


def dossier_json(record: DossierRecord) -> str:
    """Render the canonical public dossier JSON artifact.

    The trailing newline and two-space indentation keep regenerated artifacts
    byte-stable. Non-ASCII prose is preserved instead of escaped.
    """
    return json.dumps(dossier_dict(record), indent=2, ensure_ascii=False) + "\n"


def _truncate_evidence_quotes(payload: dict[str, Any]) -> None:
    """Truncate every serialized ``EvidenceRef.text`` in place."""
    evidence_check = payload.get("evidence_check")
    if isinstance(evidence_check, list):
        for entry in cast(list[dict[str, Any]], evidence_check):
            verdict = entry.get("verdict")
            if not isinstance(verdict, dict):
                continue
            references = cast(dict[str, Any], verdict).get("evidence_refs")
            if isinstance(references, list):
                for reference in cast(list[dict[str, Any]], references):
                    _truncate_reference(reference)

    data_code_check = payload.get("data_code_check")
    if isinstance(data_code_check, dict):
        checks = cast(dict[str, Any], data_code_check).get("checks")
        if isinstance(checks, list):
            for check in cast(list[dict[str, Any]], checks):
                reference = check.get("evidence_ref")
                if isinstance(reference, dict):
                    _truncate_reference(cast(dict[str, Any], reference))


def _truncate_reference(reference: dict[str, Any]) -> None:
    """Apply the public quote cap to one serialized evidence reference."""
    text = reference.get("text")
    if isinstance(text, str):
        reference["text"] = _truncate_quote(text)


def _truncate_quote(text: str, max_words: int = _MAX_QUOTE_WORDS) -> str:
    """Cap a quote at ``max_words`` words, adding an ellipsis when truncated."""
    words = text.split()
    if len(words) <= max_words:
        return text
    return " ".join(words[:max_words]) + " …"
