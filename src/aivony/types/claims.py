"""Claims, evidence candidates, verdicts, and checks for a single paper."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .enums import (
    BasisCode,
    CheckStatus,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    Confidence,
    EvidenceTier,
    GapType,
    IsolationTier,
    LocatorKind,
    RecommendationDecision,
    SourceKind,
    VerdictReason,
    VerdictValue,
)
from .locators import (
    FigureCaption,
    FileLine,
    ImageTranscription,
    Locator,
    PageSpan,
    SectionSpan,
    SheetCell,
    TableCell,
)


class Span(BaseModel):
    """A stored, locatable piece of text, table cell, or file line."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    span_id: str
    file: str
    kind: LocatorKind
    page: int | None = None
    char_start: int | None = None
    char_end: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    text: str
    text_hash: str
    section: str | None = None
    table_id: str | None = None
    figure_id: str | None = None
    sheet: str | None = None
    row: int | None = None
    col: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    visible: bool = True
    instruction_like: bool = False
    # Image-specific fields needed to build an image_transcription locator.
    image_hash: str | None = None
    model_version: str | None = None

    def to_locator(self) -> Locator:
        """Build the locator that matches this span's kind.

        Raises:
            ValueError: if a field required by the locator kind is missing.
        """
        if self.kind is LocatorKind.PAGE_SPAN:
            return PageSpan(
                file=self.file,
                page=_required_int(self.page, "page"),
                char_start=_required_int(self.char_start, "char_start"),
                char_end=_required_int(self.char_end, "char_end"),
                bbox=self.bbox,
                text_hash=self.text_hash,
            )
        if self.kind is LocatorKind.SECTION_SPAN:
            return SectionSpan(
                file=self.file,
                section=_required_str(self.section, "section"),
                char_start=_required_int(self.char_start, "char_start"),
                char_end=_required_int(self.char_end, "char_end"),
                page=self.page,
                bbox=self.bbox,
                text_hash=self.text_hash,
            )
        if self.kind is LocatorKind.TABLE_CELL:
            return TableCell(
                file=self.file,
                page=_required_int(self.page, "page"),
                table_id=_required_str(self.table_id, "table_id"),
                row=_required_int(self.row, "row"),
                col=_required_int(self.col, "col"),
                bbox=self.bbox,
                text_hash=self.text_hash,
            )
        if self.kind is LocatorKind.SHEET_CELL:
            return SheetCell(
                file=self.file,
                sheet=_required_str(self.sheet, "sheet"),
                row=_required_int(self.row, "row"),
                col=_required_int(self.col, "col"),
                text_hash=self.text_hash,
            )
        if self.kind is LocatorKind.FIGURE_CAPTION:
            return FigureCaption(
                file=self.file,
                page=_required_int(self.page, "page"),
                figure_id=_required_str(self.figure_id, "figure_id"),
                char_start=_required_int(self.char_start, "char_start"),
                char_end=_required_int(self.char_end, "char_end"),
                bbox=self.bbox,
                text_hash=self.text_hash,
            )
        if self.kind is LocatorKind.FILE_LINE:
            return FileLine(
                file=self.file,
                line_start=_required_int(self.line_start, "line_start"),
                line_end=_required_int(self.line_end, "line_end"),
                text_hash=self.text_hash,
            )
        return ImageTranscription(
            file=self.file,
            page=_required_int(self.page, "page"),
            bbox=_required_bbox(self.bbox),
            image_hash=_required_str(self.image_hash, "image_hash"),
            model_version=_required_str(self.model_version, "model_version"),
            text_hash=self.text_hash,
        )


class TypeDispute(BaseModel):
    """Structured record of a review call that lowers a claim's standard."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: str
    original_type: ClaimType
    proposed_type: ClaimType
    reason: str
    rerun_result: ClaimType | None = None


class QuantitativeClaim(BaseModel):
    """Numbers a claim reports, kept next to the verbatim source span."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: float | None = None
    comparator: str | None = None
    unit: str | None = None
    numerator: float | None = None
    denominator: float | None = None
    reported_text: str
    source_span: str


class Claim(BaseModel):
    """A single extracted claim with its type, status, and source locator."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    text: str
    claim_type: ClaimType | None = None
    claim_type_source: ClaimTypeSource | None = None
    type_dispute: TypeDispute | None = None
    is_main: bool = False
    is_central: bool = False
    status: ClaimStatus = ClaimStatus.OK
    quantitative: QuantitativeClaim | None = None
    locator: Locator | None = None
    span_id: str | None = None


class EvidenceCandidate(BaseModel):
    """A ranked span considered as evidence for a claim."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    span_id: str
    locator: Locator
    text: str
    rank: int = Field(ge=1)
    selected: bool
    reject_reason: str | None = None
    tier: EvidenceTier | None = None
    source_kind: SourceKind | None = None


class EvidenceRef(BaseModel):
    """A selected evidence span cited by a verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    span_id: str
    locator: Locator
    text: str
    tier: EvidenceTier
    source_kind: SourceKind
    matches_claim: bool | None = None


class VerdictRecord(BaseModel):
    """The verdict, basis, confidence, and evidence for one claim."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: VerdictValue
    reason_code: VerdictReason
    basis_code: BasisCode
    basis_refs: list[str] = []
    evidence_confidence: Confidence
    evidence_confidence_rationale: str
    evidence_refs: list[EvidenceRef] = []


class DerivedValue(BaseModel):
    """An arithmetic value the renderer computes from stored spans."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    operation: str
    input_span_ids: list[str]
    unit: str | None = None
    precision: int = 2
    computed_output: str | None = None


class VisionNeed(BaseModel):
    """A figure the claim needs transcribed to be assessable."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: str
    figure_locator: Locator
    reason: str


class CheckResult(BaseModel):
    """Outcome of one deterministic or agentic data/code check."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    check_id: str
    claim_id: str
    template_id: str
    inputs: dict[str, Any]
    output: str | None = None
    reported_value: str | None = None
    locator: Locator | None = None
    status: CheckStatus
    basis_code: BasisCode
    tier: EvidenceTier
    source_kind: SourceKind
    evidence_ref: EvidenceRef | None = None


class DataCodeCheck(BaseModel):
    """Data and code section of a dossier."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    files: list[str] = []
    tiers: list[EvidenceTier] = []
    checks: list[CheckResult] = []
    execution_status: CheckStatus = CheckStatus.NOT_RUN
    isolation_tier: IsolationTier = IsolationTier.NONE
    outcomes: list[str] = []


class ReportingGap(BaseModel):
    """A documented problem or missing piece of information."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    gap_type: GapType
    text: str
    basis_refs: list[str] = []
    inference: bool = False
    inference_reason: str | None = None


class Question(BaseModel):
    """A question for the paper's authors."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    basis_refs: list[str] = []
    inference: bool = False
    inference_reason: str | None = None


class Recommendation(BaseModel):
    """Dossier-level recommendation with its confidence and basis."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decision: RecommendationDecision
    confidence: Confidence
    confidence_percent: int | None = Field(default=None, ge=0, le=100)
    rationale: str
    basis_refs: list[str] = []


def _required_int(value: int | None, field_name: str) -> int:
    """Return a span integer or raise when the locator kind needs it."""
    if value is None:
        raise ValueError(f"span is missing {field_name!r} required by its locator kind")
    return value


def _required_str(value: str | None, field_name: str) -> str:
    """Return a span string or raise when the locator kind needs it."""
    if value is None:
        raise ValueError(f"span is missing {field_name!r} required by its locator kind")
    return value


def _required_bbox(
    value: tuple[float, float, float, float] | None,
) -> tuple[float, float, float, float]:
    """Return a span bounding box or raise when the locator kind needs it."""
    if value is None:
        raise ValueError("span is missing 'bbox' required by its locator kind")
    return value
