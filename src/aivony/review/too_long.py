"""Too-long handling: request estimation, deterministic extract, and records.

The estimator decides whether the full review request fits the reviewer
provider's context. A paper above the configured threshold never reaches the
full reviewer call. ``stop`` publishes an honest system record with the
sections that were not assessed; ``summarize`` sends only a deterministic
extract (abstract, headings, table captions, and figure captions) to the
reviewer and caps the recommendation confidence at ``medium``.

Neither path invents a claim or a verdict for a section that was not reviewed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Final

from pydantic import ValidationError

import aivony.policy as policy_module
from aivony.llm import LLMClient, LLMError
from aivony.parse import Figure, ParsedDocument, SheetData, Table
from aivony.review.prompt import PolicyModule, build_review_request
from aivony.review.schema import ReviewRecommendation, ReviewResponse, review_response_schema
from aivony.types import (
    SCHEMA_VERSION,
    Claim,
    Confidence,
    DossierRecord,
    EvidenceTier,
    ExcludedFile,
    FileRecord,
    LLMRequest,
    LLMResponse,
    PageQuality,
    PaperStatus,
    Recommendation,
    Role,
    Span,
)

TOO_LONG_REASON: Final[str] = "too_long"
DEFAULT_OUTPUT_RESERVE_TOKENS: Final[int] = 4096
MAX_EXTRACT_SPANS: Final[int] = 8
MAX_EXTRACT_CHARS: Final[int] = 12_000
_ABSTRACT_SECTIONS: Final[frozenset[str]] = frozenset({"abstract", "summary"})
_FULL_TEXT_FALLBACK: Final[str] = "full text beyond the deterministic extract"
_DETERMINISTIC_SUMMARY: Final[str] = (
    "This paper exceeded the provider context limit. The review covers only the "
    "deterministic extract (abstract, headings, table captions, and figure captions); "
    "the sections listed as not assessed were not sent to the reviewer."
)
_PARTIAL_RATIONALE: Final[str] = (
    "This recommendation is based only on the deterministic extract; the paper was "
    "not reviewed in full."
)
_EXTRACT_NOTICE: Final[str] = (
    "TOO-LONG DETERMINISTIC EXTRACT: the paper exceeded the provider context limit. "
    "Only the abstract, headings, table captions, and figure captions are provided. "
    "Do not claim any verdict for a section that is not shown. The recommendation "
    "confidence must be medium or lower because the review is partial."
)


@dataclass(frozen=True, slots=True)
class TooLongEstimate:
    """The estimated request size against the provider context."""

    prompt_tokens: int
    output_reserve_tokens: int
    total_tokens: int
    threshold_tokens: int
    max_context: int
    threshold: float

    @property
    def over_threshold(self) -> bool:
        """Whether the request exceeds the configured fraction of the context."""
        return self.total_tokens > self.threshold_tokens

    def as_metadata(self) -> dict[str, Any]:
        """Return the estimate for the dossier metadata."""
        return {
            "prompt_tokens": self.prompt_tokens,
            "output_reserve_tokens": self.output_reserve_tokens,
            "total_tokens": self.total_tokens,
            "threshold_tokens": self.threshold_tokens,
            "max_context": self.max_context,
            "threshold": self.threshold,
        }


@dataclass(frozen=True, slots=True)
class TooLongExtract:
    """The deterministic subset that may reach the reviewer."""

    spans: list[Span]
    headings: list[str]
    table_captions: list[str]
    figure_captions: list[str]
    sections_not_assessed: list[str]

    def as_metadata(self) -> dict[str, Any]:
        """Return the extract for the dossier metadata."""
        return {
            "span_ids": [span.span_id for span in self.spans],
            "headings": list(self.headings),
            "table_captions": list(self.table_captions),
            "figure_captions": list(self.figure_captions),
            "sections_not_assessed": list(self.sections_not_assessed),
        }


class TooLongReviewError(Exception):
    """A summarize review response that cannot become a valid dossier."""

    reason: str

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def estimate_request_tokens(
    request: LLMRequest,
    *,
    output_reserve_tokens: int = DEFAULT_OUTPUT_RESERVE_TOKENS,
) -> int:
    """Estimate prompt plus reserved output tokens from the request text.

    The estimate is deliberately simple and deterministic: four characters per
    token for the messages and the embedded schema, plus the output reserve. It
    is a threshold guard, not a billing measurement.
    """
    characters = sum(len(message.content) for message in request.messages)
    if request.response_schema is not None:
        characters += len(
            json.dumps(
                request.response_schema,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    prompt_tokens = (characters + 3) // 4
    reserve = request.max_output_tokens or output_reserve_tokens
    return prompt_tokens + reserve


def estimate_review(
    parsed: ParsedDocument,
    visible_spans: list[Span],
    claims: list[Claim],
    policy: PolicyModule,
    *,
    max_context: int,
    threshold: float,
    max_output_tokens: int | None = None,
) -> TooLongEstimate:
    """Build the full review request and compare it with the provider context."""
    reserve = max_output_tokens or DEFAULT_OUTPUT_RESERVE_TOKENS
    tables, figures, previews = _review_parts(parsed, visible_spans)
    request = build_review_request(
        paper_id=parsed.paper_id,
        visible_spans=_eligible_spans(parsed, visible_spans),
        tables=tables,
        figures=figures,
        data_previews=previews,
        claims=claims,
        policy=policy,
        output_schema=review_response_schema(),
    )
    total = estimate_request_tokens(request, output_reserve_tokens=reserve)
    prompt_tokens = total - reserve
    threshold_tokens = max(0, int(max_context * threshold))
    return TooLongEstimate(
        prompt_tokens=prompt_tokens,
        output_reserve_tokens=reserve,
        total_tokens=total,
        threshold_tokens=threshold_tokens,
        max_context=max_context,
        threshold=threshold,
    )


def build_extract(
    parsed: ParsedDocument,
    visible_spans: list[Span],
) -> TooLongExtract:
    """Select the deterministic abstract/heading/table/figure extract."""
    eligible = _eligible_spans(parsed, visible_spans)
    tables, figures, _previews = _review_parts(parsed, visible_spans)
    headings_set: set[str] = set()
    for span in eligible:
        section = _section(span)
        if section is not None:
            headings_set.add(section)
    headings = sorted(headings_set)
    selected: list[Span] = []
    characters = 0
    for span in eligible:
        if not _is_extract_span(span):
            continue
        if len(selected) >= MAX_EXTRACT_SPANS or characters >= MAX_EXTRACT_CHARS:
            break
        selected.append(span)
        characters += len(span.text)
    if not selected:
        selected = [
            span for span in eligible[:1] if span.kind.value in {"page_span", "section_span"}
        ]

    assessed_sections = {
        section.lower() for section in headings if section.lower() in _ABSTRACT_SECTIONS
    }
    missing = [section for section in headings if section.lower() not in assessed_sections]
    if not missing:
        missing = [_FULL_TEXT_FALLBACK]

    return TooLongExtract(
        spans=selected,
        headings=headings,
        table_captions=[
            _caption(table.table_id, table.caption) for table in tables if table.caption.strip()
        ],
        figure_captions=[
            _caption(figure.figure_id, figure.caption)
            for figure in figures
            if figure.caption.strip()
        ],
        sections_not_assessed=missing,
    )


def build_stop_dossier(
    *,
    paper_id: str,
    policy_version: str,
    estimate: TooLongEstimate,
    extract: TooLongExtract,
    parse_quality: list[PageQuality],
    excluded_files: list[ExcludedFile],
    warnings: list[str],
) -> DossierRecord:
    """Build the valid ``too_long`` system record for the stop policy."""
    return DossierRecord(
        schema_version=SCHEMA_VERSION,
        policy_version=policy_version,
        paper_id=paper_id,
        status=PaperStatus.TOO_LONG,
        failure_reason=TOO_LONG_REASON,
        sections_not_assessed=list(extract.sections_not_assessed),
        parse_quality=list(parse_quality),
        excluded_files=list(excluded_files),
        metadata=_metadata("stop", estimate, extract, warnings),
    )


def build_summarize_dossier(
    *,
    parsed: ParsedDocument,
    visible_spans: list[Span],
    client: LLMClient,
    policy: PolicyModule,
    policy_version: str,
    estimate: TooLongEstimate,
    extract: TooLongExtract,
    parse_quality: list[PageQuality],
    excluded_files: list[ExcludedFile],
    warnings: list[str],
) -> DossierRecord:
    """Review only the deterministic extract and cap its confidence.

    Raises:
        TooLongReviewError: when the reviewer response is invalid. The caller
            then publishes the honest stop record instead.
    """
    request = _extract_request(parsed, extract, policy, visible_spans)
    try:
        response = client.complete(Role.REVIEWER, request)
    except LLMError as error:
        raise TooLongReviewError(error.failure_class) from None
    review = _decode(response)
    recommendation = _capped_recommendation(review.recommendation)
    return DossierRecord(
        schema_version=SCHEMA_VERSION,
        policy_version=policy_version,
        paper_id=parsed.paper_id,
        status=PaperStatus.TOO_LONG,
        failure_reason=TOO_LONG_REASON,
        sections_not_assessed=list(extract.sections_not_assessed),
        summary=_DETERMINISTIC_SUMMARY,
        recommendation=recommendation,
        parse_quality=list(parse_quality),
        excluded_files=list(excluded_files),
        metadata=_metadata("summarize", estimate, extract, warnings),
    )


def _extract_request(
    parsed: ParsedDocument,
    extract: TooLongExtract,
    policy: PolicyModule,
    visible_spans: list[Span],
) -> LLMRequest:
    """Build the review request from the deterministic extract only.

    Tables and figures are filtered against the visible spans, so a caption on
    a quarantined page never reaches the reviewer even when its file is still
    eligible.
    """
    tables, figures, _previews = _review_parts(parsed, visible_spans)
    request = build_review_request(
        paper_id=parsed.paper_id,
        visible_spans=extract.spans,
        tables=tables,
        figures=figures,
        data_previews=[],
        claims=[],
        policy=policy,
        output_schema=review_response_schema(),
    )
    headings = "\n".join(f"- {heading}" for heading in extract.headings) or "- (none)"
    note = "\n".join(
        (
            "",
            _EXTRACT_NOTICE,
            "SECTION HEADINGS",
            headings,
            "SECTIONS NOT ASSESSED",
            "\n".join(f"- {section}" for section in extract.sections_not_assessed),
        )
    )
    messages = list(request.messages)
    last = messages[-1]
    messages[-1] = last.model_copy(update={"content": last.content + note})
    return request.model_copy(update={"messages": messages})


def _decode(response: LLMResponse) -> ReviewResponse:
    """Validate the summarize response without echoing its raw content."""
    raw: object = response.data
    if raw is None:
        try:
            raw = json.loads(response.text)
        except (TypeError, json.JSONDecodeError):
            raise TooLongReviewError("invalid_response") from None
    if not isinstance(raw, dict):
        raise TooLongReviewError("invalid_response")
    try:
        return ReviewResponse.model_validate(raw)
    except ValidationError:
        raise TooLongReviewError("invalid_response") from None


def _capped_recommendation(
    recommendation: ReviewRecommendation | None,
) -> Recommendation | None:
    """Replace model prose and cap the confidence at ``medium``."""
    if recommendation is None:
        return None
    percent, level = policy_module.capped_recommendation_confidence(
        recommendation.confidence_percent,
        Confidence.MEDIUM,
    )
    return Recommendation(
        decision=recommendation.decision,
        confidence=level,
        confidence_percent=percent,
        rationale=_PARTIAL_RATIONALE,
        basis_refs=[],
    )


def _metadata(
    policy: str,
    estimate: TooLongEstimate,
    extract: TooLongExtract,
    warnings: list[str],
) -> dict[str, Any]:
    """Build the too-long metadata shared by both policies."""
    return {
        "too_long": {
            "policy": policy,
            "estimate": estimate.as_metadata(),
            "extract": extract.as_metadata(),
        },
        "warnings": sorted(dict.fromkeys(warnings)),
    }


def _eligible_spans(parsed: ParsedDocument, spans: list[Span]) -> list[Span]:
    """Keep visible spans from files that may be used as evidence."""
    tiers = {record.path: record.tier for record in parsed.files}
    return [span for span in spans if span.visible and _tier_not_none(tiers, span)]


def _tier_not_none(tiers: dict[str, EvidenceTier], span: Span) -> bool:
    """Whether a span's file has an evidence tier other than ``none``."""
    tier = tiers.get(span.file)
    return tier is None or tier is not EvidenceTier.NONE


def _review_parts(
    parsed: ParsedDocument,
    visible_spans: list[Span],
) -> tuple[list[Table], list[Figure], list[SheetData]]:
    """Select the tables, figures, and previews the reviewer would send."""
    eligible = _eligible_spans(parsed, visible_spans)
    ids = {span.span_id for span in eligible}
    files = {record.path: record for record in parsed.files}
    tables = [
        table for table in parsed.tables if any(cell.span_id in ids for cell in table.cell_spans)
    ]
    figures = [
        figure
        for figure in parsed.figures
        if figure.caption_span is not None and figure.caption_span.span_id in ids
    ]
    previews = [sheet for sheet in parsed.data_documents if _file_is_eligible(sheet.file, files)]
    return tables, figures, previews


def _file_is_eligible(path: str, files: dict[str, FileRecord]) -> bool:
    """Whether a preview's file may contribute prompt content."""
    record = files.get(path)
    return record is None or record.tier is not EvidenceTier.NONE


def _is_extract_span(span: Span) -> bool:
    """Whether a span belongs to the abstract or a figure caption.

    Table captions are rendered from ``ParsedDocument.tables`` and are not
    table-cell spans, so a table body from an unassessed section never reaches
    the reviewer.
    """
    section = _section(span)
    return (
        section is not None and section.lower() in _ABSTRACT_SECTIONS
    ) or span.figure_id is not None


def _section(span: Span) -> str | None:
    """Return a non-empty section name for a span."""
    if span.section is None:
        return None
    value = span.section.strip()
    return value or None


def _caption(identifier: str, caption: str) -> str:
    """Render a compact caption line for the extract metadata."""
    return f"{identifier}: {' '.join(caption.split())}"


__all__ = [
    "DEFAULT_OUTPUT_RESERVE_TOKENS",
    "TOO_LONG_REASON",
    "TooLongEstimate",
    "TooLongExtract",
    "TooLongReviewError",
    "build_extract",
    "build_stop_dossier",
    "build_summarize_dossier",
    "estimate_request_tokens",
    "estimate_review",
]
