"""Deterministic claim extraction with exact-substring verification.

The extractor model may only quote text that already exists in a visible span.
Anything that looks like a paraphrase is dropped, then the configured claim cap
(up to 12), the 8 main-claim band, the single central claim, and the presence of
at least one claim are enforced in code. A verified claim that the model did not
mark as main is never invented or discarded: the first one is promoted.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from aivony.llm import LLMClient, LLMError, LLMResponse
from aivony.parse import ParsedDocument
from aivony.types import (
    Caps,
    Claim,
    LocatorKind,
    QuantitativeClaim,
    Role,
    Span,
)

from .prompt import PolicyModule, build_extraction_request

MIN_CLAIMS: Final[int] = 1
MAX_CLAIMS: Final[int] = 12
MIN_MAIN_CLAIMS: Final[int] = 1
MAX_MAIN_CLAIMS: Final[int] = 8
_MAX_CANDIDATE_SPANS: Final[int] = 8

_NUMBER_RE: Final[re.Pattern[str]] = re.compile(r"-?\d+(?:\.\d+)?")


class ClaimExtractionError(Exception):
    """A paper-level extraction failure that fails the paper."""

    failure_class: str
    message: str

    def __init__(self, failure_class: str, message: str = "") -> None:
        self.failure_class = failure_class
        self.message = message or failure_class
        super().__init__(self.message)


class _ExtractionItem(BaseModel):
    """One claim as returned by the extractor role."""

    model_config = ConfigDict(extra="forbid")

    text: str
    span_id: str
    is_main: bool = False
    is_central: bool = False
    quantitative: bool = False


class _ExtractionResponse(BaseModel):
    """Closed envelope for the extractor response."""

    model_config = ConfigDict(extra="forbid")

    claims: list[_ExtractionItem] = []


EXTRACTION_SCHEMA: dict[str, Any] = _ExtractionResponse.model_json_schema()


@dataclass(frozen=True)
class _Accepted:
    """A verified claim candidate before IDs and role flags are finalized."""

    text: str
    span: Span
    is_main: bool
    quantitative: bool


def extract_claims(
    parsed: ParsedDocument,
    visible_spans: list[Span],
    llm: LLMClient,
    policy: PolicyModule,
    caps: Caps | None = None,
) -> list[Claim]:
    """Extract verified claims from the abstract and results of one paper.

    ``caps.claims_per_paper`` bounds how many verified claims are accepted,
    never above the extractor's own ``MAX_CLAIMS`` ceiling. Any positive number
    of claims is valid: when the model marks none as main, the first accepted
    claim is promoted to main and central instead of failing the paper. Zero
    verified claims fail with ``no_main_claims``; none is ever invented.

    Raises:
        ClaimExtractionError: when the response is invalid or no claim survives
            exact verification, so the paper is marked failed.
    """
    max_claims, max_main_claims = _claim_limits(caps)
    candidates = _candidate_spans(visible_spans)
    request = build_extraction_request(parsed, candidates, policy, EXTRACTION_SCHEMA)
    try:
        response = llm.complete(Role.EXTRACTOR, request)
    except LLMError as error:
        raise ClaimExtractionError(error.failure_class, error.message) from None
    payload = _decode(response)

    spans_by_id: dict[str, Span] = {span.span_id: span for span in visible_spans}
    accepted: list[_Accepted] = []
    seen: set[tuple[str, str]] = set()
    seen_texts: set[str] = set()
    for item in payload.claims:
        if len(accepted) >= max_claims:
            break
        span = spans_by_id.get(item.span_id)
        if span is None or not span.visible or not _is_verbatim(item.text, span):
            continue
        key = (span.span_id, item.text)
        normalized = _normalize_claim_text(item.text)
        if key in seen or normalized in seen_texts:
            continue
        seen.add(key)
        seen_texts.add(normalized)
        accepted.append(
            _Accepted(
                text=item.text,
                span=span,
                is_main=item.is_main,
                quantitative=item.quantitative,
            )
        )

    if len(accepted) < MIN_CLAIMS:
        raise ClaimExtractionError(
            "no_main_claims",
            "no claim survived exact verification; at least one is required",
        )

    main_indices = [index for index, claim in enumerate(accepted) if claim.is_main]
    main_indices = main_indices[:max_main_claims]
    if len(main_indices) < MIN_MAIN_CLAIMS:
        # Deterministic promotion: a paper with verified claims always has a
        # main claim, so the first accepted claim becomes main and central.
        main_indices = [0]

    central_index = _central_index(accepted, main_indices, visible_spans)

    claims: list[Claim] = []
    for index, candidate in enumerate(accepted):
        claims.append(
            Claim(
                id=f"C{index + 1}",
                text=candidate.text,
                is_main=index in main_indices,
                is_central=index == central_index,
                quantitative=(
                    _quantitative_claim(candidate.text, candidate.span.span_id)
                    if candidate.quantitative
                    else None
                ),
                locator=candidate.span.to_locator(),
                span_id=candidate.span.span_id,
            )
        )
    return claims


def _claim_limits(caps: Caps | None) -> tuple[int, int]:
    """Resolve the accepted-claim and main-claim limits from the run caps.

    A non-positive cap is a configuration error; it still accepts no claim, so
    the paper fails honestly with ``no_main_claims`` instead of inventing one.
    """
    effective = caps or Caps()
    max_claims = min(max(effective.claims_per_paper, 0), MAX_CLAIMS)
    return max_claims, min(MAX_MAIN_CLAIMS, max_claims)


def _candidate_spans(visible_spans: list[Span]) -> list[Span]:
    """Select the deterministic prompt candidates from abstract and results."""
    sections = {"abstract", "results"}
    preferred = [
        span
        for span in visible_spans
        if span.visible and span.section is not None and span.section.strip().lower() in sections
    ]
    if not preferred:
        preferred = [
            span
            for span in visible_spans
            if span.visible and span.kind in {LocatorKind.PAGE_SPAN, LocatorKind.SECTION_SPAN}
        ]
    return preferred[:_MAX_CANDIDATE_SPANS]


def _decode(response: LLMResponse) -> _ExtractionResponse:
    """Validate the extractor response without echoing its content on failure."""
    raw: object = response.data
    if raw is None:
        try:
            raw = json.loads(response.text)
        except json.JSONDecodeError:
            raise ClaimExtractionError(
                "invalid_response",
                "the extractor returned text that is not JSON",
            ) from None
    if not isinstance(raw, dict):
        raise ClaimExtractionError(
            "invalid_response",
            "the extractor returned JSON that is not an object",
        )
    try:
        return _ExtractionResponse.model_validate(raw)
    except ValidationError as error:
        raise ClaimExtractionError(
            "invalid_response",
            f"the extractor response does not match the schema: {_error_summary(error)}",
        ) from None


def _error_summary(error: ValidationError) -> str:
    """Summarize validation errors without including the model's raw content."""
    locations = ", ".join(".".join(str(part) for part in item["loc"]) for item in error.errors())
    return locations or "unknown field"


def _is_verbatim(text: str, span: Span) -> bool:
    """Whether claim text is a non-empty exact substring of the cited span."""
    return bool(text.strip()) and text in span.text


def _normalize_claim_text(text: str) -> str:
    """Normalize case and whitespace so near-duplicate claims collapse."""
    return " ".join(text.split()).casefold()


def _central_index(
    accepted: list[_Accepted],
    main_indices: list[int],
    visible_spans: list[Span],
) -> int | None:
    """Pick the first main claim from the abstract, falling back to the first main."""
    abstract_texts: list[str] = [
        span.text
        for span in visible_spans
        if span.visible and span.section is not None and span.section.strip().lower() == "abstract"
    ]
    if not abstract_texts:
        abstract_texts = [
            span.text
            for span in visible_spans
            if span.visible
            and span.kind is LocatorKind.PAGE_SPAN
            and "abstract" in span.text.lower()
        ]
    for index in main_indices:
        text = accepted[index].text
        if any(text in abstract for abstract in abstract_texts):
            return index
    return main_indices[0] if main_indices else None


def _quantitative_claim(text: str, span_id: str) -> QuantitativeClaim:
    """Record the reported number next to its verbatim source text."""
    match = _NUMBER_RE.search(text)
    value = float(match.group(0)) if match is not None else None
    unit = "%" if "%" in text else None
    return QuantitativeClaim(
        value=value,
        unit=unit,
        reported_text=text,
        source_span=span_id,
    )
