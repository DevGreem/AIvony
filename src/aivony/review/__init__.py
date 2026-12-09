"""Claim extraction, typing, and evidence-traced review for one paper."""

from __future__ import annotations

from .claim_type import TypeDisputeRequired, apply_type_change, classify_types
from .extract import ClaimExtractionError, extract_claims
from .prompt import (
    PROMPT_VERSION,
    PolicyModule,
    build_extraction_request,
    build_review_request,
    build_type_request,
)
from .reviewer import ReviewError, failure_dossier, review_paper
from .schema import (
    DataCodePlan,
    ReviewCandidate,
    ReviewClaimType,
    ReviewResponse,
    ReviewVerdict,
    review_response_schema,
)
from .synthesize import synthesize

__all__ = [
    "PROMPT_VERSION",
    "ClaimExtractionError",
    "DataCodePlan",
    "PolicyModule",
    "ReviewCandidate",
    "ReviewClaimType",
    "ReviewError",
    "ReviewResponse",
    "ReviewVerdict",
    "TypeDisputeRequired",
    "apply_type_change",
    "build_extraction_request",
    "build_review_request",
    "build_type_request",
    "classify_types",
    "extract_claims",
    "failure_dossier",
    "review_paper",
    "review_response_schema",
    "synthesize",
]
