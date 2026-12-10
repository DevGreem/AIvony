"""Offline tests for the optional vision transcription stage."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

import aivony.policy as policy_module
from aivony.classify import classify_pages
from aivony.ingest import ingest_files
from aivony.inspect.vision import (
    REASON_CAP_REACHED,
    REASON_INVALID_RESPONSE,
    REASON_QUARANTINED,
    VisionTranscription,
    transcribe_vision_needs,
)
from aivony.llm import (
    LLMError,
    LLMRequest,
    LLMResponse,
    MockLLMClient,
    load_mock_responses,
    prompt_hash,
)
from aivony.llm.gateway import OpenAICompatibleClient
from aivony.parse import parse_folder
from aivony.parse.images import (
    REASON_PAGE_MISSING,
    REASON_REGION_COVERS_PAGE,
    RenderedRegion,
    RenderFailure,
    render_figure_region,
)
from aivony.review import (
    apply_vision_transcriptions,
    downgrade_vision_claims,
    synthesize,
)
from aivony.store import Database, Repository
from aivony.types import (
    AppConfig,
    BasisCode,
    Caps,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    FigureCaption,
    LLMCall,
    LLMImage,
    LLMMessage,
    LocatorKind,
    PageQuality,
    ProviderConfig,
    Recommendation,
    RecommendationDecision,
    Role,
    RoleConfig,
    SourceKind,
    Span,
    VisionNeed,
)
from aivony.validate import lint

_LOW = Confidence.LOW
_MEDIUM = Confidence.MEDIUM
_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_MOCK_RESPONSES = Path(__file__).resolve().parent / "fixtures" / "mock_responses.json"
_KEY_VAR = "AIVONY_VISION_TEST_KEY"
_IMAGE_HASH = "a" * 64


def _fixture() -> tuple[Any, Any, Any]:
    ingested = ingest_files(_FIXTURE)
    paper = ingested.papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)
    manifests = classify_pages(parsed)
    return parsed, manifests, paper


def _caption_locator(figure_id: str = "F1") -> FigureCaption:
    parsed, _manifests, _paper = _fixture()
    figure = next(item for item in parsed.figures if item.figure_id == figure_id)
    assert figure.caption_span is not None
    span = figure.caption_span
    return FigureCaption(
        file=span.file,
        page=span.page or 1,
        figure_id=figure_id,
        char_start=span.char_start or 0,
        char_end=span.char_end or 0,
    )


def _need(claim_id: str, figure_id: str = "F1") -> VisionNeed:
    return VisionNeed(
        claim_id=claim_id,
        figure_locator=_caption_locator(figure_id),
        reason="the claim needs the figure body",
    )


def _synthetic_need(claim_id: str, figure_id: str) -> VisionNeed:
    """Build a need for a figure ID that does not exist in the fixture."""
    base = _caption_locator()
    return VisionNeed(
        claim_id=claim_id,
        figure_locator=base.model_copy(update={"figure_id": figure_id}),
        reason="the claim needs the figure body",
    )


def _vision_response(
    request: LLMRequest,
    payload: dict[str, object],
    *,
    image_tokens: int = 257,
    model_version: str = "fake-vision-2026",
) -> LLMResponse:
    call = LLMCall(
        call_id="vision-call",
        run_id=request.run_id,
        paper_id=request.paper_id,
        role=Role.VISION,
        provider_id="fake",
        configured_model="fake-vision",
        provider_model_version=model_version,
        prompt_hash=prompt_hash(request, "fake-vision"),
        prompt_tokens=100,
        image_tokens=image_tokens,
        output_tokens=20,
        finish_reason="stop",
        latency_ms=1,
        created_at=datetime.now(UTC).isoformat(),
    )
    return LLMResponse(
        text=json.dumps(payload, sort_keys=True),
        data=payload,
        prompt_tokens=100,
        output_tokens=20,
        provider_model_version=model_version,
        latency_ms=1,
        call=call,
    )


class _FakeVisionClient:
    """Replay fixture payloads, inject needs, and answer the vision role."""

    def __init__(
        self,
        *,
        vision_payload: dict[str, object] | None = None,
        vision_error: LLMError | None = None,
        need_claim_ids: tuple[str, ...] = ("C1",),
        calls: list[LLMCall] | None = None,
    ) -> None:
        self._base = MockLLMClient(load_mock_responses(_MOCK_RESPONSES))
        self._vision_payload = vision_payload or {
            "labels": ["Intervention", "Control", "Primary score"],
            "values": ["12.4", "14.9"],
            "relevance": "The figure reports the same group means as the abstract.",
        }
        self._vision_error = vision_error
        self._need_claim_ids = need_claim_ids
        self._calls = calls if calls is not None else []
        self.vision_requests: list[LLMRequest] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        if role is Role.REVIEWER:
            response = self._base.complete(role, request)
            payload = copy.deepcopy(response.data) or {}
            payload["vision_needs"] = [
                {
                    "claim_id": claim_id,
                    "figure_locator": _caption_locator().model_dump(mode="json"),
                    "reason": "the claim needs the figure body",
                }
                for claim_id in self._need_claim_ids
            ]
            return response.model_copy(
                update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
            )
        if role is Role.VISION:
            self.vision_requests.append(request)
            if self._vision_error is not None:
                raise self._vision_error
            response = _vision_response(request, self._vision_payload)
            self._calls.append(response.call)
            return response
        return self._base.complete(role, request)


def _span(
    span_id: str,
    *,
    kind: LocatorKind = LocatorKind.IMAGE_TRANSCRIPTION,
    text: str = "Figure transcription. Values: 12.4; 14.9. Relevance: same means.",
    page: int = 2,
    image_hash: str = _IMAGE_HASH,
    model_version: str = "fake-vision-2026",
) -> Span:
    return Span(
        span_id=span_id,
        file="paper.pdf",
        kind=kind,
        page=page,
        char_start=0 if kind is LocatorKind.PAGE_SPAN else None,
        char_end=len(text) if kind is LocatorKind.PAGE_SPAN else None,
        bbox=(10.0, 20.0, 300.0, 400.0),
        text=text,
        text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        visible=True,
        image_hash=image_hash if kind is LocatorKind.IMAGE_TRANSCRIPTION else None,
        model_version=model_version if kind is LocatorKind.IMAGE_TRANSCRIPTION else None,
    )


class _Resolver:
    """Small linter resolver backed by an explicit span map."""

    def __init__(self, spans: list[Span]) -> None:
        self._spans = {span.span_id: span for span in spans}

    def get_span(self, span_id: str) -> Span | None:
        return self._spans.get(span_id)

    def get_derived_value(self, derived_id: str) -> None:
        del derived_id

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        del span_id, file, page
        return False

    def get_policy_version(self, run_id: str) -> str:
        del run_id
        return policy_module.POLICY_VERSION

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        del run_id, paper_id
        return [PageQuality(file="paper.pdf", page=2, chars=100)]


def _dossier(
    verdict_value: str,
    reason_code: str,
    *,
    claim_text: str = "The mean primary score was 12.4 in the intervention group.",
    basis: BasisCode = BasisCode.INTERNAL_CONSISTENCY,
    evidence: list[EvidenceRef] | None = None,
) -> DossierRecord:
    claim = Claim(
        id="C1",
        text=claim_text,
        claim_type=ClaimType.DESCRIPTIVE,
        claim_type_source=ClaimTypeSource.CLASSIFIER,
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
    )
    refs = list(evidence or [])
    from aivony.types import VerdictReason, VerdictRecord, VerdictValue

    record = VerdictRecord(
        value=VerdictValue(verdict_value),
        reason_code=VerdictReason(reason_code),
        basis_code=basis,
        basis_refs=[],
        evidence_confidence=_LOW,
        evidence_confidence_rationale="The cited evidence maps to low confidence.",
        evidence_refs=refs,
    )
    recommendation = Recommendation(
        decision=RecommendationDecision.MAJOR_REVISION,
        confidence=_MEDIUM,
        confidence_percent=55,
        rationale="One main claim cannot be assessed.",
        basis_refs=["C1"],
    )
    return DossierRecord(
        policy_version=policy_module.POLICY_VERSION,
        paper_id="mini_paper",
        summary="The report supports one descriptive claim with visible evidence.",
        main_claims=[claim],
        evidence_check=[ClaimVerdict(claim_id="C1", verdict=record)],
        data_code_check=DataCodeCheck(
            files=["paper.pdf"],
            tiers=[EvidenceTier.PAPER_TABLE],
            outcomes=["review only"],
            execution_status=CheckStatus.NOT_RUN,
        ),
        recommendation=recommendation,
        parse_quality=[PageQuality(file="paper.pdf", page=2, chars=100)],
        metadata={"vision_enabled": True},
    )


def _table_ref(span: Span) -> EvidenceRef:
    return EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=EvidenceTier.PAPER_TABLE,
        source_kind=SourceKind.TEXT,
        matches_claim=True,
    )


def _vision_ref(span: Span) -> EvidenceRef:
    return EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=EvidenceTier.TRANSCRIPTION,
        source_kind=SourceKind.VISION_TRANSCRIPTION,
        matches_claim=True,
    )


def _image_config(*, supports_vision: bool) -> AppConfig:
    return AppConfig(
        providers=[
            ProviderConfig(
                id="stub",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_json=True,
                supports_vision=supports_vision,
                max_context=8192,
            )
        ],
        roles={
            Role.EXTRACTOR: RoleConfig(provider_id="stub", model="stub-model"),
            Role.CLASSIFIER: RoleConfig(provider_id="stub", model="stub-model"),
            Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model"),
            Role.VISION: RoleConfig(provider_id="stub", model="stub-model"),
        },
    )


def _service_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_json=True,
                supports_vision=True,
                max_context=128000,
            )
        ],
        roles={
            Role.EXTRACTOR: RoleConfig(provider_id="local", model="test-model"),
            Role.CLASSIFIER: RoleConfig(provider_id="local", model="test-model"),
            Role.REVIEWER: RoleConfig(provider_id="local", model="test-model"),
            Role.VISION: RoleConfig(provider_id="local", model="visual-model"),
        },
        data_root=str(tmp_path / "data"),
        out_root=str(tmp_path / "out"),
    )


def test_render_figure_region_is_local_and_has_provenance(tmp_path: Path) -> None:
    parsed, _manifests, _paper = _fixture()
    figure = next(item for item in parsed.figures if item.figure_id == "F1")
    caption = figure.caption_span
    assert caption is not None
    page_text = next(page for page in parsed.pages if page.page == figure.page)

    result = render_figure_region(
        _FIXTURE / "paper.pdf",
        file="paper.pdf",
        page=figure.page,
        paper_id="mini_paper",
        run_dir=tmp_path,
        caption_range=(caption.char_start or 0, caption.char_end or 0),
        page_text=page_text,
        figure_id=figure.figure_id,
        dpi=72,
    )

    assert isinstance(result, RenderedRegion)
    image = tmp_path / result.image_path
    assert image.is_file()
    assert result.image_path.startswith("artifacts/mini_paper/")
    assert result.image_path.endswith(".png")
    assert result.image_hash == hashlib.sha256(image.read_bytes()).hexdigest()
    assert result.bbox[0] >= 0 and result.bbox[1] >= 0
    assert result.bbox[2] <= 595.3 and result.bbox[3] <= 841.9
    assert result.width < 595
    assert result.height < 842


def test_render_missing_page_returns_a_reason(tmp_path: Path) -> None:
    result = render_figure_region(
        _FIXTURE / "paper.pdf",
        file="paper.pdf",
        page=99,
        paper_id="mini_paper",
        run_dir=tmp_path,
    )

    assert isinstance(result, RenderFailure)
    assert result.reason == REASON_PAGE_MISSING


def test_render_rejects_a_page_sized_bbox(tmp_path: Path) -> None:
    import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]

    document = pdfium.PdfDocument(str(_FIXTURE / "paper.pdf"))
    try:
        width, height = document[1].get_size()
    finally:
        document.close()

    result = render_figure_region(
        _FIXTURE / "paper.pdf",
        file="paper.pdf",
        page=2,
        paper_id="mini_paper",
        run_dir=tmp_path,
        bbox=(0.0, 0.0, width, height),
    )

    assert isinstance(result, RenderFailure)
    assert result.reason == REASON_REGION_COVERS_PAGE
    assert not (tmp_path / "artifacts").exists()


def test_vision_cap_and_deduplication(tmp_path: Path) -> None:
    parsed, manifests, paper = _fixture()
    needs = [
        _need("C1", "F1"),
        _need("C2", "F1"),
        _synthetic_need("C3", "F2"),
        _synthetic_need("C4", "F3"),
        _synthetic_need("C5", "F4"),
    ]
    client = _FakeVisionClient(need_claim_ids=())

    outcome = transcribe_vision_needs(
        needs,
        paper_id=paper.paper_id,
        parsed=parsed,
        paper_dir=paper.path,
        claims={f"C{index}": "The mean primary score was 12.4." for index in range(1, 6)},
        client=client,
        caps=Caps(vision_calls_per_paper=3),
        run_dir=tmp_path,
        is_quarantined=lambda _locator: False,
        existing_span_ids={span.span_id for span in manifests.visible_spans},
        dpi=72,
    )

    assert len(client.vision_requests) == 3
    assert outcome.cap == 3
    assert outcome.deduplicated == 1
    assert sum(1 for result in outcome.results if result.span is not None) == 3
    assert outcome.results[-1].status == "not_run"
    assert outcome.results[-1].reason == REASON_CAP_REACHED
    assert len({result.span.span_id for result in outcome.results if result.span}) == 3


def test_quarantined_need_is_refused_before_render(tmp_path: Path) -> None:
    parsed, manifests, paper = _fixture()
    client = _FakeVisionClient(need_claim_ids=())

    outcome = transcribe_vision_needs(
        [_need("C1")],
        paper_id=paper.paper_id,
        parsed=parsed,
        paper_dir=paper.path,
        claims={"C1": "The mean primary score was 12.4."},
        client=client,
        caps=Caps(),
        run_dir=tmp_path,
        is_quarantined=lambda _locator: True,
        existing_span_ids={span.span_id for span in manifests.visible_spans},
        dpi=72,
    )

    assert client.vision_requests == []
    assert outcome.results[0].status == "not_run"
    assert outcome.results[0].reason == REASON_QUARANTINED
    assert outcome.results[0].span is None
    assert not (tmp_path / "artifacts").exists()


def test_vision_rejects_a_file_outside_the_visible_manifest(tmp_path: Path) -> None:
    parsed, manifests, paper = _fixture()
    need = _need("C1")
    locator = cast(FigureCaption, need.figure_locator).model_copy(update={"file": "outside.pdf"})
    need = need.model_copy(update={"figure_locator": locator})
    client = _FakeVisionClient(need_claim_ids=())

    outcome = transcribe_vision_needs(
        [need],
        paper_id=paper.paper_id,
        parsed=parsed,
        paper_dir=paper.path,
        claims={"C1": "The mean primary score was 12.4."},
        client=client,
        caps=Caps(),
        run_dir=tmp_path,
        is_quarantined=lambda _locator: False,
        existing_span_ids={span.span_id for span in manifests.visible_spans},
        dpi=72,
    )

    assert client.vision_requests == []
    assert outcome.results[0].status == "not_run"
    assert outcome.results[0].reason == "unknown_file"
    assert not (tmp_path / "artifacts").exists()


def test_malformed_vision_response_stores_no_span(tmp_path: Path) -> None:
    parsed, manifests, paper = _fixture()
    client = _FakeVisionClient(
        vision_payload={"unexpected": "value"},
        need_claim_ids=(),
    )

    outcome = transcribe_vision_needs(
        [_need("C1")],
        paper_id=paper.paper_id,
        parsed=parsed,
        paper_dir=paper.path,
        claims={"C1": "The mean primary score was 12.4."},
        client=client,
        caps=Caps(),
        run_dir=tmp_path,
        is_quarantined=lambda _locator: False,
        existing_span_ids={span.span_id for span in manifests.visible_spans},
        dpi=72,
    )

    assert outcome.results[0].status == "failed"
    assert outcome.results[0].reason == REASON_INVALID_RESPONSE
    assert outcome.results[0].span is None
    assert outcome.transcriptions == []


def test_image_transcription_span_round_trips_through_the_store(tmp_path: Path) -> None:
    parsed, manifests, paper = _fixture()
    client = _FakeVisionClient(need_claim_ids=())

    outcome = transcribe_vision_needs(
        [_need("C1")],
        paper_id=paper.paper_id,
        parsed=parsed,
        paper_dir=paper.path,
        claims={"C1": "The mean primary score was 12.4."},
        client=client,
        caps=Caps(),
        run_dir=tmp_path,
        is_quarantined=lambda _locator: False,
        existing_span_ids={span.span_id for span in manifests.visible_spans},
        dpi=72,
    )
    span = outcome.results[0].span
    assert span is not None
    assert span.kind is LocatorKind.IMAGE_TRANSCRIPTION

    db = Database(tmp_path / "run.sqlite")
    db.migrate()
    repository = Repository(db)
    try:
        repository.insert_span("run", "mini_paper", span)
        stored = repository.get_span(span.span_id, paper_id="mini_paper")
        assert stored is not None
        locator = stored.to_locator()
        assert locator.kind == "image_transcription"
        assert locator.image_hash == span.image_hash
        assert locator.model_version == "fake-vision-2026"
        assert locator.bbox == span.bbox
    finally:
        db.close()


def test_corroborated_claim_is_upgraded_and_lints_clean() -> None:
    table = _span(
        "S4",
        kind=LocatorKind.PAGE_SPAN,
        text="The mean primary score was 12.4 in the intervention group.",
    )
    vision = _span("S100")
    dossier = _dossier(
        "Cannot be assessed",
        "vision_disabled",
        evidence=[_table_ref(table)],
    )
    claim = dossier.main_claims[0].model_copy(
        update={"span_id": "S4", "locator": table.to_locator()}
    )
    dossier = dossier.model_copy(update={"main_claims": [claim]})

    updated = apply_vision_transcriptions(
        dossier,
        [VisionTranscription(claim_ids=("C1",), span=vision)],
        policy_module,
    )
    verdict = updated.evidence_check[0].verdict
    assert verdict.value.value == "Verified"
    assert verdict.reason_code.value == "evidence_supports"
    assert [reference.span_id for reference in verdict.evidence_refs] == ["S4", "S100"]
    assert verdict.evidence_refs[1].tier is EvidenceTier.TRANSCRIPTION
    assert verdict.evidence_refs[1].source_kind is SourceKind.VISION_TRANSCRIPTION
    assert verdict.evidence_refs[1].text.endswith("…") or len(verdict.evidence_refs[1].text) < 400

    synthesized = synthesize(updated, policy_module)
    report = lint(synthesized, _Resolver([table, vision]), "run")
    assert report.ok, [finding.message for finding in report.findings]


def test_vision_only_support_stays_unassessable() -> None:
    vision = _span("S100")
    dossier = _dossier("Cannot be assessed", "vision_disabled")

    updated = apply_vision_transcriptions(
        dossier,
        [VisionTranscription(claim_ids=("C1",), span=vision)],
        policy_module,
    )
    verdict = updated.evidence_check[0].verdict
    assert verdict.value.value == "Cannot be assessed"
    assert verdict.reason_code.value == "vision_transcription_only"
    assert [reference.span_id for reference in verdict.evidence_refs] == ["S100"]


def test_linter_rejects_vision_only_verified() -> None:
    vision = _span("S100")
    dossier = _dossier(
        "Verified",
        "evidence_supports",
        evidence=[_vision_ref(vision)],
    )

    report = lint(dossier, _Resolver([vision]), "run")

    messages = [finding.message for finding in report.findings if finding.rule == "matrix"]
    assert any("vision_transcription_only" in message for message in messages)


def test_transcription_disagreement_keeps_stronger_evidence_and_records_a_gap() -> None:
    table = _span("S4", kind=LocatorKind.PAGE_SPAN, text="The mean primary score was 12.4.")
    vision = _span("S100", text="Figure transcription. Values: 99.9.")
    dossier = _dossier(
        "Verified",
        "evidence_supports",
        evidence=[_table_ref(table)],
    )

    updated = apply_vision_transcriptions(
        dossier,
        [VisionTranscription(claim_ids=("C1",), span=vision)],
        policy_module,
    )
    verdict = updated.evidence_check[0].verdict
    assert verdict.value.value == "Verified"
    assert [reference.span_id for reference in verdict.evidence_refs] == ["S4"]
    assert updated.reporting_gaps
    gap = updated.reporting_gaps[-1]
    assert "S100" in gap.basis_refs
    assert gap.gap_type.value == "documented_problem"


def test_transcription_does_not_override_a_strong_contradiction() -> None:
    table = _span("S4", kind=LocatorKind.PAGE_SPAN, text="The mean primary score was 12.4.")
    vision = _span("S100", text="Figure transcription. Values: 99.9.")
    conflict = EvidenceRef(
        span_id=table.span_id,
        locator=table.to_locator(),
        text=table.text,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.TABLE,
        matches_claim=False,
    )
    dossier = _dossier(
        "Contradicted",
        "evidence_conflicts",
        evidence=[conflict],
    )

    updated = apply_vision_transcriptions(
        dossier,
        [VisionTranscription(claim_ids=("C1",), span=vision)],
        policy_module,
    )
    verdict = updated.evidence_check[0].verdict
    assert verdict.value.value == "Contradicted"
    assert [reference.span_id for reference in verdict.evidence_refs] == ["S4"]
    assert updated.reporting_gaps
    assert "S100" in updated.reporting_gaps[-1].basis_refs


def test_vision_off_keeps_the_disabled_downgrade() -> None:
    downgraded = downgrade_vision_claims(
        _dossier("Verified", "evidence_supports"),
        {"C1"},
    )
    verdict = downgraded.evidence_check[0].verdict
    assert verdict.value.value == "Cannot be assessed"
    assert verdict.reason_code.value == "vision_disabled"


def test_service_transcribes_figure_and_attributes_image_tokens(tmp_path: Path) -> None:
    from aivony.service import ReviewService

    calls: list[LLMCall] = []
    client = _FakeVisionClient(calls=calls)
    out = tmp_path / "run"
    result = ReviewService(
        _service_config(tmp_path),
        out=out,
        llm=client,
        vision_enabled=True,
    ).start(_FIXTURE)

    assert result.exit_code == 0, result.errors
    assert result.vision_enabled is True
    dossier = json.loads((out / "mini_paper" / "dossier.json").read_text(encoding="utf-8"))
    assert dossier["metadata"]["vision_enabled"] is True
    assert dossier["metadata"]["vision"]["status"] == "transcribed"
    assert dossier["metadata"]["vision"]["model_versions"] == ["fake-vision-2026"]
    assert "base64" not in (out / "mini_paper" / "dossier.json").read_text(encoding="utf-8")

    artifact_dir = out / "artifacts" / "mini_paper"
    assert len(list(artifact_dir.glob("*.png"))) == 1

    db = Database(tmp_path / "data" / "runs" / out.name / "run.sqlite")
    try:
        repository = Repository(db)
        spans = repository.get_spans(out.name, "mini_paper")
        vision_spans = [span for span in spans if span.kind is LocatorKind.IMAGE_TRANSCRIPTION]
        assert len(vision_spans) == 1
        assert vision_spans[0].image_hash is not None
        assert vision_spans[0].model_version == "fake-vision-2026"
        assert calls and calls[0].role is Role.VISION
        assert calls[0].image_tokens == 257
        events = (
            db.connect()
            .execute("SELECT kind FROM events WHERE kind LIKE 'vision%' ORDER BY seq")
            .fetchall()
        )
        kinds = [str(row["kind"]) for row in events]
        assert "vision_requested" in kinds
        assert "vision_transcribed" in kinds
    finally:
        db.close()


def test_service_vision_failure_keeps_claims_honest(tmp_path: Path) -> None:
    from aivony.service import ReviewService

    client = _FakeVisionClient(vision_error=LLMError("timeout", "vision timed out"))
    out = tmp_path / "run"
    result = ReviewService(
        _service_config(tmp_path),
        out=out,
        llm=client,
        vision_enabled=True,
    ).start(_FIXTURE)

    assert result.exit_code == 0, result.errors
    dossier = json.loads((out / "mini_paper" / "dossier.json").read_text(encoding="utf-8"))
    assert dossier["metadata"]["vision"]["status"] == "failed"
    assert dossier["metadata"]["vision"]["transcribed"] == 0

    db = Database(tmp_path / "data" / "runs" / out.name / "run.sqlite")
    try:
        repository = Repository(db)
        spans = repository.get_spans(out.name, "mini_paper")
        assert not [span for span in spans if span.kind is LocatorKind.IMAGE_TRANSCRIPTION]
        events = (
            db.connect().execute("SELECT kind FROM events WHERE kind LIKE 'vision%'").fetchall()
        )
        assert any(row["kind"] == "vision_failed" for row in events)
    finally:
        db.close()


def test_service_vision_off_sends_no_image(tmp_path: Path) -> None:
    from aivony.service import ReviewService

    client = _FakeVisionClient()
    out = tmp_path / "run"
    result = ReviewService(
        _service_config(tmp_path),
        out=out,
        llm=client,
        vision_enabled=False,
    ).start(_FIXTURE)

    assert result.exit_code == 0, result.errors
    assert result.vision_enabled is False
    assert client.vision_requests == []
    assert not (out / "artifacts").exists()


def test_mock_vision_without_a_recorded_response_falls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aivony.service import ReviewService

    monkeypatch.delenv("AIVONY_MOCK_RESPONSES", raising=False)
    out = tmp_path / "run"
    result = ReviewService(
        _service_config(tmp_path),
        mock=True,
        out=out,
        vision_enabled=True,
    ).start(_FIXTURE)

    assert result.exit_code == 0, result.errors
    dossier = json.loads((out / "mini_paper" / "dossier.json").read_text(encoding="utf-8"))
    assert dossier["metadata"]["vision"]["status"] == "failed"
    assert dossier["metadata"]["vision"]["transcribed"] == 0
    assert "unrecorded_prompt" in json.dumps(dossier["metadata"]["vision"])


def test_doctor_reports_the_optional_vision_role(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aivony.service import doctor

    monkeypatch.setenv(_KEY_VAR, "test-key")
    report = doctor(_image_config(supports_vision=True), tmp_path, no_probe=True)
    check = next(item for item in report.checks if item.name == "vision")

    assert check.ok is True
    assert "vision role ready" in check.detail

    refused = doctor(_image_config(supports_vision=False), tmp_path, no_probe=True)
    unavailable = next(item for item in refused.checks if item.name == "vision")
    assert unavailable.ok is True
    assert "supports_vision" in unavailable.detail


def test_preflight_refuses_a_provider_without_supports_vision(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from aivony.service import PreflightError, ReviewService

    monkeypatch.setenv(_KEY_VAR, "test-key")
    service = ReviewService(
        _image_config(supports_vision=False),
        out=tmp_path / "run",
        vision_enabled=True,
    )

    with pytest.raises(PreflightError) as error:
        service.start(_FIXTURE)

    assert "supports_vision" in error.value.cause
    assert not (tmp_path / "run").exists()


def test_gateway_rejects_an_image_without_supports_vision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-key")
    calls: list[LLMCall] = []
    called = False
    request = LLMRequest(
        messages=[
            LLMMessage(
                role="user",
                content="transcribe",
                image=LLMImage(
                    mime_type="image/png",
                    data_base64="aGVsbG8=",
                    sha256=_IMAGE_HASH,
                ),
            )
        ],
        response_schema={"type": "object"},
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(500)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _image_config(supports_vision=False),
            call_sink=calls.append,
            http_client=http_client,
        )
        with pytest.raises(LLMError) as error:
            client.complete(Role.VISION, request)

    assert error.value.failure_class == "vision_unsupported"
    assert called is False
    assert calls and calls[-1].error_class == "vision_unsupported"
    assert calls[-1].role is Role.VISION


def test_gateway_sends_an_openai_image_content_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-key")
    captured: dict[str, object] = {}
    calls: list[LLMCall] = []
    request = LLMRequest(
        messages=[
            LLMMessage(
                role="user",
                content="transcribe the figure",
                image=LLMImage(
                    mime_type="image/png",
                    data_base64="aGVsbG8=",
                    sha256=_IMAGE_HASH,
                ),
            )
        ],
        response_schema={"type": "object"},
        max_output_tokens=64,
    )

    def handler(http_request: httpx.Request) -> httpx.Response:
        captured.update(cast(dict[str, object], json.loads(http_request.content)))
        return httpx.Response(
            200,
            json={
                "id": "completion",
                "object": "chat.completion",
                "created": 0,
                "model": "stub-model-2026",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": '{"labels": ["x"]}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 11,
                    "completion_tokens": 2,
                    "total_tokens": 13,
                    "prompt_tokens_details": {"cached_tokens": 0, "image_tokens": 257},
                    "completion_tokens_details": {"reasoning_tokens": 0},
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _image_config(supports_vision=True),
            call_sink=calls.append,
            http_client=http_client,
        )
        response = client.complete(Role.VISION, request)

    messages = cast(list[dict[str, object]], captured["messages"])
    content = cast(list[dict[str, object]], messages[0]["content"])
    assert content[0] == {"type": "text", "text": "transcribe the figure"}
    assert content[1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/png;base64,aGVsbG8="},
    }
    assert response.call.image_tokens == 257


def test_prompt_hash_uses_image_provenance_not_bytes() -> None:
    image = LLMImage(mime_type="image/png", data_base64="AAAA", sha256=_IMAGE_HASH)
    base = LLMRequest(messages=[LLMMessage(role="user", content="transcribe", image=image)])
    same_hash_other_bytes = base.model_copy(
        update={
            "messages": [
                LLMMessage(
                    role="user",
                    content="transcribe",
                    image=image.model_copy(update={"data_base64": "BBBB"}),
                )
            ]
        }
    )
    other_hash = base.model_copy(
        update={
            "messages": [
                LLMMessage(
                    role="user",
                    content="transcribe",
                    image=image.model_copy(update={"sha256": "b" * 64}),
                )
            ]
        }
    )

    assert prompt_hash(base, "model") == prompt_hash(same_hash_other_bytes, "model")
    assert prompt_hash(base, "model") != prompt_hash(other_hash, "model")


def test_vision_on_prompt_changes_the_notice() -> None:
    parsed, _manifests, _paper = _fixture()
    from aivony.review import build_review_request, review_response_schema

    off = build_review_request(
        parsed.paper_id,
        [],
        [],
        [],
        [],
        [],
        policy_module,
        review_response_schema(),
    )
    on = build_review_request(
        parsed.paper_id,
        [],
        [],
        [],
        [],
        [],
        policy_module,
        review_response_schema(),
        vision_enabled=True,
    )

    assert "Vision is disabled" in off.messages[0].content
    assert "Vision is enabled for this run" in on.messages[0].content
    assert "Vision is disabled" not in on.messages[0].content


def test_cli_reports_the_vision_toggle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from typer.testing import CliRunner

    from aivony.cli.main import app

    config = tmp_path / "config.toml"
    config.write_text(
        "\n".join(
            [
                f'data_root = "{(tmp_path / "data").as_posix()}"',
                f'out_root = "{(tmp_path / "out").as_posix()}"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AIVONY_CONFIG", str(config))
    monkeypatch.delenv("AIVONY_MOCK_RESPONSES", raising=False)

    default = CliRunner().invoke(
        app,
        ["review", str(_FIXTURE), "--mock", "--out", str(tmp_path / "run-a")],
    )
    enabled = CliRunner().invoke(
        app,
        ["review", str(_FIXTURE), "--mock", "--vision", "--out", str(tmp_path / "run-b")],
    )
    refused = CliRunner().invoke(
        app,
        [
            "review",
            str(_FIXTURE),
            "--mock",
            "--no-vision",
            "--json",
            "--out",
            str(tmp_path / "run-c"),
        ],
    )

    assert default.exit_code == 0
    assert "vision: disabled" in default.stdout
    assert enabled.exit_code == 0
    assert "vision: enabled" in enabled.stdout
    assert refused.exit_code == 0
    payload = json.loads(refused.stdout)
    assert payload["vision_enabled"] is False
