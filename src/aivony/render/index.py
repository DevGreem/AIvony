"""Render ``index.md``: one compact row for every input paper.

The index is a projection of the ``papers`` table plus the published dossier
that belongs to each paper. Papers without a ``papers`` row are still listed as
``not_reviewed``; a failed paper keeps its failure reason. Cost and elapsed time
are shown as ``unavailable`` when no measured value exists, never as a measured
zero.
"""

from __future__ import annotations

from dataclasses import dataclass

from .confidence import confidence_display


@dataclass(frozen=True, slots=True)
class IndexEntry:
    """One row of the run index."""

    paper_id: str
    title: str | None
    status: str
    reason: str | None
    recommendation: str | None
    recommendation_confidence: str | None
    recommendation_confidence_percent: int | None
    verified: int | None
    contradicted: int | None
    cannot_assess: int | None
    execution_status: str | None
    excluded: int | None
    validation_status: str | None
    elapsed_ms: int | None
    cost_usd: float | None


def render_index(
    entries: list[IndexEntry],
    run_id: str,
    name: str | None = None,
) -> str:
    """Render the paper index as a deterministic Markdown table.

    A non-empty run name leads the heading; the run ID stays visible as the
    stable identifier in parentheses.
    """
    display_name = "" if name is None else _inline(name)
    heading = f"{display_name} ({_inline(run_id)})" if display_name else _inline(run_id)
    lines: list[str] = [
        f"# Paper index: {heading}",
        "",
        (
            "One row per input paper. Failed and not-reviewed papers stay in the "
            "index; `unavailable` marks a value the run did not measure. "
            "Confidence shows the reviewer's exact percentage and the level derived "
            "from it (for example `72% (high)`). The percentage is a confidence "
            "score, not a calibrated probability."
        ),
        "",
        (
            "| Paper | Title | Status | Reason | Recommendation | Confidence | "
            "Verified | Contradicted | Cannot be assessed | Execution | Excluded | "
            "Validation | Time | Cost |"
        ),
        ("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"),
    ]
    ordered = sorted(entries, key=lambda entry: entry.paper_id)
    for entry in ordered:
        cells = [
            entry.paper_id,
            entry.title or "-",
            entry.status,
            entry.reason or "-",
            entry.recommendation or "-",
            confidence_display(
                entry.recommendation_confidence_percent,
                entry.recommendation_confidence,
            ),
            _count(entry.verified),
            _count(entry.contradicted),
            _count(entry.cannot_assess),
            entry.execution_status or "unavailable",
            _count(entry.excluded),
            entry.validation_status or "not_run",
            _duration(entry.elapsed_ms),
            _cost(entry.cost_usd),
        ]
        lines.append("| " + " | ".join(_cell(cell) for cell in cells) + " |")

    published = sum(1 for entry in ordered if entry.status == "ok")
    failed = sum(1 for entry in ordered if entry.status == "failed")
    not_reviewed = sum(1 for entry in ordered if entry.status == "not_reviewed")
    lines.extend(
        [
            "",
            (
                f"Total: {len(ordered)} paper(s); {published} published; "
                f"{failed} failed; {not_reviewed} not reviewed."
            ),
            "",
        ]
    )
    return "\n".join(lines)


def _count(value: int | None) -> str:
    """Render an optional count, distinguishing zero from unavailable."""
    return "unavailable" if value is None else str(value)


def _duration(value: int | None) -> str:
    """Render elapsed milliseconds in a compact human form."""
    if value is None:
        return "unavailable"
    if value < 1000:
        return f"{value} ms"
    return f"{value / 1000:.1f} s"


def _cost(value: float | None) -> str:
    """Render a measured cost; ``None`` is unavailable, not a zero cost."""
    if value is None:
        return "unavailable"
    return f"${value:.4f}"


def _inline(text: str) -> str:
    """Collapse whitespace for a heading or paragraph value."""
    return " ".join(text.split())


def _cell(text: str) -> str:
    """Collapse whitespace and escape a Markdown table separator."""
    return _inline(text).replace("|", "\\|")


__all__ = ["IndexEntry", "render_index"]
