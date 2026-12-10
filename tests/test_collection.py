"""Collection-summary derivation, validation, and service integration."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest

from aivony.ingest import PaperFolder
from aivony.llm import LLMCall, LLMClient, LLMError, LLMRequest, LLMResponse
from aivony.policy import POLICY_VERSION
from aivony.review import PROMPT_VERSION
from aivony.review.summary import (
    SummaryResponseError,
    apply_summary_response,
    derive_collection_summary,
)
from aivony.service import ReviewService
from aivony.types import (
    SCHEMA_VERSION,
    AppConfig,
    BasisCode,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    CollectionSummaryRecord,
    Confidence,
    DataCodeCheck,
    DossierRecord,
    EvidenceTier,
    FileRecord,
    GapType,
    Locator,
    LocatorKind,
    PageSpan,
    PaperStatus,
    ProviderConfig,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    Role,
    RoleConfig,
    RunManifest,
    Span,
    SummaryAssertion,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
    locator_stable_str,
)
from aivony.validate.rules import validate_collection_summary

_FIXTURE: Final[Path] = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"


class _CollectionFixture:
    """A minimal cross-paper resolver over claims, spans, and quarantine rows."""

    def __init__(
        self,
        claims: dict[tuple[str, str], Claim],
        spans: dict[str, list[Span]],
        *,
        quarantine_spans: set[tuple[str, str]] | None = None,
        quarantine_pages: set[tuple[str, str, int]] | None = None,
    ) -> None:
        self._claims: dict[tuple[str, str], Claim] = claims
        self._spans: dict[str, list[Span]] = spans
        self._quarantine_spans: set[tuple[str, str]] = quarantine_spans or set()
        self._quarantine_pages: set[tuple[str, str, int]] = quarantine_pages or set()
        self._papers: set[str] = set(spans) | {paper for paper, _ in claims}

    def has_paper(self, paper_id: str) -> bool:
        return paper_id in self._papers

    def get_claim(self, paper_id: str, claim_id: str) -> Claim | None:
        return self._claims.get((paper_id, claim_id))

    def resolve_locator(self, paper_id: str, locator: Locator) -> Span | None:
        for span in self._spans.get(paper_id, []):
            stored = span.to_locator()
            if locator_stable_str(stored) == locator_stable_str(locator):
                return span
        return None

    def is_quarantined(
        self,
        paper_id: str,
        *,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        if span_id is not None and (paper_id, span_id) in self._quarantine_spans:
            return True
        return (
            file is not None
            and page is not None
            and (
                paper_id,
                file,
                page,
            )
            in self._quarantine_pages
        )


def _manifest(input_hashes: dict[str, str] | None = None) -> RunManifest:
    """Build a minimal run manifest for pure derivation tests."""
    return RunManifest(
        run_id="run",
        schema_version=SCHEMA_VERSION,
        pipeline_version="test",
        policy_version=POLICY_VERSION,
        prompt_version=PROMPT_VERSION,
        git_commit="unknown",
        config_hash="0" * 64,
        input_hashes={} if input_hashes is None else input_hashes,
        started_at="2025-01-01T00:00:00+00:00",
    )


def _locator(page: int = 1) -> PageSpan:
    return PageSpan(file="paper.pdf", page=page, char_start=0, char_end=10)


def _span(text: str, *, page: int = 1) -> Span:
    import hashlib

    return Span(
        span_id="S1",
        file="paper.pdf",
        kind=LocatorKind.PAGE_SPAN,
        page=page,
        char_start=0,
        char_end=10,
        text=text,
        text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def _dossier(
    paper_id: str,
    *,
    text: str = "The treatment reduces risk.",
    verdict: VerdictValue = VerdictValue.VERIFIED,
    claim_id: str = "C1",
    claim_type: ClaimType | None = ClaimType.DESCRIPTIVE,
    locator: PageSpan | None = None,
    recommendation: RecommendationDecision | None = RecommendationDecision.ACCEPT,
    gap_text: str | None = None,
    gap_refs: list[str] | None = None,
) -> DossierRecord:
    """Build a structured dossier without running the pipeline."""
    source = locator or _locator()
    claim = Claim(
        id=claim_id,
        text=text,
        claim_type=claim_type,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        locator=source,
        span_id="S1",
    )
    verdict_record = VerdictRecord(
        value=verdict,
        reason_code=(
            VerdictReason.EVIDENCE_SUPPORTS
            if verdict is VerdictValue.VERIFIED
            else VerdictReason.EVIDENCE_CONFLICTS
        ),
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=["C1"],
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="The stored span supports the structured decision.",
        evidence_refs=[],
    )
    gaps: list[ReportingGap] = []
    if gap_text is not None:
        gaps.append(
            ReportingGap(
                id="G1",
                gap_type=GapType.MISSING_INFORMATION,
                text=gap_text,
                basis_refs=["C1"] if gap_refs is None else gap_refs,
            )
        )
    return DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id=paper_id,
        title=f"Paper {paper_id}",
        summary=f"Summary of {paper_id}.",
        main_claims=[claim],
        evidence_check=[ClaimVerdict(claim_id="C1", verdict=verdict_record)],
        data_code_check=DataCodeCheck(outcomes=["review only"]),
        reporting_gaps=gaps,
        recommendation=(
            None
            if recommendation is None
            else Recommendation(
                decision=recommendation,
                confidence=Confidence.MEDIUM,
                confidence_percent=55,
                rationale="Structured recommendation.",
                basis_refs=["C1"],
            )
        ),
    )


def _paper(paper_id: str, files: list[FileRecord] | None = None) -> PaperFolder:
    return PaperFolder(
        paper_id=paper_id,
        path=Path("/tmp") / paper_id,
        files=[] if files is None else files,
    )


def _data_file(path: str, digest: str) -> FileRecord:
    return FileRecord(
        path=path,
        name=Path(path).name,
        sha256=digest,
        label="data",
        tier=EvidenceTier.AUTHOR_DATA,
        visible=True,
    )


def _fixture_resolver(dossiers: list[DossierRecord]) -> _CollectionFixture:
    claims: dict[tuple[str, str], Claim] = {}
    spans: dict[str, list[Span]] = {}
    for dossier in dossiers:
        page = (
            dossier.main_claims[0].locator.page
            if dossier.main_claims and isinstance(dossier.main_claims[0].locator, PageSpan)
            else 1
        )
        spans[dossier.paper_id] = [_span(claim.text, page=page) for claim in dossier.main_claims]
        for claim in dossier.main_claims:
            claims[(dossier.paper_id, claim.id)] = claim
    return _CollectionFixture(claims, spans)


def test_derive_conflicts_from_opposite_verdicts() -> None:
    dossiers = [
        _dossier("p1", verdict=VerdictValue.VERIFIED, locator=_locator(1)),
        _dossier("p2", verdict=VerdictValue.CONTRADICTED, locator=_locator(2)),
    ]

    derivation = derive_collection_summary(
        dossiers,
        [_paper("p1"), _paper("p2")],
        _manifest(),
    )

    assert len(derivation.record.conflicts) == 1
    assertion = derivation.record.conflicts[0]
    assert assertion.paper_refs == ["p1", "p2"]
    assert assertion.claim_refs == ["p1:C1", "p2:C1"]
    assert len(assertion.locators) == 2
    assert assertion.inference is False


def test_derive_shared_data_from_equal_hashes() -> None:
    dossiers = [_dossier("p1"), _dossier("p2")]
    papers = [
        _paper("p1", [_data_file("data/measurements.csv", "abc123")]),
        _paper("p2", [_data_file("data/measurements.csv", "abc123")]),
    ]
    manifest = _manifest(
        {
            "p1/data/measurements.csv": "abc123",
            "p2/data/measurements.csv": "abc123",
        }
    )

    derivation = derive_collection_summary(dossiers, papers, manifest)

    assert len(derivation.record.shared_data) == 1
    assertion = derivation.record.shared_data[0]
    assert assertion.paper_refs == ["p1", "p2"]
    assert assertion.inference is True
    assert "measurements.csv" in assertion.text
    assert "abc123" in assertion.text


def test_derive_further_evidence_from_missing_information_gaps() -> None:
    dossiers = [
        _dossier("p1", gap_text="The sample size is missing.", locator=_locator(1)),
        _dossier("p2", gap_text="The sample size is missing.", locator=_locator(2)),
    ]

    derivation = derive_collection_summary(
        dossiers,
        [_paper("p1"), _paper("p2")],
        _manifest(),
    )

    assert len(derivation.record.further_evidence) == 1
    assertion = derivation.record.further_evidence[0]
    assert assertion.paper_refs == ["p1", "p2"]
    assert assertion.claim_refs == ["p1:C1", "p2:C1"]
    assert len(assertion.locators) == 2
    assert assertion.inference is False


def test_fewer_than_two_dossiers_is_not_assessed() -> None:
    derivation = derive_collection_summary(
        [_dossier("p1")],
        [_paper("p1")],
        _manifest(),
    )

    assert derivation.record == CollectionSummaryRecord()
    assert "cannot be assessed" in derivation.synthesis


def test_collection_validation_accepts_a_located_assertion() -> None:
    dossiers = [
        _dossier("p1", verdict=VerdictValue.VERIFIED, locator=_locator(1)),
        _dossier("p2", verdict=VerdictValue.CONTRADICTED, locator=_locator(2)),
    ]
    derivation = derive_collection_summary(
        dossiers,
        [_paper("p1"), _paper("p2")],
        _manifest(),
    )

    report = validate_collection_summary(
        derivation.record,
        _fixture_resolver(dossiers),
    )

    assert report.ok, report.findings


def test_collection_validation_rejects_a_missing_locator() -> None:
    record = CollectionSummaryRecord(
        conflicts=[
            SummaryAssertion(
                text="A conflict without a locator.",
                paper_refs=["p1"],
                claim_refs=["p1:C1"],
            )
        ]
    )

    report = validate_collection_summary(record, _fixture_resolver([_dossier("p1")]))

    assert not report.ok
    assert any(finding.rule == "collection_summary" for finding in report.findings)


def test_collection_validation_rejects_unknown_papers_and_quarantine() -> None:
    dossiers = [_dossier("p1")]
    resolver = _CollectionFixture(
        {("p1", "C1"): dossiers[0].main_claims[0]},
        {"p1": [_span(dossiers[0].main_claims[0].text)]},
        quarantine_spans={("p1", "S1")},
    )
    record = CollectionSummaryRecord(
        conflicts=[
            SummaryAssertion(
                text="A conflict from an unknown paper.",
                paper_refs=["missing"],
                claim_refs=["missing:C1"],
                inference=True,
                inference_reason="Checking the unknown-paper rule.",
            )
        ],
        further_evidence=[
            SummaryAssertion(
                text="A quarantined citation.",
                paper_refs=["p1"],
                claim_refs=["p1:C1"],
                locators=[_locator()],
            )
        ],
    )

    report = validate_collection_summary(record, resolver)

    assert not report.ok
    rules = {finding.rule for finding in report.findings}
    assert "collection_summary" in rules
    assert "quarantine" in rules


def test_collection_validation_requires_an_inference_reason() -> None:
    record = CollectionSummaryRecord(
        shared_data=[
            SummaryAssertion(
                text="An inference without a reason.",
                paper_refs=["p1"],
                inference=True,
            )
        ]
    )

    report = validate_collection_summary(record, _fixture_resolver([_dossier("p1")]))

    assert not report.ok
    assert any("inference_reason" in finding.message for finding in report.findings)


def test_collection_validation_accepts_an_inference_with_a_reason() -> None:
    record = CollectionSummaryRecord(
        shared_data=[
            SummaryAssertion(
                text="Both papers share an input by content hash.",
                paper_refs=["p1", "p2"],
                inference=True,
                inference_reason="The shared file has no single document locator.",
            )
        ]
    )

    report = validate_collection_summary(
        record,
        _fixture_resolver([_dossier("p1"), _dossier("p2")]),
    )

    assert report.ok, report.findings


def test_summarizer_response_can_rewrite_prose_but_not_assertions() -> None:
    record = CollectionSummaryRecord(
        shared_data=[
            SummaryAssertion(
                text="Deterministic shared-data prose.",
                paper_refs=["p1", "p2"],
                inference=True,
                inference_reason="Content hash.",
            )
        ]
    )
    good = _response(
        {
            "conflicts": [],
            "shared_data": ["Model shared-data prose."],
            "further_evidence": [],
            "synthesis": "Model synthesis.",
        }
    )
    bad = _response(
        {
            "conflicts": ["An invented extra assertion."],
            "shared_data": ["Model shared-data prose."],
            "further_evidence": [],
            "synthesis": "",
        }
    )

    rewritten, synthesis = apply_summary_response(record, good)

    assert rewritten.shared_data[0].text == "Model shared-data prose."
    assert rewritten.shared_data[0].paper_refs == ["p1", "p2"]
    assert synthesis == "Model synthesis."
    with pytest.raises(SummaryResponseError) as raised:
        _ = apply_summary_response(record, bad)
    assert raised.value.reason == "assertion_count_mismatch"


class _SummarizerLLM:
    """Delegate paper calls and answer the summarizer role deterministically."""

    def __init__(
        self,
        delegate: LLMClient,
        *,
        payload: dict[str, Any] | None = None,
        fail: bool = False,
    ) -> None:
        self._delegate: LLMClient = delegate
        self._payload: dict[str, Any] | None = payload
        self._fail: bool = fail

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        if role is not Role.SUMMARIZER:
            return self._delegate.complete(role, request)
        if self._fail:
            raise LLMError("model_unavailable", "simulated summarizer failure")
        payload = {} if self._payload is None else self._payload
        return _response(payload, request=request)


class _FailingSummarizer:
    """Delegate paper calls but fail the summarizer role."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        if role is Role.SUMMARIZER:
            raise LLMError("model_unavailable", "simulated summarizer failure")
        return self._delegate.complete(role, request)


class _FailingPapers:
    """Fail every paper role before any dossier is produced."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        del role, request
        raise LLMError("model_unavailable", "simulated provider failure")


def _response(
    payload: dict[str, Any],
    *,
    request: LLMRequest | None = None,
) -> LLMResponse:
    call = LLMCall(
        call_id="summary-call",
        run_id=None if request is None else request.run_id,
        paper_id=None if request is None else request.paper_id,
        role=Role.SUMMARIZER,
        provider_id="test",
        configured_model="summary-model",
        provider_model_version="summary-model",
        prompt_hash="summary-prompt-hash",
        finish_reason="stop",
        latency_ms=1,
        created_at=datetime.now(UTC).isoformat(),
    )
    return LLMResponse(
        text=json.dumps(payload, sort_keys=True),
        data=payload,
        finish_reason="stop",
        provider_model_version="summary-model",
        latency_ms=1,
        call=call,
    )


def _summarizer_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env="AIVONY_SUMMARY_TEST_KEY",
                supports_json=True,
                max_context=8192,
            )
        ],
        roles={
            Role.SUMMARIZER: RoleConfig(provider_id="local", model="summary-model"),
        },
        data_root=str(tmp_path / "data"),
    )


def _two_paper_collection(tmp_path: Path) -> Path:
    collection = tmp_path / "collection"
    for name in ("alpha", "beta"):
        _ = shutil.copytree(_FIXTURE, collection / name)
    return collection


def test_service_publishes_a_not_assessed_summary_for_one_paper(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=out,
        llm=fixture_llm,
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert set(result.artifacts) == {"index", "collection_summary", "run_log"}
    summary = (out / "collection_summary.md").read_text(encoding="utf-8")
    assert "**Status:** not_assessed" in summary
    assert "fewer_than_two_dossiers" in summary
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["summary"]["status"] == "not_assessed"
    assert run_log["summary"]["summarizer"]["status"] == "not_called"


def test_service_uses_the_deterministic_fallback_when_the_summarizer_fails(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _two_paper_collection(tmp_path)
    out = tmp_path / "run"

    result = ReviewService(
        _summarizer_config(tmp_path),
        out=out,
        llm=_FailingSummarizer(fixture_llm),
    ).start(collection)

    assert result.exit_code == 0
    summary = (out / "collection_summary.md").read_text(encoding="utf-8")
    assert "deterministic_fallback" in summary
    assert "model_unavailable" in summary
    assert "share a data or code input" in summary
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["summary"]["status"] == "ok"
    assert run_log["summary"]["summarizer"]["status"] == "deterministic_fallback"
    assert run_log["summary"]["summarizer"]["reason"] == "model_unavailable"


def test_service_uses_valid_model_prose_for_the_summary(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _two_paper_collection(tmp_path)
    out = tmp_path / "run"
    client = _SummarizerLLM(
        fixture_llm,
        payload={
            "conflicts": [],
            "shared_data": ["Both papers share the measurements workbook."],
            "further_evidence": [],
            "synthesis": "The shared workbook is the only cross-paper link.",
        },
    )

    result = ReviewService(
        _summarizer_config(tmp_path),
        out=out,
        llm=client,
    ).start(collection)

    assert result.exit_code == 0
    summary = (out / "collection_summary.md").read_text(encoding="utf-8")
    assert "Both papers share the measurements workbook." in summary
    assert "The shared workbook is the only cross-paper link." in summary
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["summary"]["summarizer"]["status"] == "model"
    assert run_log["totals"]["papers"] == 2


def test_service_publishes_all_artifacts_when_every_paper_fails(
    tmp_path: Path,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=out,
        llm=_FailingPapers(),
    ).start(_FIXTURE)

    assert result.exit_code == 3
    assert set(result.artifacts) == {"index", "collection_summary", "run_log"}
    assert (out / "index.md").is_file()
    assert (out / "collection_summary.md").is_file()
    assert (out / "run_log.json").is_file()
    index = (out / "index.md").read_text(encoding="utf-8")
    assert "mini_paper" in index
    assert "failed" in index
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["totals"]["papers"] == 1
    assert run_log["totals"]["failed"] == 1
    assert run_log["papers"][0]["status"] == PaperStatus.FAILED.value


def test_service_uses_the_fallback_when_no_summarizer_role_is_configured(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _two_paper_collection(tmp_path)
    out = tmp_path / "run"

    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=out,
        llm=fixture_llm,
    ).start(collection)

    assert result.exit_code == 0
    summary = (out / "collection_summary.md").read_text(encoding="utf-8")
    assert "**Status:** ok" in summary
    assert "deterministic_fallback (role_not_configured)" in summary
    assert "share a data or code input" in summary
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["summary"]["status"] == "ok"
    assert run_log["summary"]["summarizer"] == {
        "status": "deterministic_fallback",
        "reason": "role_not_configured",
    }
