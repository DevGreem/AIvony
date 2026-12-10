"""Tests for the deterministic policy synthesis pass."""

from __future__ import annotations

import hashlib
from typing import Any, cast

from aivony.inspect import NO_TEMPLATE_ID, apply_checks
from aivony.policy import CONFIDENCE_FALLBACK_PERCENT, POLICY_VERSION
from aivony.review import synthesize
from aivony.types import (
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DerivedValue,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    GapType,
    LocatorKind,
    PageQuality,
    Question,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    SourceKind,
    Span,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)
from aivony.validate import lint

RUN_ID = "run-1"
_SUMMARY = "Every main claim is supported by the visible evidence."


class _Resolver:
    """Minimal resolver so the synthesized record can be linted offline."""

    def __init__(self, spans: list[Span]) -> None:
        self._spans: dict[str, Span] = {span.span_id: span for span in spans}

    def get_span(self, span_id: str) -> Span | None:
        return self._spans.get(span_id)

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        del derived_id
        return None

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        del span_id, file, page
        return False

    def get_policy_version(self, run_id: str) -> str | None:
        del run_id
        return POLICY_VERSION

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        del run_id, paper_id
        return [PageQuality(file="paper.pdf", page=1, chars=1200)]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _span(span_id: str, text: str) -> Span:
    return Span(
        span_id=span_id,
        file="paper.pdf",
        kind=LocatorKind.PAGE_SPAN,
        page=1,
        char_start=0,
        char_end=len(text),
        text=text,
        text_hash=_hash(text),
    )


def _claim(
    claim_id: str,
    claim_type: ClaimType,
    span: Span,
    *,
    main: bool = True,
    central: bool = False,
) -> Claim:
    return Claim(
        id=claim_id,
        text=span.text,
        claim_type=claim_type,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=main,
        is_central=central,
        locator=span.to_locator(),
        span_id=span.span_id,
    )


def _evidence(
    span: Span,
    tier: EvidenceTier,
    *,
    source_kind: SourceKind = SourceKind.TEXT,
    matches: bool | None = True,
) -> EvidenceRef:
    return EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=tier,
        source_kind=source_kind,
        matches_claim=matches,
    )


def _verified(
    evidence: list[EvidenceRef],
    *,
    basis: BasisCode,
    confidence: Confidence,
) -> VerdictRecord:
    return VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=basis,
        basis_refs=[reference.span_id for reference in evidence],
        evidence_confidence=confidence,
        evidence_confidence_rationale="The model states the evidence supports the claim.",
        evidence_refs=evidence,
    )


def _recommendation(
    decision: RecommendationDecision,
    confidence: Confidence,
    *,
    basis_refs: list[str] | None = None,
    percent: int | None = None,
) -> Recommendation:
    return Recommendation(
        decision=decision,
        confidence=confidence,
        confidence_percent=(
            CONFIDENCE_FALLBACK_PERCENT[confidence] if percent is None else percent
        ),
        rationale="The model recommendation follows its review.",
        basis_refs=["C1"] if basis_refs is None else basis_refs,
    )


def _record(
    claims: list[Claim],
    verdicts: list[VerdictRecord],
    *,
    recommendation: Recommendation | None = None,
    gaps: list[ReportingGap] | None = None,
    summary: str = _SUMMARY,
) -> DossierRecord:
    return DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="paper-01",
        title="A synthetic paper",
        summary=summary,
        main_claims=claims,
        evidence_check=[
            ClaimVerdict(claim_id=claim.id, verdict=verdict)
            for claim, verdict in zip(claims, verdicts, strict=True)
        ],
        data_code_check=DataCodeCheck(
            files=["data/measurements.csv"],
            tiers=[EvidenceTier.AUTHOR_DATA],
            execution_status=CheckStatus.EXECUTION_DISABLED,
            outcomes=["Execution is disabled by the run manifest."],
        ),
        reporting_gaps=list(gaps or []),
        recommendation=recommendation
        or _recommendation(RecommendationDecision.ACCEPT, Confidence.HIGH),
        parse_quality=[PageQuality(file="paper.pdf", page=1, chars=1200)],
    )


def _report(record: DossierRecord, resolver: _Resolver) -> list[str]:
    return [finding.rule for finding in lint(record, resolver, RUN_ID).findings]


def _verdict(record: DossierRecord, claim_id: str) -> VerdictRecord:
    return next(entry.verdict for entry in record.evidence_check if entry.claim_id == claim_id)


def _no_template_check(claim_id: str) -> CheckResult:
    """Build a supplementary check that found no matching template."""
    return CheckResult(
        check_id=f"K{claim_id}",
        claim_id=claim_id,
        template_id=NO_TEMPLATE_ID,
        inputs={"reason": "no_matching_data"},
        status=CheckStatus.NO_TEMPLATE,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )


def test_descriptive_basis_fallback_is_recorded_without_a_gap() -> None:
    span = _span("S18", "Table 2 reports the mean score by group.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.NONE,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
    )

    synthesized = synthesize(record)

    verdict = _verdict(synthesized, "C1")
    assert verdict.value is VerdictValue.VERIFIED
    assert verdict.basis_code is BasisCode.INTERNAL_CONSISTENCY
    assert verdict.evidence_confidence is Confidence.MEDIUM
    assert synthesized.reporting_gaps == []
    assert synthesized.summary == record.summary
    assert synthesized.recommendation == record.recommendation
    fallback = cast(dict[str, Any], synthesized.metadata["basis_fallback"])
    assert fallback["claim_ids"] == ["C1"]
    assert fallback["changes"] == [
        {
            "claim_id": "C1",
            "prior_basis": "none",
            "new_basis": "internal_consistency",
        }
    ]
    assert _report(synthesized, _Resolver([span])) == []
    assert synthesize(synthesized) is synthesized


def test_descriptive_basis_is_not_inferred_from_author_data() -> None:
    span = _span("S19", "The workbook reports the mean score by group.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    evidence = _evidence(span, EvidenceTier.AUTHOR_DATA, source_kind=SourceKind.FILE)
    record = _record(
        [claim],
        [
            _verified(
                [evidence],
                basis=BasisCode.NONE,
                confidence=Confidence.HIGH,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.HIGH),
    )

    synthesized = synthesize(record)

    verdict = _verdict(synthesized, "C1")
    assert verdict.value is VerdictValue.VERIFIED
    assert verdict.basis_code is BasisCode.NONE
    assert "basis_fallback" not in synthesized.metadata
    assert synthesize(synthesized) is synthesized


def test_paper_01_like_evidence_survives_supplementary_no_template_checks() -> None:
    """Six descriptive table claims stay Verified; a predictive one stays unassessed.

    Reproduces the paper-01 run: the reviewer marked descriptive claims Verified
    from a paper table with an omitted basis, and the deterministic stage found
    no template for five of them. The existing evidence must be kept, the basis
    inferred, and only the predictive claim without a matrix row downgraded.
    """
    table = _span("S16", "Table 1 reports the outcome by study arm.")
    prediction = _span("S17", "Biomarker X predicts the primary score in the cohort.")
    descriptive = [_claim(f"C{index}", ClaimType.DESCRIPTIVE, table) for index in range(1, 7)]
    predictive = _claim("C7", ClaimType.PREDICTIVE, prediction)
    claims = [*descriptive, predictive]
    verdicts = [
        _verified(
            [_evidence(table, EvidenceTier.PAPER_TABLE)],
            basis=BasisCode.NONE,
            confidence=Confidence.MEDIUM,
        )
        for _ in descriptive
    ]
    verdicts.append(
        _verified(
            [_evidence(prediction, EvidenceTier.PAPER_TABLE)],
            basis=BasisCode.NONE,
            confidence=Confidence.MEDIUM,
        )
    )
    record = _record(claims, verdicts)
    checks = [_no_template_check(f"C{index}") for index in range(2, 7)]
    spans = {table.span_id: table, prediction.span_id: prediction}

    checked = apply_checks(record, checks, spans)
    synthesized = synthesize(checked)

    for claim in descriptive:
        verdict = _verdict(synthesized, claim.id)
        assert verdict.value is VerdictValue.VERIFIED
        assert verdict.basis_code is BasisCode.INTERNAL_CONSISTENCY
    predictive_verdict = _verdict(synthesized, "C7")
    assert predictive_verdict.value is VerdictValue.CANNOT_ASSESS
    assert predictive_verdict.reason_code is VerdictReason.INFERENCE_STANDARD_NOT_MET

    assert [check.status for check in synthesized.data_code_check.checks] == [
        CheckStatus.NO_TEMPLATE
    ] * 5
    assert [check.claim_id for check in synthesized.data_code_check.checks] == [
        "C2",
        "C3",
        "C4",
        "C5",
        "C6",
    ]
    skipped = cast(dict[str, Any], synthesized.metadata["checks"])[
        "not_applied_due_to_existing_evidence"
    ]
    assert skipped["claim_ids"] == ["C2", "C3", "C4", "C5", "C6"]
    assert skipped["check_ids"] == [f"KC{index}" for index in range(2, 7)]

    fallback = cast(dict[str, Any], synthesized.metadata["basis_fallback"])
    assert fallback["claim_ids"] == ["C1", "C2", "C3", "C4", "C5", "C6"]
    assert {item["new_basis"] for item in cast(list[dict[str, str]], fallback["changes"])} == {
        "internal_consistency"
    }

    # The only reporting gap is the predictive claim; no no_evidence gap was
    # created from the supplementary checks.
    assert [gap.basis_refs for gap in synthesized.reporting_gaps] == [["C7", "S17"]]
    assert all(gap.gap_type is not GapType.DOCUMENTED_PROBLEM for gap in synthesized.reporting_gaps)
    assert _report(synthesized, _Resolver([table, prediction])) == []


def test_predictive_paper_table_is_downgraded_with_evidence_and_gap() -> None:
    span = _span("S1", "Biomarker X predicts the primary score in the cohort.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
    )

    synthesized = synthesize(record)

    verdict = _verdict(synthesized, "C1")
    assert verdict.value is VerdictValue.CANNOT_ASSESS
    assert verdict.reason_code is VerdictReason.INFERENCE_STANDARD_NOT_MET
    assert verdict.basis_code is BasisCode.NONE
    assert [reference.span_id for reference in verdict.evidence_refs] == ["S1"]
    assert verdict.evidence_confidence is Confidence.MEDIUM
    assert verdict.evidence_confidence_rationale == (
        "Synthesized: the cited paper_table evidence maps to medium confidence."
    )

    assert len(synthesized.reporting_gaps) == 1
    gap = synthesized.reporting_gaps[0]
    assert gap.id == "GS1"
    assert gap.gap_type is GapType.MISSING_INFORMATION
    assert gap.inference is False
    assert gap.basis_refs == ["C1", "S1"]
    assert not any(character.isdigit() for character in gap.text)

    assert synthesized.summary != record.summary
    assert "cannot be assessed" in synthesized.summary
    assert len(synthesized.summary.split()) <= 150
    assert not any(character.isdigit() for character in synthesized.summary)

    recommendation = synthesized.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.rationale == (
        "Synthesized: one or more main claims could not be assessed under the evidence "
        "matrix; the recommendation follows the policy."
    )
    assert recommendation.basis_refs == ["C1", "GS1"]

    assert synthesized.main_claims == record.main_claims
    assert _report(synthesized, _Resolver([span])) == []


def test_descriptive_paper_table_is_unchanged() -> None:
    span = _span("S2", "The mean score was 12.4 in the intervention group.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
    )

    synthesized = synthesize(record)

    assert synthesized is record
    assert "synthesis" not in synthesized.metadata


def test_verified_without_evidence_becomes_no_evidence() -> None:
    span = _span("S3", "The trial enrolled 120 adults.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    record = _record(
        [claim],
        [_verified([], basis=BasisCode.INTERNAL_CONSISTENCY, confidence=Confidence.HIGH)],
    )

    synthesized = synthesize(record)

    verdict = _verdict(synthesized, "C1")
    assert verdict.value is VerdictValue.CANNOT_ASSESS
    assert verdict.reason_code is VerdictReason.NO_EVIDENCE
    assert verdict.basis_code is BasisCode.NONE
    assert verdict.evidence_refs == []
    assert verdict.evidence_confidence is Confidence.LOW
    assert verdict.evidence_confidence_rationale == (
        "Synthesized: no cited evidence maps to low confidence."
    )
    gap = synthesized.reporting_gaps[0]
    assert gap.basis_refs == ["C1"]
    assert synthesized.recommendation is not None
    assert synthesized.recommendation.decision is RecommendationDecision.MAJOR_REVISION


def test_vision_only_support_becomes_vision_transcription_only() -> None:
    span = _span("S4", "Figure 2 shows a higher response in the treatment arm.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [
                    _evidence(
                        span,
                        EvidenceTier.TRANSCRIPTION,
                        source_kind=SourceKind.VISION_TRANSCRIPTION,
                    )
                ],
                basis=BasisCode.NONE,
                confidence=Confidence.LOW,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
    )

    synthesized = synthesize(record)

    verdict = _verdict(synthesized, "C1")
    assert verdict.value is VerdictValue.CANNOT_ASSESS
    assert verdict.reason_code is VerdictReason.VISION_TRANSCRIPTION_ONLY
    assert [reference.span_id for reference in verdict.evidence_refs] == ["S4"]
    assert verdict.evidence_confidence is Confidence.LOW
    assert synthesized.recommendation is not None
    assert synthesized.recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert _report(synthesized, _Resolver([span])) == []


def test_confidence_is_mapped_and_rationale_rewritten() -> None:
    span = _span("S5", "The reported mean was 4.2 in the control group.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.HIGH,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
    )

    synthesized = synthesize(record)

    verdict = _verdict(synthesized, "C1")
    assert verdict.value is VerdictValue.VERIFIED
    assert verdict.evidence_confidence is Confidence.MEDIUM
    assert verdict.evidence_confidence_rationale == (
        "Synthesized: the cited paper_table evidence maps to medium confidence."
    )
    assert synthesized.reporting_gaps == []
    # A confidence-only change must not touch the recommendation or the summary.
    assert synthesized.summary == record.summary
    assert synthesized.recommendation == record.recommendation

    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["summary_regenerated"] is False
    assert audit["recommendation_recomputed"] is False
    assert "recommendation_confidence" not in audit
    changed = cast(list[dict[str, Any]], audit["changed_claims"])
    assert changed[0]["claim_id"] == "C1"
    assert changed[0]["prior_value"] == "Verified"
    assert changed[0]["new_value"] == "Verified"
    assert changed[0]["prior_confidence"] == "high"
    assert changed[0]["new_confidence"] == "medium"
    assert changed[0]["reason"] == "confidence_recomputed"

    assert _report(synthesized, _Resolver([span])) == []


def test_accept_is_recomputed_to_major_revision() -> None:
    span = _span("S6", "Biomarker X predicts response to the treatment.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.HIGH),
    )

    synthesized = synthesize(record)

    assert synthesized.recommendation is not None
    assert synthesized.recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert synthesized.recommendation.confidence is Confidence.MEDIUM
    assert synthesized.recommendation.confidence_percent == 69


def test_reviewer_percent_above_the_cap_is_capped_and_recorded() -> None:
    span = _span("S20", "Biomarker X predicts response to the treatment.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
        recommendation=_recommendation(
            RecommendationDecision.ACCEPT,
            Confidence.HIGH,
            percent=90,
        ),
    )

    synthesized = synthesize(record)

    recommendation = synthesized.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 69
    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["recommendation_confidence"] == {
        "prior_percent": 90,
        "new_percent": 69,
        "cap": 69,
    }


def test_reviewer_percent_below_the_cap_is_preserved() -> None:
    span = _span("S21", "Biomarker X predicts response to the treatment.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
        recommendation=_recommendation(
            RecommendationDecision.ACCEPT,
            Confidence.MEDIUM,
            percent=55,
        ),
    )

    synthesized = synthesize(record)

    recommendation = synthesized.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 55
    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert "recommendation_confidence" not in audit


def test_metadata_records_the_policy_changes() -> None:
    span = _span("S7", "Biomarker X predicts the primary score in the cohort.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
    )

    synthesized = synthesize(record)

    assert synthesized.metadata["synthesis"] == {
        "policy_version": POLICY_VERSION,
        "changed_claims": [
            {
                "claim_id": "C1",
                "prior_value": "Verified",
                "new_value": "Cannot be assessed",
                "prior_confidence": "high",
                "new_confidence": "medium",
                "reason": "inference_standard_not_met",
            }
        ],
        "summary_regenerated": True,
        "recommendation_recomputed": True,
        "questions_added": ["GS1"],
        "recommendation_confidence": {
            "prior_percent": 85,
            "new_percent": 69,
            "cap": 69,
        },
    }
    assert synthesized.recommendation is not None
    assert synthesized.recommendation.confidence_percent == 69
    assert synthesized.recommendation.confidence is Confidence.MEDIUM


def test_second_pass_is_a_no_op() -> None:
    span = _span("S8", "Biomarker X predicts the primary score in the cohort.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
    )

    first = synthesize(record)
    second = synthesize(first)

    assert second is first
    assert len(second.reporting_gaps) == 1
    assert second.reporting_gaps[0].id == "GS1"
    assert second.metadata["synthesis"] == first.metadata["synthesis"]


def test_gap_ids_avoid_existing_gaps() -> None:
    span = _span("S9", "Biomarker X predicts the primary score in the cohort.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    existing = ReportingGap(
        id="GS1",
        gap_type=GapType.MISSING_INFORMATION,
        text="The model already recorded a missing item.",
        basis_refs=["C1"],
    )
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
        gaps=[existing],
    )

    synthesized = synthesize(record)

    gap_ids = [gap.id for gap in synthesized.reporting_gaps]
    assert gap_ids == ["GS1", "GS2"]
    assert synthesize(synthesized).reporting_gaps == synthesized.reporting_gaps


def test_contradicted_verdict_is_left_alone() -> None:
    span = _span("S10", "The treatment lowered the primary score in the trial.")
    claim = _claim("C1", ClaimType.CAUSAL, span, central=True)
    verdict = VerdictRecord(
        value=VerdictValue.CONTRADICTED,
        reason_code=VerdictReason.EVIDENCE_CONFLICTS,
        basis_code=BasisCode.RANDOMIZED,
        basis_refs=["S10"],
        evidence_confidence=Confidence.HIGH,
        evidence_confidence_rationale="The cited table conflicts with the claim.",
        evidence_refs=[_evidence(span, EvidenceTier.AUTHOR_DATA, matches=False)],
    )
    record = _record(
        [claim],
        [verdict],
        recommendation=_recommendation(
            RecommendationDecision.REJECT,
            Confidence.LOW,
            basis_refs=["S10"],
        ),
    )

    assert synthesize(record) is record


def test_non_main_gap_recomputes_an_accept_recommendation() -> None:
    support = _span("S11", "The mean score was 12.4 in the intervention group.")
    other = _span("S12", "Biomarker X predicts the primary score in the cohort.")
    main = _claim("C1", ClaimType.DESCRIPTIVE, support, central=True)
    secondary = _claim("C2", ClaimType.PREDICTIVE, other, main=False)
    record = _record(
        [main, secondary],
        [
            _verified(
                [_evidence(support, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            ),
            _verified(
                [_evidence(other, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            ),
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
    )

    synthesized = synthesize(record)

    assert synthesized.summary == record.summary
    assert len(synthesized.reporting_gaps) == 1
    assert synthesized.reporting_gaps[0].basis_refs == ["C2", "S12"]
    assert synthesized.recommendation is not None
    assert synthesized.recommendation.decision is RecommendationDecision.MINOR_REVISION
    assert synthesized.recommendation.basis_refs == ["GS1"]
    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["summary_regenerated"] is False
    assert audit["recommendation_recomputed"] is True
    assert _report(synthesized, _Resolver([support, other])) == []


def test_synthesis_keeps_other_metadata() -> None:
    span = _span("S13", "Biomarker X predicts the primary score in the cohort.")
    claim = _claim("C1", ClaimType.PREDICTIVE, span, central=True)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.OUT_OF_SAMPLE,
                confidence=Confidence.HIGH,
            )
        ],
    ).model_copy(update={"metadata": {"prompt_version": "1", "vision_enabled": False}})

    synthesized = synthesize(record)

    assert synthesized.metadata["prompt_version"] == "1"
    assert synthesized.metadata["vision_enabled"] is False
    assert "synthesis" in synthesized.metadata


def test_missing_information_gap_adds_an_author_question() -> None:
    span = _span("S14", "The paper reports an association between the score and diabetes.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    gap = ReportingGap(
        id="G1",
        gap_type=GapType.MISSING_INFORMATION,
        text="The paper does not report held-out validation of the prediction.",
        basis_refs=["C1", "S14"],
        inference=False,
    )
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=_recommendation(
            RecommendationDecision.MINOR_REVISION,
            Confidence.MEDIUM,
            basis_refs=["G1"],
        ),
        gaps=[gap],
    )

    synthesized = synthesize(record)

    assert len(synthesized.questions) == 1
    question = synthesized.questions[0]
    assert question.basis_refs == ["G1", "C1", "S14"]
    assert question.inference is False
    assert "reporting gap G1" in question.text
    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["questions_added"] == ["G1"]
    assert audit["changed_claims"] == []
    assert _report(synthesized, _Resolver([span])) == []
    assert synthesize(synthesized) is synthesized


def test_existing_question_for_a_gap_is_not_duplicated() -> None:
    span = _span("S15", "The paper reports an association between the score and diabetes.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span, central=True)
    gap = ReportingGap(
        id="G1",
        gap_type=GapType.MISSING_INFORMATION,
        text="The paper does not report held-out validation of the prediction.",
        basis_refs=["C1", "S15"],
        inference=False,
    )
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=_recommendation(
            RecommendationDecision.MINOR_REVISION,
            Confidence.MEDIUM,
            basis_refs=["G1"],
        ),
        gaps=[gap],
    ).model_copy(
        update={
            "questions": [
                Question(
                    text="Can the authors provide held-out validation?",
                    basis_refs=["G1", "C1"],
                    inference=False,
                )
            ]
        }
    )

    assert synthesize(record) is record


def test_policy_fallback_is_recomputed_even_without_other_changes() -> None:
    span = _span("S16", "The paper reports an association between the score and diabetes.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span)
    gap = ReportingGap(
        id="G1",
        gap_type=GapType.MISSING_INFORMATION,
        text="The paper does not report the statistical test.",
        basis_refs=["C1"],
        inference=False,
    )
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
        gaps=[gap],
    ).model_copy(update={"metadata": {"recommendation_source": "policy_fallback"}})

    synthesized = synthesize(record)

    recommendation = synthesized.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.MINOR_REVISION
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 55
    assert recommendation.basis_refs == ["C1"]
    assert recommendation.rationale == (
        "The reviewer response omitted a recommendation; the review policy computed this "
        "decision from the recorded verdicts and gaps."
    )
    assert synthesized.metadata["recommendation_source"] == "policy_fallback"
    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["recommendation_recomputed"] is False
    assert "recommendation_confidence" not in audit
    assert _report(synthesized, _Resolver([span])) == []


def test_policy_fallback_recomputes_after_a_non_ok_check() -> None:
    span = _span("S17", "The reported mean score is close to the recorded value.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span)
    record = _record(
        [claim],
        [
            # No cited evidence: the non-ok check still downgrades this verdict.
            _verified([], basis=BasisCode.INTERNAL_CONSISTENCY, confidence=Confidence.LOW)
        ],
        recommendation=_recommendation(RecommendationDecision.ACCEPT, Confidence.MEDIUM),
    ).model_copy(update={"metadata": {"recommendation_source": "policy_fallback"}})
    check = CheckResult(
        check_id="K1",
        claim_id="C1",
        template_id=NO_TEMPLATE_ID,
        inputs={"reason": "no matching template"},
        status=CheckStatus.NO_TEMPLATE,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )

    checked = apply_checks(record, [check], {span.span_id: span})
    synthesized = synthesize(checked)

    recommendation = synthesized.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 55
    assert recommendation.basis_refs == ["C1"]
    assert synthesized.metadata["recommendation_source"] == "policy_fallback"
    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["recommendation_recomputed"] is False
    assert _report(synthesized, _Resolver([span])) == []


def test_policy_fallback_second_pass_is_a_no_op_and_keeps_metadata() -> None:
    span = _span("S22", "The paper reports an association between the score and diabetes.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span)
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=_recommendation(
            RecommendationDecision.ACCEPT,
            Confidence.LOW,
            percent=20,
        ),
    ).model_copy(update={"metadata": {"recommendation_source": "policy_fallback"}})

    first = synthesize(record)
    second = synthesize(first)

    assert second is first
    audit = first.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert audit["recommendation_confidence"] == {
        "prior_percent": 20,
        "new_percent": 55,
        "cap": 69,
    }
    assert second.metadata["synthesis"] == audit
    recommendation = second.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.ACCEPT
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 55


def test_policy_fallback_without_a_prior_percent_records_no_cap() -> None:
    span = _span("S23", "The paper reports an association between the score and diabetes.")
    claim = _claim("C1", ClaimType.DESCRIPTIVE, span)
    prior = _recommendation(RecommendationDecision.ACCEPT, Confidence.HIGH).model_copy(
        update={"confidence_percent": None}
    )
    record = _record(
        [claim],
        [
            _verified(
                [_evidence(span, EvidenceTier.PAPER_TABLE)],
                basis=BasisCode.INTERNAL_CONSISTENCY,
                confidence=Confidence.MEDIUM,
            )
        ],
        recommendation=prior,
    ).model_copy(update={"metadata": {"recommendation_source": "policy_fallback"}})

    synthesized = synthesize(record)

    audit = synthesized.metadata["synthesis"]
    assert isinstance(audit, dict)
    assert "recommendation_confidence" not in audit
    recommendation = synthesized.recommendation
    assert recommendation is not None
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 55
