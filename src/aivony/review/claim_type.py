"""Claim typing: deterministic triggers first, one classifier call for the rest.

A reviewer may raise a claim's evidence standard directly; lowering it requires
a structured ``TypeDispute`` so the dossier records why the standard changed.
"""

from __future__ import annotations

import json
import re
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from aivony.llm import LLMClient, LLMError, LLMResponse
from aivony.types import (
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    Role,
    TypeDispute,
)

from .prompt import PolicyModule, build_type_request

_DISPUTE_REQUIRED_REASON: Final[str] = "reviewer changed the claim type"


class TypeDisputeRequired(Exception):
    """A reviewer tried to lower a claim's standard without a structured dispute."""

    claim_id: str
    original_type: ClaimType
    proposed_type: ClaimType

    def __init__(
        self,
        claim_id: str,
        original_type: ClaimType,
        proposed_type: ClaimType,
    ) -> None:
        self.claim_id = claim_id
        self.original_type = original_type
        self.proposed_type = proposed_type
        super().__init__(
            f"claim {claim_id}: lowering {original_type.value} to {proposed_type.value} "
            "requires a TypeDispute"
        )


class _TypeItem(BaseModel):
    """One classifier assignment."""

    model_config = ConfigDict(extra="forbid")

    claim_id: str
    claim_type: ClaimType
    reason: str | None = None


class _TypeResponse(BaseModel):
    """Closed envelope for the classifier response."""

    model_config = ConfigDict(extra="forbid")

    claims: list[_TypeItem] = []


TYPE_SCHEMA: dict[str, Any] = _TypeResponse.model_json_schema()

# Evidence-standard ranking; a lower value is a weaker standard. The order is
# used only to decide whether a reviewer change lowers the standard.
_TYPE_RANK: dict[ClaimType, int] = {
    ClaimType.DESCRIPTIVE: 0,
    ClaimType.COMPARATIVE: 1,
    ClaimType.PREVALENCE: 2,
    ClaimType.MECHANISTIC: 3,
    ClaimType.PREDICTIVE: 4,
    ClaimType.CAUSAL: 5,
    ClaimType.NOVELTY: 6,
}

_TRIGGERS: tuple[tuple[ClaimType, tuple[re.Pattern[str], ...]], ...] = (
    (
        ClaimType.NOVELTY,
        (
            re.compile(r"\bfor the first time\b"),
            re.compile(
                r"\bfirst (?:study|report|demonstration|evidence|analysis|description|trial)\b"
            ),
            re.compile(r"\bnovel\b"),
            re.compile(r"\bunprecedented\b"),
        ),
    ),
    (
        ClaimType.MECHANISTIC,
        (
            re.compile(r"\bmechanis(?:m|tic)\b"),
            re.compile(r"\bpathway\b"),
            re.compile(r"\bmediat(?:e|es|ed|ing)\b"),
            re.compile(r"\bvia\b"),
            re.compile(r"\bbinds?\b"),
            re.compile(r"\bbinding\b"),
            re.compile(r"\bsignall?ing\b"),
            re.compile(r"\bknockdown\b"),
            re.compile(r"\binhibit(?:s|ed|ion)?\b"),
            re.compile(r"\bexpress(?:es|ed|ion)\b"),
        ),
    ),
    (
        ClaimType.CAUSAL,
        (
            re.compile(r"\bcaus(?:e|es|ed|ing)\b"),
            re.compile(r"\breduc(?:e|es|ed|ing)\b"),
            re.compile(r"\bincreas(?:e|es|ed|ing)\b"),
            re.compile(r"\bdecreas(?:e|es|ed|ing)\b"),
            re.compile(r"\bled to\b"),
            re.compile(r"\bresult(?:s|ed)? in\b"),
            re.compile(r"\beffect of\b"),
            re.compile(r"\bimpact of\b"),
            re.compile(r"\bimprov(?:e|es|ed|ing)\b"),
            re.compile(r"\bworsen(?:s|ed|ing)?\b"),
        ),
    ),
    (
        ClaimType.PREDICTIVE,
        (
            re.compile(r"\bpredict(?:s|ed|ive|ion)?\b"),
            re.compile(r"\bprognos(?:is|tic)\b"),
            re.compile(r"\brisk score\b"),
            re.compile(r"\bauc\b"),
            re.compile(r"\barea under the (?:roc )?curve\b"),
        ),
    ),
    (
        ClaimType.PREVALENCE,
        (
            re.compile(r"\bprevalence\b"),
            re.compile(r"\bincidence\b"),
            re.compile(r"\bproportion\b"),
            re.compile(r"\bpercent(?:age)? of\b"),
            re.compile(r"%\s*of\b"),
            re.compile(r"\bcases per\b"),
        ),
    ),
    (
        ClaimType.COMPARATIVE,
        (
            re.compile(r"\bcompared (?:with|to)\b"),
            re.compile(r"\bhigher than\b"),
            re.compile(r"\blower than\b"),
            re.compile(r"\bgreater than\b"),
            re.compile(r"\bless than\b"),
            re.compile(r"\b(?:higher|lower|greater|less)\b[^.!?]{0,40}\bthan\b"),
            re.compile(r"\bdifference between\b"),
            re.compile(r"\bdiffer(?:s|ed)? (?:from|between)\b"),
        ),
    ),
    (
        ClaimType.DESCRIPTIVE,
        (
            re.compile(r"\bmean\b"),
            re.compile(r"\bmedian\b"),
            re.compile(r"\baverage\b"),
            re.compile(r"\bstandard deviation\b"),
            re.compile(r"\bsd\b"),
            re.compile(r"\brange\b"),
            re.compile(r"\bscore was\b"),
            re.compile(r"\bwere recorded\b"),
            re.compile(r"\bwas \d"),
            re.compile(r"\bwere \d"),
        ),
    ),
)


def classify_types(
    claims: list[Claim],
    llm: LLMClient,
    policy: PolicyModule,
) -> list[Claim]:
    """Assign a type and source to every untyped claim in one classifier call.

    A claim whose classification fails is marked ``model_unavailable``; the
    other claims keep their result.
    """
    working: list[Claim] = list(claims)
    ambiguous_indices: list[int] = []
    for index, claim in enumerate(working):
        if claim.claim_type is not None or claim.status is not ClaimStatus.OK:
            continue
        triggered = _trigger_type(claim.text)
        if triggered is None:
            ambiguous_indices.append(index)
            continue
        working[index] = claim.model_copy(
            update={
                "claim_type": triggered,
                "claim_type_source": ClaimTypeSource.TRIGGER,
            }
        )

    if not ambiguous_indices:
        return working

    ambiguous_claims = [working[index] for index in ambiguous_indices]
    assignments = _run_classifier(ambiguous_claims, llm, policy)
    if assignments is None:
        for index in ambiguous_indices:
            working[index] = working[index].model_copy(
                update={"status": ClaimStatus.MODEL_UNAVAILABLE}
            )
        return working

    by_id = {item.claim_id: item for item in assignments}
    for index in ambiguous_indices:
        item = by_id.get(working[index].id)
        if item is None:
            working[index] = working[index].model_copy(
                update={"status": ClaimStatus.MODEL_UNAVAILABLE}
            )
            continue
        working[index] = working[index].model_copy(
            update={
                "claim_type": item.claim_type,
                "claim_type_source": ClaimTypeSource.CLASSIFIER,
            }
        )
    return working


def apply_type_change(claim: Claim, proposed_type: ClaimType, reason: str) -> Claim:
    """Apply a reviewer-proposed type change to one claim.

    Raising the standard is always allowed and still records a structured
    dispute for auditability. Lowering it requires ``claim.type_dispute`` to be
    set by the caller; otherwise ``TypeDisputeRequired`` is raised.

    Raises:
        TypeDisputeRequired: when the change lowers the standard without a
            structured dispute attached to the claim.
    """
    if claim.claim_type is proposed_type:
        return claim

    if claim.claim_type is None:
        # There is no previous standard to lower; treat it as an initial label.
        return claim.model_copy(
            update={
                "claim_type": proposed_type,
                "claim_type_source": ClaimTypeSource.CLASSIFIER,
            }
        )

    original_type = claim.claim_type
    if _TYPE_RANK[proposed_type] < _TYPE_RANK[original_type] and claim.type_dispute is None:
        raise TypeDisputeRequired(claim.id, original_type, proposed_type)

    dispute = _normalized_dispute(claim, original_type, proposed_type, reason)
    return claim.model_copy(
        update={
            "claim_type": proposed_type,
            "claim_type_source": ClaimTypeSource.REVIEWER_DISPUTE,
            "type_dispute": dispute,
        }
    )


def _trigger_type(text: str) -> ClaimType | None:
    """Return the first deterministic trigger that matches the claim text."""
    lowered = text.lower()
    for claim_type, patterns in _TRIGGERS:
        if any(pattern.search(lowered) for pattern in patterns):
            return claim_type
    return None


def _run_classifier(
    claims: list[Claim],
    llm: LLMClient,
    policy: PolicyModule,
) -> list[_TypeItem] | None:
    """Run one classifier call; ``None`` means every ambiguous claim failed."""
    request = build_type_request(claims, policy, TYPE_SCHEMA)
    try:
        response = llm.complete(Role.CLASSIFIER, request)
        return _decode(response)
    except LLMError:
        return None


def _decode(response: LLMResponse) -> list[_TypeItem] | None:
    """Validate a classifier response without echoing its content on failure."""
    raw: object = response.data
    if raw is None:
        try:
            raw = json.loads(response.text)
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, dict):
        return None
    try:
        return _TypeResponse.model_validate(raw).claims
    except ValidationError:
        return None


def _normalized_dispute(
    claim: Claim,
    original_type: ClaimType,
    proposed_type: ClaimType,
    reason: str,
) -> TypeDispute:
    """Build a dispute whose fields match the final claim and pass the linter."""
    existing = claim.type_dispute
    dispute_reason = reason.strip()
    if not dispute_reason and existing is not None:
        dispute_reason = existing.reason.strip()
    if not dispute_reason:
        dispute_reason = _DISPUTE_REQUIRED_REASON
    rerun_result = existing.rerun_result if existing is not None else None
    return TypeDispute(
        claim_id=claim.id,
        original_type=original_type,
        proposed_type=proposed_type,
        reason=dispute_reason,
        rerun_result=rerun_result,
    )
