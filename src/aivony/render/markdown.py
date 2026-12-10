"""Markdown rendering derived from the canonical dossier record.

The Markdown artifact is a view: every fact comes from ``DossierRecord``, quotes
are expanded from stored spans, citations use ``locator_human``, and bounding
boxes remain JSON-only.
"""

from __future__ import annotations

from typing import Any, cast

from aivony.types import Claim, DossierRecord, EvidenceRef, locator_human

from .escaping import escape_cell, escape_inline
from .placeholders import PlaceholderError, PlaceholderResolver, expand_text

_MAX_QUOTE_WORDS = 25


def render_dossier(record: DossierRecord, resolver: PlaceholderResolver) -> str:
    """Render the full dossier as Markdown with the seven required sections."""
    lines: list[str] = [f"# Dossier: {_literal(record.paper_id)}", ""]
    if record.title:
        lines.extend([f"**Title:** {escape_inline(record.title)}", ""])
    lines.extend(
        [
            f"- **Status:** {escape_inline(record.status.value)}",
            f"- **Schema version:** {escape_inline(record.schema_version)}",
            f"- **Policy version:** {escape_inline(record.policy_version)}",
        ]
    )
    if record.failure_reason:
        lines.append(f"- **Failure reason:** {_literal(record.failure_reason)}")
    if record.sections_not_assessed:
        joined = ", ".join(escape_inline(section) for section in record.sections_not_assessed)
        lines.append(f"- **Sections not assessed:** {joined}")
    lines.append("")

    lines.extend(_summary_section(record, resolver))
    lines.extend(_main_claims_section(record, resolver))
    lines.extend(_evidence_section(record, resolver))
    lines.extend(_data_code_section(record))
    lines.extend(_gaps_section(record, resolver))
    lines.extend(_questions_section(record, resolver))
    lines.extend(_recommendation_section(record, resolver))
    lines.extend(_excluded_files_section(record))
    lines.extend(_safety_flags_section(record))
    lines.extend(_parse_quality_section(record))
    return "\n".join(lines).rstrip() + "\n"


def _summary_section(record: DossierRecord, resolver: PlaceholderResolver) -> list[str]:
    return ["## Summary", "", _block(record.summary, record, resolver), ""]


def _main_claims_section(record: DossierRecord, resolver: PlaceholderResolver) -> list[str]:
    lines = ["## Main claims", ""]
    if not record.main_claims:
        return [*lines, "_None recorded._", ""]
    verdicts = {entry.claim_id: entry.verdict for entry in record.evidence_check}
    lines.extend(
        [
            "| ID | Claim | Type | Main/central | Verdict | Reason | Basis | Confidence |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for claim in record.main_claims:
        verdict = verdicts.get(claim.id)
        claim_text = _quote_text(claim.text, record, resolver)
        role = _role(claim)
        claim_type = claim.claim_type.value if claim.claim_type is not None else "-"
        if verdict is None:
            verdict_cells = ("not assessed", "-", "-", "-")
        else:
            verdict_cells = (
                verdict.value.value,
                verdict.reason_code.value,
                verdict.basis_code.value,
                verdict.evidence_confidence.value,
            )
        cells = [
            claim.id,
            claim_text,
            claim_type,
            role,
            *verdict_cells,
        ]
        lines.append("| " + " | ".join(_table_cell(cell) for cell in cells) + " |")
    lines.append("")
    return lines


def _evidence_section(record: DossierRecord, resolver: PlaceholderResolver) -> list[str]:
    lines = ["## Evidence check", ""]
    if not record.evidence_check:
        return [*lines, "_None recorded._", ""]
    claims = {claim.id: claim for claim in record.main_claims}
    for entry in record.evidence_check:
        claim = claims.get(entry.claim_id)
        title = _literal(entry.claim_id)
        if claim is not None:
            quoted = escape_inline(_quote_text(claim.text, record, resolver))
            title = f"{_literal(entry.claim_id)} — {quoted}"
        lines.extend(
            [
                f"### {title}",
                "",
                f"- **Verdict:** {escape_inline(entry.verdict.value.value)}",
                f"- **Reason:** {escape_inline(entry.verdict.reason_code.value)}",
                f"- **Basis:** {escape_inline(entry.verdict.basis_code.value)}",
                (
                    "- **Evidence confidence:** "
                    f"{escape_inline(entry.verdict.evidence_confidence.value)} — "
                    f"{_inline(entry.verdict.evidence_confidence_rationale, record, resolver)}"
                ),
            ]
        )
        if entry.verdict.basis_refs:
            refs = ", ".join(_literal(ref) for ref in entry.verdict.basis_refs)
            lines.append(f"- **Basis refs:** {refs}")
        if entry.verdict.evidence_refs:
            lines.append("- **Evidence:**")
            for reference in entry.verdict.evidence_refs:
                lines.append(f"  - {_evidence_line(reference, record, resolver)}")
        lines.append("")
    return lines


def _evidence_line(
    reference: EvidenceRef,
    record: DossierRecord,
    resolver: PlaceholderResolver,
) -> str:
    citation = _literal(locator_human(reference.locator))
    quote = escape_inline(_quote_text(reference.text, record, resolver))
    match = "-"
    if reference.matches_claim is True:
        match = "supports"
    elif reference.matches_claim is False:
        match = "conflicts"
    return (
        f"{citation} ({escape_inline(reference.tier.value)}, "
        f"{escape_inline(reference.source_kind.value)}, {match}): “{quote}”"
    )


def _data_code_section(record: DossierRecord) -> list[str]:
    section = record.data_code_check
    lines = [
        "## Data and code check",
        "",
        f"- **Execution status:** {escape_inline(section.execution_status.value)}",
        f"- **Isolation tier:** {escape_inline(section.isolation_tier.value)}",
    ]
    files = ", ".join(_literal(file) for file in section.files) if section.files else "-"
    tiers = ", ".join(escape_inline(tier.value) for tier in section.tiers) if section.tiers else "-"
    lines.extend([f"- **Files:** {files}", f"- **Evidence tiers:** {tiers}"])
    if section.outcomes:
        lines.append("- **Outcomes:**")
        lines.extend(f"  - {escape_inline(outcome)}" for outcome in section.outcomes)
    if section.checks:
        lines.extend(
            [
                "",
                "| ID | Claim | Template | Status | Output | Locator |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        for check in section.checks:
            locator = locator_human(check.locator) if check.locator is not None else "-"
            cells = [
                check.check_id,
                check.claim_id,
                check.template_id,
                check.status.value,
                check.output or "-",
                locator,
            ]
            lines.append("| " + " | ".join(_table_cell(cell) for cell in cells) + " |")
    lines.append("")
    return lines


def _gaps_section(record: DossierRecord, resolver: PlaceholderResolver) -> list[str]:
    lines = ["## Reporting gaps", ""]
    if not record.reporting_gaps:
        return [*lines, "_None reported._", ""]
    for gap in record.reporting_gaps:
        lines.append(
            f"- **{_literal(gap.id)}** ({escape_inline(gap.gap_type.value)}): "
            f"{_inline(gap.text, record, resolver)}"
        )
        if gap.basis_refs:
            refs = ", ".join(_literal(ref) for ref in gap.basis_refs)
            lines.append(f"  - Basis: {refs}")
        if gap.inference:
            reason = gap.inference_reason or "no reason recorded"
            lines.append(f"  - Inference: {escape_inline(reason)}")
    lines.append("")
    return lines


def _questions_section(record: DossierRecord, resolver: PlaceholderResolver) -> list[str]:
    lines = ["## Questions for the authors", ""]
    if not record.questions:
        return [*lines, "_None recorded._", ""]
    for index, question in enumerate(record.questions, start=1):
        lines.append(f"{index}. {_inline(question.text, record, resolver)}")
        if question.basis_refs:
            refs = ", ".join(_literal(ref) for ref in question.basis_refs)
            lines.append(f"   - Basis: {refs}")
        if question.inference:
            reason = question.inference_reason or "no reason recorded"
            lines.append(f"   - Inference: {escape_inline(reason)}")
    lines.append("")
    return lines


def _recommendation_section(record: DossierRecord, resolver: PlaceholderResolver) -> list[str]:
    lines = ["## Recommendation", ""]
    recommendation = record.recommendation
    if recommendation is None:
        return [*lines, "_No recommendation._", ""]
    lines.extend(
        [
            f"- **Decision:** {escape_inline(recommendation.decision.value)}",
            f"- **Confidence:** {escape_inline(recommendation.confidence.value)}",
            f"- **Rationale:** {_inline(recommendation.rationale, record, resolver)}",
        ]
    )
    if recommendation.basis_refs:
        refs = ", ".join(_literal(ref) for ref in recommendation.basis_refs)
        lines.append(f"- **Basis:** {refs}")
    lines.append("")
    return lines


def _excluded_files_section(record: DossierRecord) -> list[str]:
    lines = ["## Excluded files", ""]
    if not record.excluded_files:
        return [*lines, "_None._", ""]
    lines.extend(
        [
            "| Path | Reason | Label | Kind | Page | Span |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for excluded in record.excluded_files:
        page = str(excluded.page) if excluded.page is not None else "-"
        span = _literal_cell(excluded.span_id) if excluded.span_id else "-"
        cells = [excluded.path, excluded.reason, excluded.label, excluded.kind, page]
        escaped = " | ".join(_table_cell(cell) for cell in cells)
        lines.append(f"| {escaped} | {span} |")
    lines.append("")
    return lines


def _safety_flags_section(record: DossierRecord) -> list[str]:
    """Render instruction-like span IDs and warnings stored in metadata."""
    instruction_spans = _metadata_strings(record.metadata, "instruction_like_spans")
    warnings = _metadata_strings(record.metadata, "warnings")
    if not instruction_spans and not warnings:
        return []
    lines = ["## Safety flags", ""]
    if instruction_spans:
        refs = ", ".join(_literal(span) for span in instruction_spans)
        lines.append(f"- **Instruction-like spans:** {refs}")
    if warnings:
        lines.append("- **Warnings:**")
        lines.extend(f"  - {escape_inline(warning)}" for warning in warnings)
    lines.append("")
    return lines


def _metadata_strings(metadata: dict[str, Any], key: str) -> list[str]:
    """Read a metadata list of strings, ignoring missing or malformed values."""
    value = metadata.get(key)
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for item in cast(list[object], value):
        if item is None:
            continue
        text = item if isinstance(item, str) else str(item)
        normalized = " ".join(text.split())
        if normalized:
            items.append(normalized)
    return items


def _parse_quality_section(record: DossierRecord) -> list[str]:
    lines = ["## Parse quality", ""]
    if not record.parse_quality:
        return [*lines, "_None recorded._", ""]
    lines.extend(
        [
            "| Page | Chars | Tables | Figures | Figures with caption | Skipped |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for page in record.parse_quality:
        cells = [
            str(page.page),
            str(page.chars),
            str(page.tables),
            str(page.figures),
            str(page.figures_with_caption),
            page.skipped_reason or "-",
        ]
        lines.append("| " + " | ".join(_table_cell(cell) for cell in cells) + " |")
    lines.append("")
    return lines


def _block(text: str, record: DossierRecord, resolver: PlaceholderResolver) -> str:
    """Expand a free-text block, flatten it to one paragraph, and escape it."""
    expanded = _expand(text, record, resolver)
    return escape_inline(expanded) if expanded.strip() else "_None recorded._"


def _inline(text: str, record: DossierRecord, resolver: PlaceholderResolver) -> str:
    """Expand and escape a record value inserted into an inline text context."""
    return escape_inline(_expand(text, record, resolver))


def _quote_text(text: str, record: DossierRecord, resolver: PlaceholderResolver) -> str:
    """Return plain text truncated to the quote word cap.

    The caller applies the escape that matches its context: ``escape_cell`` in a
    table or ``escape_inline`` in prose, so the quote is escaped exactly once.
    """
    expanded = _expand(text, record, resolver)
    words = expanded.split()
    if len(words) > _MAX_QUOTE_WORDS:
        return " ".join(words[:_MAX_QUOTE_WORDS]) + " …"
    return " ".join(words)


def _expand(text: str, record: DossierRecord, resolver: PlaceholderResolver) -> str:
    try:
        return expand_text(text, record, resolver).text
    except PlaceholderError:
        # Publication is blocked by the linter; rendering must not crash.
        return text


def _literal(text: str) -> str:
    """Render a free value as an inert inline code span.

    Newlines and Markdown control characters stay literal inside the code span,
    so identifiers and file names cannot inject links or headings.
    """
    flat = " ".join(text.split())
    if not flat:
        return "` `"
    longest = 0
    current = 0
    for character in flat:
        if character == "`":
            current += 1
            longest = max(longest, current)
        else:
            current = 0
    fence = "`" * (longest + 1)
    padding = " " if flat.startswith("`") or flat.endswith("`") else ""
    return f"{fence}{padding}{flat}{padding}{fence}"


def _literal_cell(text: str) -> str:
    """Render an inert code span that cannot split a table cell on ``|``."""
    return _literal(text).replace("|", "\\|")


def _table_cell(text: str) -> str:
    """Escape a table cell, keeping the renderer's missing-value marker raw."""
    return text if text == "-" else escape_cell(text)


def _role(claim: Claim) -> str:
    roles: list[str] = []
    if claim.is_main:
        roles.append("main")
    if claim.is_central:
        roles.append("central")
    return ", ".join(roles) if roles else "-"
