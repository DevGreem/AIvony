"""Render ``collection_summary.md`` from a validated collection record.

The Markdown view names every paper, claim, and locator behind each assertion.
A summary that is not assessed or could not be produced keeps an explicit status
and reason instead of presenting an invented finding.
"""

from __future__ import annotations

from aivony.types import CollectionSummaryRecord, SummaryAssertion, locator_human

_SECTION_TITLES = (
    ("conflicts", "Conflicting findings"),
    ("shared_data", "Shared data"),
    ("further_evidence", "Further evidence needed"),
)


def render_collection_summary(
    record: CollectionSummaryRecord,
    *,
    run_id: str,
    status: str,
    reason: str | None,
    assessed_papers: int,
    summarizer_status: str,
    summarizer_reason: str | None,
    synthesis: str | None = None,
) -> str:
    """Render the collection summary with its publication metadata."""
    lines: list[str] = [
        f"# Collection summary: {_inline(run_id)}",
        "",
        f"- **Status:** {_inline(status)}",
        f"- **Assessed papers:** {assessed_papers}",
    ]
    if reason is not None:
        lines.append(f"- **Reason:** {_inline(reason)}")
    summarizer = _inline(summarizer_status)
    if summarizer_reason is not None:
        summarizer += f" ({_inline(summarizer_reason)})"
    lines.extend(
        [
            f"- **Summarizer:** {summarizer}",
            "",
        ]
    )

    has_assertions = bool(record.conflicts or record.shared_data or record.further_evidence)
    if status != "ok" and not has_assertions:
        # A single-dossier run has nothing to assess. Three empty "Not assessed"
        # sections would add noise without evidence, so state the outcome once
        # and keep the deterministic synthesis.
        lines.extend(["Cross-paper findings cannot be assessed.", ""])
        if synthesis is not None and synthesis.strip():
            lines.extend(["## Synthesis", "", _inline(synthesis), ""])
        return "\n".join(lines).rstrip() + "\n"

    if status != "ok":
        detail = (
            "Cross-paper findings cannot be assessed."
            if status == "not_assessed"
            else "No cross-paper finding is reported because the summary was not produced."
        )
        lines.extend([detail, ""])

    sections = (
        ("conflicts", record.conflicts),
        ("shared_data", record.shared_data),
        ("further_evidence", record.further_evidence),
    )
    for key, title in _SECTION_TITLES:
        assertions = next(items for section_key, items in sections if section_key == key)
        lines.extend([f"## {title}", ""])
        if status != "ok":
            lines.extend(["_Not assessed._", ""])
            continue
        if not assertions:
            lines.extend(["_None found._", ""])
            continue
        lines.extend(_assertion_block(assertions, title))
        lines.append("")

    if synthesis is not None and synthesis.strip():
        lines.extend(["## Synthesis", "", _inline(synthesis), ""])
    return "\n".join(lines).rstrip() + "\n"


def _assertion_block(assertions: list[SummaryAssertion], title: str) -> list[str]:
    """Render one section's assertions with their references."""
    lines: list[str] = []
    for index, assertion in enumerate(assertions, start=1):
        lines.extend(
            [
                f"### {title.removesuffix('s')} {index}",
                "",
                _inline(assertion.text),
                "",
                f"- **Papers:** {_refs(assertion.paper_refs)}",
                f"- **Claims:** {_refs(assertion.claim_refs) or '-'}",
                f"- **Locators:** {_locators(assertion)}",
            ]
        )
        if assertion.inference:
            reason = assertion.inference_reason or "no reason recorded"
            lines.append(f"- **Inference:** {_inline(reason)}")
        lines.append("")
    return lines


def _refs(values: list[str]) -> str:
    """Render a list of references as inert code spans."""
    return ", ".join(_literal(value) for value in values) if values else ""


def _locators(assertion: SummaryAssertion) -> str:
    """Render human locators, or note that the assertion is inference-only."""
    if assertion.locators:
        return "; ".join(_literal(locator_human(locator)) for locator in assertion.locators)
    return "-"


def _literal(value: str) -> str:
    """Render a free value as an inert inline code span."""
    flat = _inline(value)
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


def _inline(text: str) -> str:
    """Collapse whitespace for a Markdown value."""
    return " ".join(text.split())


__all__ = ["render_collection_summary"]
