"""Shared fixtures and deterministic LLM doubles for the offline suite.

The payloads here are the recorded review of the synthetic fixture. They are
kept in one place so the strict mock, the integration tests, and the expected
dossier all describe the same review.
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest

from aivony.llm import LLMClient, LLMRequest, LLMResponse, prompt_hash
from aivony.service import ReviewService
from aivony.types import AppConfig, LLMCall, Role

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
MINI_PAPER_DIR: Final[Path] = REPO_ROOT / "examples" / "mini_paper"
MOCK_MODEL: Final[str] = "mock"

# The five main claims of the synthetic abstract. The mean and enrollment
# sentences are supported as descriptive evidence; the causal, predictive, and
# comparative sentences are real claims whose evidence standard the paper does
# not meet.
EXTRACTION_PAYLOAD: Final[dict[str, Any]] = {
    "claims": [
        {
            "text": "The mean primary score was 12.4 in the intervention group.",
            "span_id": "S4",
            "is_main": True,
            "is_central": True,
            "quantitative": False,
        },
        {
            "text": "The intervention reduced the primary score compared with control.",
            "span_id": "S4",
            "is_main": True,
            "is_central": False,
            "quantitative": False,
        },
        {
            "text": "Biomarker X predicts the primary score.",
            "span_id": "S4",
            "is_main": True,
            "is_central": False,
            "quantitative": False,
        },
        {
            "text": "The control group had a higher mean score than the intervention group.",
            "span_id": "S4",
            "is_main": True,
            "is_central": False,
            "quantitative": False,
        },
        {
            "text": "The study enrolled 120 adults.",
            "span_id": "S4",
            "is_main": True,
            "is_central": False,
            "quantitative": False,
        },
    ]
}

CLASSIFIER_PAYLOAD: Final[dict[str, Any]] = {
    "claims": [
        {
            "claim_id": "C5",
            "claim_type": "descriptive",
            "reason": "The sentence reports the study size.",
        }
    ]
}

_LOW = "low"
_MEDIUM = "medium"


def review_payload() -> dict[str, Any]:
    """Build the reviewer response that the fixture mock replays."""
    verdicts: list[dict[str, Any]] = [
        {
            "claim_id": "C1",
            "value": "Verified",
            "reason_code": "evidence_supports",
            "basis_code": "internal_consistency",
            "basis_refs": [],
            "evidence_confidence": _MEDIUM,
            "evidence_confidence_rationale": "The abstract section states this result directly.",
            "evidence_span_ids": ["S4"],
            "conflict_span_ids": [],
        },
        {
            "claim_id": "C2",
            "value": "Cannot be assessed",
            "reason_code": "inference_standard_not_met",
            "basis_code": "none",
            "basis_refs": [],
            "evidence_confidence": _LOW,
            "evidence_confidence_rationale": (
                "The abstract reports an association but no randomized comparison."
            ),
            "evidence_span_ids": [],
            "conflict_span_ids": [],
        },
        {
            "claim_id": "C3",
            "value": "Cannot be assessed",
            "reason_code": "inference_standard_not_met",
            "basis_code": "none",
            "basis_refs": [],
            "evidence_confidence": _LOW,
            "evidence_confidence_rationale": (
                "The abstract claims prediction without an out-of-sample evaluation."
            ),
            "evidence_span_ids": [],
            "conflict_span_ids": [],
        },
        {
            "claim_id": "C4",
            "value": "Cannot be assessed",
            "reason_code": "inference_standard_not_met",
            "basis_code": "none",
            "basis_refs": [],
            "evidence_confidence": _LOW,
            "evidence_confidence_rationale": (
                "The abstract reports a group difference but no statistical comparison."
            ),
            "evidence_span_ids": [],
            "conflict_span_ids": [],
        },
        {
            "claim_id": "C5",
            "value": "Verified",
            "reason_code": "evidence_supports",
            "basis_code": "internal_consistency",
            "basis_refs": [],
            "evidence_confidence": _MEDIUM,
            "evidence_confidence_rationale": "The abstract states the study size directly.",
            "evidence_span_ids": ["S4"],
            "conflict_span_ids": [],
        },
    ]
    candidates: list[dict[str, Any]] = []
    for claim_id, span_id, reject_reason in (
        ("C1", "S4", "The figure caption does not report the abstract mean."),
        ("C2", "S4", "The figure caption does not test a causal effect."),
        ("C3", "S4", "The figure caption does not validate a predictive model."),
        ("C4", "S4", "The figure caption does not compare the group means."),
        ("C5", "S4", "The figure caption does not report the study size."),
    ):
        candidates.append(
            {
                "claim_id": claim_id,
                "span_id": span_id,
                "rank": 1,
                "selected": True,
                "reject_reason": None,
            }
        )
        candidates.append(
            {
                "claim_id": claim_id,
                "span_id": "S15",
                "rank": 2,
                "selected": False,
                "reject_reason": reject_reason,
            }
        )
    return {
        "summary": (
            "The synthetic paper supports its descriptive claims with visible spans, "
            "but its causal, predictive, and comparative sentences do not meet the "
            "policy standard and cannot be assessed."
        ),
        "claim_types": [],
        "evidence_candidates": candidates,
        "verdicts": verdicts,
        "data_code_plan": {
            "files": ["data/measurements.csv"],
            "tiers": ["author_data"],
            "checks": [],
            "execution_status": "not_run",
            "isolation_tier": "none",
            "outcomes": ["review only"],
        },
        "vision_needs": [],
        "derived_values": [],
        "reporting_gaps": [],
        "questions": [],
        "recommendation": {
            "decision": "Major revision",
            "confidence_percent": 55,
            "rationale": (
                "The descriptive claims cite visible spans; the causal, predictive, "
                "and comparative claims cannot be assessed under the policy matrix."
            ),
            "basis_refs": ["C1", "C4"],
        },
    }


def payload_for(role: Role) -> dict[str, Any]:
    """Return the recorded payload for a role."""
    if role is Role.EXTRACTOR:
        return EXTRACTION_PAYLOAD
    if role is Role.CLASSIFIER:
        return CLASSIFIER_PAYLOAD
    if role is Role.REVIEWER:
        return review_payload()
    return {"claims": []}


def response_for(role: Role, request: LLMRequest, payload: dict[str, Any]) -> LLMResponse:
    """Wrap a payload in a normalized response with a minimal call record."""
    call = LLMCall(
        call_id=f"{role.value}-{request.paper_id or 'none'}",
        run_id=request.run_id,
        paper_id=request.paper_id,
        role=role,
        provider_id=MOCK_MODEL,
        configured_model=MOCK_MODEL,
        provider_model_version=MOCK_MODEL,
        prompt_hash=prompt_hash(request, MOCK_MODEL),
        finish_reason=MOCK_MODEL,
        latency_ms=0,
        created_at=datetime.now(UTC).isoformat(),
    )
    return LLMResponse(
        text=json.dumps(payload, sort_keys=True),
        data=payload,
        finish_reason=MOCK_MODEL,
        provider_model_version=MOCK_MODEL,
        latency_ms=0,
        call=call,
    )


class FixtureLLM:
    """Deterministic extractor, classifier, and reviewer without a network."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Return the fixture payload for the requested role."""
        payload = copy.deepcopy(payload_for(role))
        return response_for(role, request, payload)


@dataclass(frozen=True, slots=True)
class RecordedCall:
    """One recorded completion: role, request, prompt hash, and payload."""

    role: Role
    request: LLMRequest
    prompt_hash: str
    payload: dict[str, Any]


class RecordingLLM:
    """Capture every completion so strict mock responses can be regenerated."""

    def __init__(self) -> None:
        self.calls: list[RecordedCall] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Record the call and return the fixture payload for its role."""
        payload = copy.deepcopy(payload_for(role))
        self.calls.append(
            RecordedCall(
                role=role,
                request=request,
                prompt_hash=prompt_hash(request, MOCK_MODEL),
                payload=payload,
            )
        )
        return response_for(role, request, payload)

    def responses(self) -> dict[str, dict[str, Any]]:
        """Build the strict-mock mapping, rejecting unstable duplicate hashes."""
        mapping: dict[str, dict[str, Any]] = {}
        for call in self.calls:
            existing = mapping.get(call.prompt_hash)
            if existing is not None and existing != call.payload:
                raise ValueError(f"prompt hash {call.prompt_hash} produced two different payloads")
            mapping[call.prompt_hash] = copy.deepcopy(call.payload)
        return mapping


class ReviewServiceFactory:
    """Build a service over the temporary data root with the fixture client."""

    def __init__(self, data_root: Path) -> None:
        self._data_root: Path = data_root

    def __call__(
        self,
        *,
        out: str | Path,
        mock: bool = False,
        llm: LLMClient | None = None,
        manifest: str | Path | None = None,
        allow_in_repo: bool = False,
    ) -> ReviewService:
        config = AppConfig(data_root=str(self._data_root))
        return ReviewService(
            config,
            mock=mock,
            allow_in_repo=allow_in_repo,
            manifest=manifest,
            out=out,
            llm=FixtureLLM() if llm is None else llm,
        )


@pytest.fixture
def mini_paper_dir() -> Path:
    """The committed synthetic paper folder."""
    return MINI_PAPER_DIR


@pytest.fixture
def tmp_data_root(tmp_path: Path) -> Path:
    """A temporary data root for run databases."""
    return tmp_path / "data"


@pytest.fixture
def tmp_out(tmp_path: Path) -> Path:
    """A temporary output directory that does not exist yet."""
    return tmp_path / "out" / "run"


@pytest.fixture
def fixture_config(tmp_data_root: Path) -> AppConfig:
    """A configuration with no providers and a temporary data root."""
    return AppConfig(data_root=str(tmp_data_root))


@pytest.fixture
def fixture_llm() -> FixtureLLM:
    """A fresh deterministic fixture client."""
    return FixtureLLM()


@pytest.fixture
def recording_llm() -> RecordingLLM:
    """A fresh recording client."""
    return RecordingLLM()


@pytest.fixture
def review_service_factory(tmp_data_root: Path) -> ReviewServiceFactory:
    """A factory that wires the fixture client into the real service."""
    return ReviewServiceFactory(tmp_data_root)


__all__ = [
    "CLASSIFIER_PAYLOAD",
    "EXTRACTION_PAYLOAD",
    "MINI_PAPER_DIR",
    "MOCK_MODEL",
    "REPO_ROOT",
    "FixtureLLM",
    "RecordedCall",
    "RecordingLLM",
    "ReviewServiceFactory",
    "payload_for",
    "response_for",
    "review_payload",
]
