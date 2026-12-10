"""Markdown rendering derived from the canonical dossier record.

The Markdown artifact is a view: every fact comes from ``DossierRecord``, quotes
are expanded from stored spans, citations use ``locator_human``, and bounding
boxes remain JSON-only.
"""

from __future__ import annotations

from typing import Any, cast

from aivony.types import (
    CheckStatus,
    Claim,
    DossierRecord,
    EvidenceRef,
    IsolationTier,
    locator_human,
)

from .confidence import confidence_label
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
    lines.extend(_resources_section(record))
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
                confidence_label(verdict.evidence_confidence),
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
                    f"{escape_inline(confidence_label(entry.verdict.evidence_confidence))} — "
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
    if section.isolation_tier is IsolationTier.PROCESS:
        lines.append(
            "- **Isolation disclosure:** the process tier is not a security boundary; "
            "network access is best-effort off."
        )
    files = ", ".join(_literal(file) for file in section.files) if section.files else "-"
    tiers = ", ".join(escape_inline(tier.value) for tier in section.tiers) if section.tiers else "-"
    lines.extend([f"- **Files:** {files}", f"- **Evidence tiers:** {tiers}"])
    if section.outcomes:
        lines.append("- **Outcomes:**")
        lines.extend(f"  - {escape_inline(outcome)}" for outcome in section.outcomes)
    if section.checks:
        with_command = any(isinstance(check.inputs.get("command"), str) for check in section.checks)
        headers = ["ID", "Claim", "Template", "Status", "Reported", "Output", "Reason"]
        if with_command:
            headers.append("Command")
        headers.append("Locator")
        lines.extend(
            [
                "",
                "| " + " | ".join(headers) + " |",
                "| " + " | ".join("---" for _ in headers) + " |",
            ]
        )
        for check in section.checks:
            locator = locator_human(check.locator) if check.locator is not None else "-"
            reason = "-"
            if check.status is not CheckStatus.OK:
                value = check.inputs.get("reason")
                if isinstance(value, str) and value.strip():
                    reason = value
            cells = [
                check.check_id,
                check.claim_id,
                check.template_id,
                check.status.value,
                check.reported_value or "-",
                check.output or "-",
                reason,
            ]
            if with_command:
                command = check.inputs.get("command")
                cells.append(command if isinstance(command, str) and command else "-")
            cells.append(locator)
            lines.append("| " + " | ".join(_table_cell(cell) for cell in cells) + " |")
    lines.append("")
    return lines


def _resources_section(record: DossierRecord) -> list[str]:
    """Render the resolver status and catalog cards, never a resource body."""
    summary = record.metadata.get("resource_resolution")
    catalog = record.metadata.get("resource_catalog")
    if not isinstance(summary, dict) and not isinstance(catalog, list):
        return []
    lines = ["## Resources", ""]
    if isinstance(summary, dict):
        summary_fields = cast(dict[str, Any], summary)
        enabled = bool(summary_fields.get("enabled"))
        lines.append(f"- **Resolution:** {'enabled' if enabled else 'disabled'}")
        identifiers = summary_fields.get("identifiers")
        if isinstance(identifiers, list):
            values = [str(item) for item in cast(list[object], identifiers)]
            lines.append(f"- **Identifiers found:** {_join_literals(values)}")
        for key, label in (
            ("attempted", "Fetch attempts"),
            ("catalog_size", "Catalog cards"),
            ("evidence_cards", "Evidence-eligible cards"),
        ):
            value = summary_fields.get(key)
            if isinstance(value, int):
                lines.append(f"- **{label}:** {value}")
        failures = summary_fields.get("failure_classes")
        if isinstance(failures, list):
            values = [str(item) for item in cast(list[object], failures)]
            if values:
                lines.append(f"- **Failure classes:** {_join_literals(values)}")
        note = summary_fields.get("note")
        if isinstance(note, str) and note.strip():
            lines.append(f"- **Note:** {escape_inline(note)}")
    cards = _catalog_cards(cast(object, catalog))
    if cards:
        lines.extend(
            [
                "",
                "| ID | Name | Type | Access | Independence | License | Hash | Evidence |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for card in cards:
            lines.append("| " + " | ".join(card) + " |")
    lines.append("")
    return lines


def _catalog_cards(raw: object) -> list[list[str]]:
    """Render catalog card dicts as escaped table rows without trusting their shape."""
    if not isinstance(raw, list):
        return []
    rows: list[list[str]] = []
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            continue
        card = cast(dict[str, object], item)
        resource_id = _text_field(card, "evidence_id") or _text_field(card, "resource_id")
        name = _text_field(card, "name") or "-"
        resource_type = _text_field(card, "resource_type") or "unknown"
        access = _text_field(card, "access_status") or "unknown"
        independence = _text_field(card, "independence") or "unknown"
        license_value = _text_field(card, "license") or "unknown"
        sha = _text_field(card, "sha256")
        hash_cell = "-" if sha is None else sha[:12]
        failure = _text_field(card, "failure_class")
        if failure is not None:
            evidence = f"unavailable ({failure})"
            evidence_cell = _table_cell(evidence)
        elif (
            access == "open"
            and independence == "independent"
            and sha is not None
            and resource_id is not None
        ):
            evidence_cell = _literal_cell(resource_id)
        elif access != "open":
            evidence = f"unavailable ({access})"
            evidence_cell = _table_cell(evidence)
        elif independence != "independent":
            evidence = f"unavailable ({independence})"
            evidence_cell = _table_cell(evidence)
        elif sha is None:
            evidence_cell = _table_cell("unavailable (no_evidence)")
        else:
            evidence_cell = _table_cell("unavailable")
        rows.append(
            [
                _table_cell(resource_id) if resource_id is not None else "-",
                _table_cell(name),
                _table_cell(resource_type),
                _table_cell(access),
                _table_cell(independence),
                _table_cell(license_value),
                _table_cell(hash_cell),
                evidence_cell,
            ]
        )
    return rows


def _text_field(card: dict[str, object], key: str) -> str | None:
    """Read a non-empty string field from a catalog card mapping."""
    value = card.get(key)
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text or None


def _join_literals(values: list[str]) -> str:
    """Join free values as inert code spans, or mark the list empty."""
    return ", ".join(_literal(value) for value in values) if values else "-"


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
            f"- **Confidence:** {escape_inline(confidence_label(recommendation.confidence))}",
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
    pages = sorted(record.parse_quality, key=lambda page: (page.file, page.page))
    multi_file = len({page.file for page in pages}) > 1
    headers = (["File"] if multi_file else []) + [
        "Page",
        "Chars",
        "Tables",
        "Figures",
        "Figures with caption",
        "Skipped",
    ]
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("| " + " | ".join("---" for _ in headers) + " |")
    for page in pages:
        cells = ([page.file] if multi_file else []) + [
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
