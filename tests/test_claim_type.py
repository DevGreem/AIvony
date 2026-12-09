"""Tests for deterministic claim typing, the classifier fallback, and disputes."""

from __future__ import annotations

import json
from typing import Any

import pytest

from aivony import policy
from aivony.llm import LLMError, LLMResponse
from aivony.review import TypeDisputeRequired, apply_type_change, classify_types
from aivony.types import (
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    LLMCall,
    LLMRequest,
    Role,
    TypeDispute,
)

AMBIGUOUS_TEXT = "The observation is consistent with the earlier report."
COMPARATIVE_FIXTURE = "The control group had a higher mean score than the intervention group."
CAUSAL_FIXTURE = "The intervention reduced the primary score compared with control."


class FakeLLM:
    """Offline classifier that replays one payload or raises a gateway error."""

    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        error: LLMError | None = None,
    ) -> None:
        self.payload: dict[str, Any] = payload or {"claims": []}
        self.error: LLMError | None = error
        self.requests: list[LLMRequest] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        call = LLMCall(
            call_id="call-1",
            role=role,
            provider_id="fake",
            prompt_hash="hash",
            created_at="2026-01-01T00:00:00+00:00",
        )
        return LLMResponse(
            text=json.dumps(self.payload),
            data=self.payload,
            provider_model_version="fake",
            latency_ms=0,
            call=call,
        )


def _claim(
    text: str,
    *,
    claim_id: str = "C1",
    claim_type: ClaimType | None = None,
    dispute: TypeDispute | None = None,
) -> Claim:
    return Claim(
        id=claim_id,
        text=text,
        claim_type=claim_type,
        claim_type_source=ClaimTypeSource.TRIGGER if claim_type is not None else None,
        type_dispute=dispute,
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "The mean primary score was 12.4 in the intervention group.",
            ClaimType.DESCRIPTIVE,
        ),
        (
            CAUSAL_FIXTURE,
            ClaimType.CAUSAL,
        ),
        ("Biomarker X predicts the primary score.", ClaimType.PREDICTIVE),
        (
            "The prevalence of the disease was 12% in the cohort.",
            ClaimType.PREVALENCE,
        ),
        (
            "The intervention group scored lower than the control group.",
            ClaimType.COMPARATIVE,
        ),
        (
            COMPARATIVE_FIXTURE,
            ClaimType.COMPARATIVE,
        ),
        (
            "The intervention group had a lower mean score than the control group.",
            ClaimType.COMPARATIVE,
        ),
        (
            "The treatment inhibits the pathway that drives cell growth.",
            ClaimType.MECHANISTIC,
        ),
        ("This is the first study to report the effect.", ClaimType.NOVELTY),
        ("The first trimester had a mean score of 12.4.", ClaimType.DESCRIPTIVE),
        (
            "For the first time, the study identified a mean score of 12.4.",
            ClaimType.NOVELTY,
        ),
    ],
)
def test_deterministic_triggers_assign_types_without_a_model_call(
    text: str,
    expected: ClaimType,
) -> None:
    llm = FakeLLM()

    result = classify_types([_claim(text)], llm, policy)

    assert result[0].claim_type is expected
    assert result[0].claim_type_source is ClaimTypeSource.TRIGGER
    assert llm.requests == []


def test_fixture_comparative_sentence_is_triggered_but_causal_precedence_holds() -> None:
    llm = FakeLLM()

    result = classify_types(
        [
            _claim(COMPARATIVE_FIXTURE, claim_id="C1"),
            _claim(CAUSAL_FIXTURE, claim_id="C2"),
        ],
        llm,
        policy,
    )

    assert result[0].claim_type is ClaimType.COMPARATIVE
    assert result[0].claim_type_source is ClaimTypeSource.TRIGGER
    assert result[1].claim_type is ClaimType.CAUSAL
    assert result[1].claim_type_source is ClaimTypeSource.TRIGGER
    assert llm.requests == []


def test_ambiguous_claim_uses_the_classifier_role() -> None:
    payload = {
        "claims": [
            {
                "claim_id": "C1",
                "claim_type": "descriptive",
                "reason": "it reports an observation",
            }
        ]
    }
    llm = FakeLLM(payload)

    result = classify_types([_claim(AMBIGUOUS_TEXT)], llm, policy)

    assert result[0].claim_type is ClaimType.DESCRIPTIVE
    assert result[0].claim_type_source is ClaimTypeSource.CLASSIFIER
    assert len(llm.requests) == 1
    content = llm.requests[0].messages[-1].content
    assert AMBIGUOUS_TEXT in content
    assert "<<<PAPER_DATA" in content
    assert "/home/" not in content


def test_claim_missing_from_the_classifier_response_is_model_unavailable() -> None:
    result = classify_types([_claim(AMBIGUOUS_TEXT)], FakeLLM({"claims": []}), policy)

    assert result[0].status is ClaimStatus.MODEL_UNAVAILABLE
    assert result[0].claim_type is None


def test_classifier_failure_marks_only_the_ambiguous_claim() -> None:
    triggered = _claim("Biomarker X predicts the primary score.", claim_id="C1")
    ambiguous = _claim(AMBIGUOUS_TEXT, claim_id="C2")
    llm = FakeLLM(error=LLMError("timeout", "classifier timed out"))

    result = classify_types([triggered, ambiguous], llm, policy)

    assert result[0].claim_type is ClaimType.PREDICTIVE
    assert result[0].status is ClaimStatus.OK
    assert result[1].status is ClaimStatus.MODEL_UNAVAILABLE


def test_apply_type_change_raises_the_standard_with_an_audit_dispute() -> None:
    claim = _claim(
        "The intervention reduced the primary score compared with control.",
        claim_type=ClaimType.DESCRIPTIVE,
    )

    updated = apply_type_change(claim, ClaimType.CAUSAL, "the reviewer read an intervention")

    assert updated.claim_type is ClaimType.CAUSAL
    assert updated.claim_type_source is ClaimTypeSource.REVIEWER_DISPUTE
    assert updated.type_dispute is not None
    assert updated.type_dispute.original_type is ClaimType.DESCRIPTIVE
    assert updated.type_dispute.proposed_type is ClaimType.CAUSAL


def test_apply_type_change_lowers_the_standard_with_a_dispute() -> None:
    dispute = TypeDispute(
        claim_id="C1",
        original_type=ClaimType.CAUSAL,
        proposed_type=ClaimType.DESCRIPTIVE,
        reason="the design is observational",
    )
    claim = _claim(
        "The intervention reduced the primary score compared with control.",
        claim_type=ClaimType.CAUSAL,
        dispute=dispute,
    )

    updated = apply_type_change(claim, ClaimType.DESCRIPTIVE, "observational design")

    assert updated.claim_type is ClaimType.DESCRIPTIVE
    assert updated.claim_type_source is ClaimTypeSource.REVIEWER_DISPUTE
    assert updated.type_dispute is not None
    assert updated.type_dispute.original_type is ClaimType.CAUSAL
    assert updated.type_dispute.proposed_type is ClaimType.DESCRIPTIVE
    assert updated.type_dispute.reason


def test_apply_type_change_rejects_a_lower_type_without_a_dispute() -> None:
    claim = _claim(
        "The intervention reduced the primary score compared with control.",
        claim_type=ClaimType.CAUSAL,
    )

    with pytest.raises(TypeDisputeRequired) as error:
        apply_type_change(claim, ClaimType.DESCRIPTIVE, "observational design")

    assert error.value.claim_id == "C1"
    assert error.value.original_type is ClaimType.CAUSAL
    assert error.value.proposed_type is ClaimType.DESCRIPTIVE
