"""Model construction and JSON round-trip tests for the domain records."""

from __future__ import annotations

import pytest
from pydantic import BaseModel, ValidationError

from aivony.types import (
    SCHEMA_VERSION,
    AppConfig,
    BasisCode,
    Budget,
    Caps,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DerivedValue,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    ExcludedFile,
    FileRecord,
    GapType,
    ImageTranscription,
    LLMCall,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LocatorKind,
    PageQuality,
    PageSpan,
    PaperRecord,
    PaperStatus,
    ProviderConfig,
    QuantitativeClaim,
    QuarantineRecord,
    Question,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    Role,
    RoleConfig,
    RunManifest,
    SourceKind,
    Span,
    TypeDispute,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
    VisionNeed,
)

BBOX: tuple[float, float, float, float] = (10.0, 20.0, 30.0, 40.0)
CREATED_AT = "2026-01-02T03:04:05+00:00"


def _round_trip[ModelT: BaseModel](model: ModelT) -> ModelT:
    """Serialize a model to JSON and validate it back."""
    return type(model).model_validate_json(model.model_dump_json())


def _span() -> Span:
    return Span(
        span_id="S1",
        file="paper.pdf",
        kind=LocatorKind.PAGE_SPAN,
        page=1,
        char_start=0,
        char_end=42,
        bbox=BBOX,
        text="The intervention reduced the primary outcome.",
        text_hash="span-hash",
        section="Abstract",
    )


def _evidence_ref(tier: EvidenceTier = EvidenceTier.AUTHOR_DATA) -> EvidenceRef:
    span = _span()
    return EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=tier,
        source_kind=SourceKind.TEXT,
        matches_claim=True,
    )


def _verdict(value: VerdictValue = VerdictValue.VERIFIED) -> VerdictRecord:
    return VerdictRecord(
        value=value,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.RANDOMIZED,
        basis_refs=["S1"],
        evidence_confidence=Confidence.HIGH,
        evidence_confidence_rationale="The author data supports the claim.",
        evidence_refs=[_evidence_ref()],
    )


def _claim() -> Claim:
    return Claim(
        id="C1",
        text="The intervention reduced the primary outcome.",
        claim_type=ClaimType.CAUSAL,
        claim_type_source=ClaimTypeSource.TRIGGER,
        type_dispute=TypeDispute(
            claim_id="C1",
            original_type=ClaimType.CAUSAL,
            proposed_type=ClaimType.DESCRIPTIVE,
            reason="Reviewer judged the design observational.",
            rerun_result=ClaimType.CAUSAL,
        ),
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        quantitative=QuantitativeClaim(
            value=12.5,
            comparator="placebo",
            unit="percent",
            numerator=25.0,
            denominator=200.0,
            reported_text="25 of 200 participants (12.5%)",
            source_span="S1",
        ),
        locator=PageSpan(
            file="paper.pdf", page=1, char_start=0, char_end=42, text_hash="span-hash"
        ),
        span_id="S1",
    )


def _dossier() -> DossierRecord:
    claim = _claim()
    return DossierRecord(
        policy_version="1",
        paper_id="mini_paper",
        title="A synthetic trial",
        summary="The paper reports a reduction.",
        main_claims=[claim],
        evidence_check=[ClaimVerdict(claim_id=claim.id, verdict=_verdict())],
        data_code_check=DataCodeCheck(
            files=["data/measurements.csv"],
            tiers=[EvidenceTier.AUTHOR_DATA],
            checks=[
                CheckResult(
                    check_id="K1",
                    claim_id="C1",
                    template_id="row_count",
                    inputs={"file": "data/measurements.csv"},
                    output="200",
                    reported_value="200",
                    status=CheckStatus.OK,
                    basis_code=BasisCode.INTERNAL_CONSISTENCY,
                    tier=EvidenceTier.AUTHOR_DATA,
                    source_kind=SourceKind.FILE,
                    evidence_ref=_evidence_ref(),
                )
            ],
            execution_status=CheckStatus.NOT_RUN,
            outcomes=["Execution is disabled by policy."],
        ),
        reporting_gaps=[
            ReportingGap(
                id="G1",
                gap_type=GapType.MISSING_INFORMATION,
                text="The sampling frame is not described.",
                basis_refs=["C1"],
            )
        ],
        questions=[Question(text="How were participants sampled?", basis_refs=["G1"])],
        recommendation=Recommendation(
            decision=RecommendationDecision.MINOR_REVISION,
            confidence=Confidence.MEDIUM,
            confidence_percent=55,
            rationale="Only reporting gaps remain.",
            basis_refs=["G1"],
        ),
        excluded_files=[
            ExcludedFile(
                path="supplements/correction.pdf",
                reason="prohibited_type",
                label="correction",
                kind="file",
                page=1,
            )
        ],
        parse_quality=[
            PageQuality(
                file="paper.pdf", page=1, chars=1800, tables=1, figures=1, figures_with_caption=1
            )
        ],
        metadata={"manifest": "sources.csv"},
    )


def test_span_round_trip_and_locator() -> None:
    span = _span()
    restored = _round_trip(span)
    assert restored == span

    locator = span.to_locator()
    assert isinstance(locator, PageSpan)
    assert locator.page == 1
    assert locator.char_end == 42


def test_image_span_builds_image_locator() -> None:
    span = Span(
        span_id="S9",
        file="paper.pdf",
        kind=LocatorKind.IMAGE_TRANSCRIPTION,
        page=3,
        bbox=BBOX,
        text="bar chart transcription",
        text_hash="image-text-hash",
        image_hash="image-hash",
        model_version="vision-v1",
    )
    locator = span.to_locator()
    assert isinstance(locator, ImageTranscription)
    assert locator.image_hash == "image-hash"


def test_claim_round_trip() -> None:
    claim = _claim()
    assert _round_trip(claim) == claim


def test_verdict_round_trip() -> None:
    verdict = _verdict()
    restored = _round_trip(verdict)
    assert restored == verdict
    assert len(verdict.evidence_refs) == 1


def test_dossier_round_trip() -> None:
    dossier = _dossier()
    restored = _round_trip(dossier)
    assert restored == dossier
    assert dossier.schema_version == SCHEMA_VERSION == "2"
    assert restored.summary == dossier.summary


def test_recommendation_round_trip_with_confidence_percent() -> None:
    recommendation = Recommendation(
        decision=RecommendationDecision.MINOR_REVISION,
        confidence=Confidence.HIGH,
        confidence_percent=72,
        rationale="Only reporting gaps remain.",
        basis_refs=["G1"],
    )
    restored = _round_trip(recommendation)
    assert restored == recommendation
    assert restored.confidence_percent == 72
    assert list(Recommendation.model_fields) == [
        "decision",
        "confidence",
        "confidence_percent",
        "rationale",
        "basis_refs",
    ]


def test_recommendation_confidence_percent_is_optional() -> None:
    recommendation = Recommendation(
        decision=RecommendationDecision.ACCEPT,
        confidence=Confidence.HIGH,
        rationale="Every main claim is Verified.",
    )
    assert recommendation.confidence_percent is None
    assert _round_trip(recommendation) == recommendation


@pytest.mark.parametrize("percent", [-1, 101])
def test_recommendation_rejects_out_of_range_confidence_percent(percent: int) -> None:
    with pytest.raises(ValidationError):
        Recommendation(
            decision=RecommendationDecision.ACCEPT,
            confidence=Confidence.HIGH,
            confidence_percent=percent,
            rationale="Every main claim is Verified.",
        )


def test_quarantine_record_round_trip() -> None:
    record = QuarantineRecord(
        quarantine_id="Q1",
        paper_id="mini_paper",
        file="supplements/correction.pdf",
        page=1,
        span_id="S99",
        label="correction",
        reason="prohibited_type",
        redacted_header="Correction to",
        text_hash="quarantine-hash",
    )
    assert _round_trip(record) == record


def test_derived_value_and_vision_need_round_trip() -> None:
    derived = DerivedValue(
        id="D1",
        operation="percentage",
        input_span_ids=["S1", "S2"],
        unit="percent",
        precision=1,
    )
    assert _round_trip(derived) == derived

    vision = VisionNeed(
        claim_id="C1",
        figure_locator=PageSpan(file="paper.pdf", page=2, char_start=0, char_end=10),
        reason="Figure body holds the outcome value.",
    )
    assert _round_trip(vision) == vision


def test_run_manifest_round_trip() -> None:
    manifest = RunManifest(
        run_id="run-1",
        schema_version="1",
        pipeline_version="0.1.0",
        policy_version="1",
        prompt_version="1",
        git_commit="deadbeef",
        config_hash="config-hash",
        manifest_path="sources.csv",
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:8080/v1",
                api_key_env="AIVONY_LOCAL_KEY",
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="local", model="model-a")},
        execution_consent="disabled",
        vision_enabled=False,
        allow_in_repo=False,
        too_long_policy="stop",
        budget=Budget(max_requests=10, budget_usd=1.5, deadline_seconds=600),
        input_hashes={"paper.pdf": "paper-hash"},
        started_at=CREATED_AT,
        ended_at=CREATED_AT,
    )
    assert _round_trip(manifest) == manifest


def test_app_config_and_caps_round_trip() -> None:
    config = AppConfig(
        providers=[
            ProviderConfig(id="local", base_url="http://127.0.0.1:8080/v1", api_key_env="KEY")
        ],
        roles={Role.EXTRACTOR: RoleConfig(provider_id="local")},
        default_provider="local",
        caps=Caps(claims_per_paper=8),
        data_root="/data",
        out_root="/out",
    )
    assert _round_trip(config) == config


def test_provider_base_url_allows_https_and_loopback_http() -> None:
    for base_url in (
        "https://api.example.com/v1",
        "http://127.0.0.1:9/v1",
        "http://localhost:8080/v1",
        "http://[::1]:9/v1",
    ):
        provider = ProviderConfig(id="p", base_url=base_url, api_key_env="KEY")
        assert provider.base_url == base_url


def test_provider_base_url_rejects_cleartext_remote_and_bad_schemes() -> None:
    for base_url in (
        "http://api.example.com/v1",
        "ftp://api.example.com/v1",
        "api.example.com/v1",
        "https:///v1",
    ):
        with pytest.raises(ValidationError, match="base_url must use https"):
            ProviderConfig(id="p", base_url=base_url, api_key_env="KEY")


def test_llm_request_and_response_round_trip() -> None:
    call = LLMCall(
        call_id="call-1",
        run_id="run-1",
        paper_id="mini_paper",
        role=Role.REVIEWER,
        provider_id="local",
        configured_model="model-a",
        provider_model_version="model-a-2026-01-01",
        prompt_hash="prompt-hash",
        prompt_tokens=100,
        output_tokens=20,
        finish_reason="stop",
        latency_ms=250,
        cost_free_usd=0.0,
        created_at=CREATED_AT,
    )
    request = LLMRequest(
        messages=[
            LLMMessage(role="system", content="You are a reviewer."),
            LLMMessage(role="user", content="Claim C1."),
        ],
        response_schema={"type": "object"},
        temperature=0.0,
        run_id="run-1",
        paper_id="mini_paper",
        quarantine_texts=["Correction to"],
    )
    response = LLMResponse(
        text='{"summary": "ok"}',
        data={"summary": "ok"},
        prompt_tokens=100,
        output_tokens=20,
        finish_reason="stop",
        provider_model_version="model-a-2026-01-01",
        latency_ms=250,
        call=call,
    )
    assert _round_trip(request) == request
    assert _round_trip(call) == call
    assert _round_trip(response) == response


def test_file_and_paper_records_round_trip() -> None:
    file_record = FileRecord(
        path="data/measurements.csv",
        name="measurements.csv",
        sha256="file-hash",
        material_type="Author workbook",
        label="data",
        tier=EvidenceTier.AUTHOR_DATA,
        visible=True,
    )
    paper_record = PaperRecord(
        run_id="run-1",
        paper_id="mini_paper",
        title="A synthetic trial",
        status=PaperStatus.OK,
        sections_not_assessed=[],
        started_at=CREATED_AT,
        ended_at=CREATED_AT,
        cost_usd=0.0,
        validation_status="ok",
    )
    assert _round_trip(file_record) == file_record
    assert _round_trip(paper_record) == paper_record
