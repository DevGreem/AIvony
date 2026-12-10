"""Closed response schema for the reviewer role.

The reviewer returns one JSON object. Every model here forbids unknown fields so
an unregistered capability or a fourth verdict cannot slip through validation.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from aivony.types import (
    BasisCode,
    CheckStatus,
    ClaimType,
    Confidence,
    DerivedValue,
    EvidenceTier,
    IsolationTier,
    Question,
    RecommendationDecision,
    ReportingGap,
    TypeDispute,
    VerdictReason,
    VerdictValue,
    VisionNeed,
)


class ReviewClaimType(BaseModel):
    """A claim type proposed by the reviewer, with an optional dispute."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    claim_type: ClaimType
    type_dispute: TypeDispute | None = None
    reason: str | None = None


class ReviewCandidate(BaseModel):
    """One ranked span the reviewer considered as evidence for a claim."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    span_id: str
    rank: int = Field(ge=1)
    selected: bool
    reject_reason: str | None = None


class ReviewVerdict(BaseModel):
    """A provisional verdict with its basis and the spans it cites."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    value: VerdictValue
    reason_code: VerdictReason
    basis_code: BasisCode
    basis_refs: list[str] = []
    evidence_confidence: Confidence
    evidence_confidence_rationale: str
    evidence_span_ids: list[str] = []
    conflict_span_ids: list[str] = []


class ReviewRecommendation(BaseModel):
    """A recommendation proposed by the reviewer with its exact percentage.

    The confidence level is not part of the contract: the policy derives it
    from ``confidence_percent`` so the model can never return an inconsistent
    pair.
    """

    model_config = ConfigDict(extra="forbid")

    decision: RecommendationDecision
    confidence_percent: int = Field(ge=0, le=100)
    rationale: str
    basis_refs: list[str] = []


class DataCodePlan(BaseModel):
    """What the reviewer would check with the paper's data and code.

    ``checks`` holds planned check descriptions, not executed results: in this
    slice no check runs and the dossier records that honestly.
    """

    model_config = ConfigDict(extra="forbid")

    files: list[str] = []
    tiers: list[EvidenceTier] = []
    checks: list[str] = []
    execution_status: CheckStatus = CheckStatus.NOT_RUN
    isolation_tier: IsolationTier = IsolationTier.NONE
    outcomes: list[str] = []


class ReviewResponse(BaseModel):
    """The complete reviewer response; every field is part of the contract."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    claim_types: list[ReviewClaimType] = []
    evidence_candidates: list[ReviewCandidate] = []
    verdicts: list[ReviewVerdict] = []
    data_code_plan: DataCodePlan
    vision_needs: list[VisionNeed] = []
    derived_values: list[DerivedValue] = []
    reporting_gaps: list[ReportingGap] = []
    questions: list[Question] = []
    recommendation: ReviewRecommendation | None = None


def review_response_schema() -> dict[str, Any]:
    """Return the JSON schema embedded in the review prompt."""
    return ReviewResponse.model_json_schema()
