"""The dossier linter and its only deterministic repair.

The linter validates the canonical record and returns a report. It never writes
a dossier; the caller publishes only after ``report.ok`` is true. Repair is
limited to placeholder re-materialization and whitespace normalization so it
cannot invent a missing section, verdict, or basis.
"""

from __future__ import annotations

import json
from pathlib import Path

from aivony.render.placeholders import expand_text
from aivony.types import DossierRecord, Recommendation, ValidationFinding, ValidationReport

from .rules import ALL_RULES, RuleContext, SpanResolver


def lint(record: DossierRecord, resolver: SpanResolver, run_id: str) -> ValidationReport:
    """Run every rule and collect the findings for one dossier."""
    context = RuleContext(record=record, resolver=resolver, run_id=run_id)
    findings: list[ValidationFinding] = []
    for rule in ALL_RULES:
        findings.extend(rule(context))
    return ValidationReport(paper_id=record.paper_id, findings=findings, repaired=False)


def repair(record: DossierRecord, resolver: SpanResolver) -> DossierRecord:
    """Re-materialize placeholders and normalize whitespace, nothing more.

    Unknown or arithmetically invalid placeholders are left untouched so the
    linter can reject them instead of hiding the failure.
    """
    evidence_check = [
        entry.model_copy(
            update={
                "verdict": entry.verdict.model_copy(
                    update={
                        "evidence_confidence_rationale": _repair_text(
                            entry.verdict.evidence_confidence_rationale,
                            record,
                            resolver,
                        )
                    }
                )
            }
        )
        for entry in record.evidence_check
    ]
    gaps = [
        gap.model_copy(update={"text": _repair_text(gap.text, record, resolver)})
        for gap in record.reporting_gaps
    ]
    questions = [
        question.model_copy(update={"text": _repair_text(question.text, record, resolver)})
        for question in record.questions
    ]
    recommendation: Recommendation | None = None
    if record.recommendation is not None:
        recommendation = record.recommendation.model_copy(
            update={"rationale": _repair_text(record.recommendation.rationale, record, resolver)}
        )
    return record.model_copy(
        update={
            "summary": _repair_text(record.summary, record, resolver),
            "evidence_check": evidence_check,
            "reporting_gaps": gaps,
            "questions": questions,
            "recommendation": recommendation,
        }
    )


def write_validation(report: ValidationReport, path: Path) -> None:
    """Write ``validation.json`` for a rejected dossier.

    ``path`` may be the target file or the paper directory; a path without a
    ``.json`` suffix is treated as the directory that receives the artifact.
    """
    target = path if path.suffix == ".json" else path / "validation.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"
    target.write_text(payload, encoding="utf-8", newline="\n")


def _repair_text(text: str, record: DossierRecord, resolver: SpanResolver) -> str:
    """Expand placeholders when possible and collapse all whitespace runs."""
    try:
        expanded = expand_text(text, record, resolver).text
    except ValueError:
        expanded = text
    return " ".join(expanded.split())
