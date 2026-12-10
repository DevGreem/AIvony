"""Tests for every linter rule, deterministic repair, and validation output."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path

from aivony.inspect import EXECUTION_TEMPLATE_ID
from aivony.policy import CONFIDENCE_FALLBACK_PERCENT, POLICY_VERSION, evidence_confidence
from aivony.types import (
    BasisCode,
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
    GapType,
    IsolationTier,
    LocatorKind,
    PageQuality,
    PaperStatus,
    Question,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    SourceKind,
    Span,
    TypeDispute,
    ValidationReport,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)
from aivony.validate import lint, repair, write_validation

RUN_ID = "run-1"


class FakeResolver:
    """In-memory span resolver with quarantine, policy, and parse quality."""

    def __init__(
        self,
        spans: list[Span] | None = None,
        *,
        derived: Mapping[str, DerivedValue] | None = None,
        policy_version: str | None = POLICY_VERSION,
        parse_quality: list[PageQuality] | None = None,
        quarantined_span_ids: set[str] | None = None,
        quarantined_files: set[str] | None = None,
        quarantined_pages: set[tuple[str, int]] | None = None,
    ) -> None:
        self._spans: dict[str, Span] = {span.span_id: span for span in spans or []}
        self._derived: dict[str, DerivedValue] = dict(derived or {})
        self._policy_version: str | None = policy_version
        self._parse_quality: list[PageQuality] = list(parse_quality or [])
        self._quarantined_spans: set[str] = set(quarantined_span_ids or set())
        self._quarantined_files: set[str] = set(quarantined_files or set())
        self._quarantined_pages: set[tuple[str, int]] = set(quarantined_pages or set())

    def get_span(self, span_id: str) -> Span | None:
        return self._spans.get(span_id)

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        return self._derived.get(derived_id)

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        if span_id is not None and span_id in self._quarantined_spans:
            return True
        if file is not None:
            if file in self._quarantined_files:
                return True
            if page is not None and (file, page) in self._quarantined_pages:
                return True
        return False

    def get_policy_version(self, run_id: str) -> str | None:
        del run_id
        return self._policy_version

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        del run_id, paper_id
        return list(self._parse_quality)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _span(
    span_id: str,
    text: str,
    *,
    page: int = 1,
    visible: bool = True,
) -> Span:
    return Span(
        span_id=span_id,
        file="paper.pdf",
        kind=LocatorKind.PAGE_SPAN,
        page=page,
        char_start=0,
        char_end=len(text),
        text=text,
        text_hash=_hash(text),
        visible=visible,
    )


def _evidence(
    span: Span,
    tier: EvidenceTier,
    *,
    matches: bool | None = True,
    source_kind: SourceKind = SourceKind.TEXT,
) -> EvidenceRef:
    return EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=tier,
        source_kind=source_kind,
        matches_claim=matches,
    )


def _claim(
    claim_id: str,
    text: str,
    claim_type: ClaimType,
    *,
    span: Span,
    main: bool = True,
    central: bool = False,
    source: ClaimTypeSource = ClaimTypeSource.TRIGGER,
    status: ClaimStatus = ClaimStatus.OK,
    dispute: TypeDispute | None = None,
) -> Claim:
    return Claim(
        id=claim_id,
        text=text,
        claim_type=claim_type,
        claim_type_source=source,
        type_dispute=dispute,
        is_main=main,
        is_central=central,
        status=status,
        locator=span.to_locator(),
        span_id=span.span_id,
    )


def _verified(
    span: Span,
    tier: EvidenceTier,
    basis: BasisCode,
    *,
    confidence: Confidence | None = None,
    source_kind: SourceKind = SourceKind.TEXT,
) -> VerdictRecord:
    return VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=basis,
        basis_refs=[span.span_id],
        evidence_confidence=confidence or evidence_confidence(tier),
        evidence_confidence_rationale="The cited evidence supports the claim.",
        evidence_refs=[_evidence(span, tier, source_kind=source_kind)],
    )


def _contradicted(
    span: Span,
    tier: EvidenceTier,
    basis: BasisCode,
    *,
    confidence: Confidence | None = None,
) -> VerdictRecord:
    return VerdictRecord(
        value=VerdictValue.CONTRADICTED,
        reason_code=VerdictReason.EVIDENCE_CONFLICTS,
        basis_code=basis,
        basis_refs=[span.span_id],
        evidence_confidence=confidence or evidence_confidence(tier),
        evidence_confidence_rationale="The cited evidence conflicts with the claim.",
        evidence_refs=[_evidence(span, tier, matches=False)],
    )


def _recommendation(
    decision: RecommendationDecision,
    confidence: Confidence,
    *,
    percent: int | None = None,
) -> Recommendation:
    return Recommendation(
        decision=decision,
        confidence=confidence,
        confidence_percent=(
            CONFIDENCE_FALLBACK_PERCENT[confidence] if percent is None else percent
        ),
        rationale="The recommendation follows the policy.",
        basis_refs=["C1", "G1"],
    )


def _base_spans() -> tuple[Span, Span]:
    return (
        _span("S1", "The trial reports a 12 percent reduction in the primary outcome."),
        _span("S2", "Table 1 lists the baseline characteristics of both groups."),
    )


def _clean_record() -> DossierRecord:
    s1, s2 = _base_spans()
    c1 = _claim(
        "C1",
        "a 12 percent reduction in the primary outcome",
        ClaimType.CAUSAL,
        span=s1,
        central=True,
    )
    c2 = _claim(
        "C2",
        "Table 1 lists the baseline characteristics of both groups.",
        ClaimType.DESCRIPTIVE,
        span=s2,
    )
    return DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="mini_paper",
        title="A synthetic trial",
        summary="The paper reports {{span:S2}} and evaluates the intervention.",
        main_claims=[c1, c2],
        evidence_check=[
            ClaimVerdict(
                claim_id="C1",
                verdict=_verified(s1, EvidenceTier.AUTHOR_DATA, BasisCode.RANDOMIZED),
            ),
            ClaimVerdict(
                claim_id="C2",
                verdict=_verified(s2, EvidenceTier.PAPER_TABLE, BasisCode.INTERNAL_CONSISTENCY),
            ),
        ],
        data_code_check=DataCodeCheck(
            files=["data/measurements.csv"],
            tiers=[EvidenceTier.AUTHOR_DATA],
            execution_status=CheckStatus.EXECUTION_DISABLED,
            outcomes=["Execution is disabled by policy."],
        ),
        reporting_gaps=[
            ReportingGap(
                id="G1",
                gap_type=GapType.MISSING_INFORMATION,
                text="The sampling frame is not described.",
                basis_refs=["S2"],
            )
        ],
        questions=[Question(text="How were participants sampled?", basis_refs=["S2"])],
        recommendation=_recommendation(RecommendationDecision.MINOR_REVISION, Confidence.HIGH),
        parse_quality=[
            PageQuality(file="paper.pdf", page=1, chars=1200),
            PageQuality(file="paper.pdf", page=2, chars=800),
        ],
    )


def _clean_resolver(*, spans: list[Span] | None = None) -> FakeResolver:
    default_spans = list(_base_spans())
    return FakeResolver(
        spans=spans if spans is not None else default_spans,
        policy_version=POLICY_VERSION,
        parse_quality=[
            PageQuality(file="paper.pdf", page=1, chars=1200),
            PageQuality(file="paper.pdf", page=2, chars=800),
        ],
    )


def _replace_claim(record: DossierRecord, replacement: Claim) -> DossierRecord:
    claims = [replacement if claim.id == replacement.id else claim for claim in record.main_claims]
    return record.model_copy(update={"main_claims": claims})


def _replace_verdict(
    record: DossierRecord,
    claim_id: str,
    replacement: VerdictRecord,
) -> DossierRecord:
    entries = [
        ClaimVerdict(
            claim_id=entry.claim_id,
            verdict=replacement if entry.claim_id == claim_id else entry.verdict,
        )
        for entry in record.evidence_check
    ]
    return record.model_copy(update={"evidence_check": entries})


def _rule_names(report: ValidationReport) -> set[str]:
    return {finding.rule for finding in report.findings}


def _assert_rule(report: ValidationReport, rule: str) -> None:
    assert rule in _rule_names(report)
    assert not report.ok


def _cannot_with_conflict_record(
    *,
    with_gap: bool,
    reason: VerdictReason = VerdictReason.EVIDENCE_CONFLICTS,
) -> DossierRecord:
    """A main claim downgraded to Cannot with a paper-table conflict."""
    _, s2 = _base_spans()
    verdict = _contradicted(
        s2,
        EvidenceTier.PAPER_TABLE,
        BasisCode.INTERNAL_CONSISTENCY,
    ).model_copy(update={"value": VerdictValue.CANNOT_ASSESS, "reason_code": reason})
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(
                RecommendationDecision.MAJOR_REVISION,
                Confidence.MEDIUM,
            )
        }
    )
    if not with_gap:
        return record
    gap = ReportingGap(
        id="G2",
        gap_type=GapType.DOCUMENTED_PROBLEM,
        text="The paper table conflicts with the claim as a data-integrity issue.",
        basis_refs=["S2"],
        inference=False,
    )
    return record.model_copy(update={"reporting_gaps": [*record.reporting_gaps, gap]})


def test_clean_dossier_passes() -> None:
    report = lint(_clean_record(), _clean_resolver(), RUN_ID)
    assert report.findings == []
    assert report.ok


def test_schema_version_mismatch_fails() -> None:
    record = _clean_record().model_copy(update={"schema_version": "1"})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "schema")


def test_missing_summary_section_fails_and_is_not_repaired() -> None:
    record = _clean_record().model_copy(update={"summary": ""})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "required_sections")
    repaired = repair(record, _clean_resolver())
    assert repaired.summary == ""


def test_missing_data_code_section_fails() -> None:
    record = _clean_record().model_copy(update={"data_code_check": DataCodeCheck()})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "required_sections")


def _with_check(record: DossierRecord, check: CheckResult) -> DossierRecord:
    """Attach one structured check result to the data/code section."""
    section = record.data_code_check.model_copy(update={"checks": [check]})
    return record.model_copy(update={"data_code_check": section})


def test_clean_dossier_with_a_resolved_check_passes() -> None:
    s1, _ = _base_spans()
    check = CheckResult(
        check_id="K1",
        claim_id="C1",
        template_id="row_count",
        inputs={"match": True},
        output="row_count(paper.pdf) = 12",
        reported_value="12",
        locator=s1.to_locator(),
        status=CheckStatus.OK,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.TEXT,
        evidence_ref=_evidence(s1, EvidenceTier.AUTHOR_DATA),
    )

    report = lint(_with_check(_clean_record(), check), _clean_resolver(), RUN_ID)

    assert report.findings == []
    assert report.ok


def test_invented_check_result_fails() -> None:
    s1, _ = _base_spans()
    check = CheckResult(
        check_id="K1",
        claim_id="C1",
        template_id="row_count",
        inputs={"match": True},
        output="row_count(paper.pdf) = 12",
        reported_value="12",
        locator=s1.to_locator(),
        status=CheckStatus.OK,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.TEXT,
        evidence_ref=None,
    )

    _assert_rule(
        lint(_with_check(_clean_record(), check), _clean_resolver(), RUN_ID),
        "invented_check_result",
    )


def test_unrun_check_without_a_reason_fails() -> None:
    check = CheckResult(
        check_id="K1",
        claim_id="C1",
        template_id="none",
        inputs={},
        status=CheckStatus.NOT_RUN,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )

    _assert_rule(
        lint(_with_check(_clean_record(), check), _clean_resolver(), RUN_ID),
        "check_results",
    )


def test_check_locator_in_quarantine_fails() -> None:
    s1, _ = _base_spans()
    check = CheckResult(
        check_id="K1",
        claim_id="C1",
        template_id="row_count",
        inputs={"match": True},
        output="row_count(paper.pdf) = 12",
        reported_value="12",
        locator=s1.to_locator(),
        status=CheckStatus.OK,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.TEXT,
        evidence_ref=_evidence(s1, EvidenceTier.AUTHOR_DATA),
    )
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version=POLICY_VERSION,
        quarantined_pages={("paper.pdf", 1)},
    )

    report = lint(_with_check(_clean_record(), check), resolver, RUN_ID)

    assert any("check K1 locator" in finding.message for finding in report.findings)


def test_summary_over_150_words_fails() -> None:
    record = _clean_record().model_copy(update={"summary": "word " * 151})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "summary_word_count")


def test_unknown_locator_fails() -> None:
    record = _clean_record()
    verdict = record.evidence_check[0].verdict
    reference = verdict.evidence_refs[0]
    missing = reference.model_copy(update={"span_id": "S404"})
    record = _replace_verdict(record, "C1", verdict.model_copy(update={"evidence_refs": [missing]}))
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "locator_resolution")


def test_locator_hash_mismatch_fails() -> None:
    s1, s2 = _base_spans()
    tampered = s1.model_copy(update={"text_hash": "not-the-hash"})
    resolver = _clean_resolver(spans=[tampered, s2])
    _assert_rule(lint(_clean_record(), resolver, RUN_ID), "locator_resolution")


def test_unknown_placeholder_fails() -> None:
    record = _clean_record().model_copy(update={"summary": "The paper reports {{span:S999}}."})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "placeholder_resolution")


def test_derived_arithmetic_mismatch_fails() -> None:
    s1, s2 = _base_spans()
    derived = DerivedValue(
        id="D1",
        operation="sum",
        input_span_ids=["S1", "S2"],
        precision=2,
        computed_output="99.00",
    )
    resolver = FakeResolver(
        spans=[s1, s2],
        derived={"D1": derived},
        policy_version=POLICY_VERSION,
        parse_quality=[
            PageQuality(file="paper.pdf", page=1, chars=1200),
            PageQuality(file="paper.pdf", page=2, chars=800),
        ],
    )
    record = _clean_record().model_copy(update={"summary": "The reported total is {{derived:D1}}."})
    _assert_rule(lint(record, resolver, RUN_ID), "placeholder_resolution")


def test_raw_numeric_literal_fails() -> None:
    record = _clean_record().model_copy(update={"summary": "The effect was 2.4 points."})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "numeric_literals")


def test_allowed_numeric_literals_pass() -> None:
    record = _clean_record().model_copy(update={"summary": "Table 2 and the 2024 update agree."})
    report = lint(record, _clean_resolver(), RUN_ID)
    assert "numeric_literals" not in _rule_names(report)


def _cited_numeric_record() -> tuple[DossierRecord, FakeResolver]:
    """A record whose claim and evidence report 12% and 1.12 verbatim."""
    source = _span(
        "S1",
        "The sex-adjusted odds ratio for diabetes was 1.12 per risk allele; "
        "diabetes increased by 12% per risk allele.",
    )
    _, s2 = _base_spans()
    c1 = _claim(
        "C1",
        "diabetes increased by 12% per risk allele",
        ClaimType.CAUSAL,
        span=source,
        central=True,
    )
    c2 = _claim(
        "C2",
        "Table 1 lists the baseline characteristics of both groups.",
        ClaimType.DESCRIPTIVE,
        span=s2,
    )
    verdict = _verified(
        source,
        EvidenceTier.AUTHOR_DATA,
        BasisCode.RANDOMIZED,
    ).model_copy(
        update={
            "evidence_confidence_rationale": (
                "The 12% per-allele increase is the adjusted association reported by "
                "the authors, with odds ratio 1.12."
            )
        }
    )
    record = _clean_record()
    record = record.model_copy(
        update={
            "main_claims": [c1, c2],
            "evidence_check": [
                ClaimVerdict(claim_id="C1", verdict=verdict),
                record.evidence_check[1],
            ],
        }
    )
    return record, _clean_resolver(spans=[source, s2])


def test_cited_numeric_literals_in_confidence_rationale_pass() -> None:
    record, resolver = _cited_numeric_record()

    report = lint(record, resolver, RUN_ID)

    assert report.findings == []


def test_uncited_numeric_literal_in_confidence_rationale_fails() -> None:
    record, resolver = _cited_numeric_record()
    verdict = record.evidence_check[0].verdict
    rationale = verdict.evidence_confidence_rationale + " A 999 threshold is also reported."
    record = _replace_verdict(
        record,
        "C1",
        verdict.model_copy(update={"evidence_confidence_rationale": rationale}),
    )

    report = lint(record, resolver, RUN_ID)

    _assert_rule(report, "numeric_literals")
    messages = [
        finding.message for finding in report.findings if finding.rule == "numeric_literals"
    ]
    assert any("'999'" in message for message in messages)
    assert not any("'12%'" in message or "'1.12'" in message for message in messages)


def test_allowlisted_numeric_literal_in_confidence_rationale_passes() -> None:
    record, resolver = _cited_numeric_record()
    verdict = record.evidence_check[0].verdict
    record = _replace_verdict(
        record,
        "C1",
        verdict.model_copy(
            update={"evidence_confidence_rationale": "Table 2 in the 2024 update agrees."}
        ),
    )

    report = lint(record, resolver, RUN_ID)

    assert "numeric_literals" not in _rule_names(report)


def test_cited_numeric_literal_in_recommendation_rationale_passes() -> None:
    record, resolver = _cited_numeric_record()
    recommendation = record.recommendation
    assert recommendation is not None
    record = record.model_copy(
        update={
            "recommendation": recommendation.model_copy(
                update={"rationale": "The 12% effect and the 1.12 odds ratio follow the policy."}
            )
        }
    )

    report = lint(record, resolver, RUN_ID)

    assert "numeric_literals" not in _rule_names(report)


def test_uncited_numeric_literal_in_recommendation_rationale_fails() -> None:
    record, resolver = _cited_numeric_record()
    recommendation = record.recommendation
    assert recommendation is not None
    record = record.model_copy(
        update={
            "recommendation": recommendation.model_copy(
                update={"rationale": "The 999 effect follows the policy."}
            )
        }
    )

    report = lint(record, resolver, RUN_ID)

    _assert_rule(report, "numeric_literals")


def test_rationale_without_cited_sources_stays_conservative() -> None:
    record, resolver = _cited_numeric_record()
    recommendation = record.recommendation
    assert recommendation is not None
    record = record.model_copy(
        update={
            "recommendation": recommendation.model_copy(
                update={
                    "rationale": "The 12% effect follows the policy.",
                    "basis_refs": [],
                }
            )
        }
    )

    report = lint(record, resolver, RUN_ID)

    _assert_rule(report, "numeric_literals")


def test_numeric_literal_rule_does_not_change_the_record() -> None:
    record, resolver = _cited_numeric_record()
    before = record.model_dump()

    lint(record, resolver, RUN_ID)

    assert record.model_dump() == before


def test_fourth_verdict_fails() -> None:
    bad_verdict = VerdictRecord.model_construct(
        value="Supported",
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.NONE,
        basis_refs=[],
        evidence_confidence=Confidence.HIGH,
        evidence_confidence_rationale="Unsupported vocabulary.",
        evidence_refs=[],
    )
    record = _replace_verdict(_clean_record(), "C1", bad_verdict)
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "verdict_vocabulary")


def test_verified_without_evidence_fails() -> None:
    record = _clean_record()
    verdict = record.evidence_check[0].verdict
    record = _replace_verdict(record, "C1", verdict.model_copy(update={"evidence_refs": []}))
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "evidence_requirements")


def test_contradicted_without_conflict_fails() -> None:
    _, s2 = _base_spans()
    verdict = VerdictRecord(
        value=VerdictValue.CONTRADICTED,
        reason_code=VerdictReason.EVIDENCE_CONFLICTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=["S2"],
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="The evidence does not conflict after all.",
        evidence_refs=[_evidence(s2, EvidenceTier.PAPER_TABLE, matches=True)],
    )
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MAJOR_REVISION, Confidence.LOW)
        }
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "evidence_requirements")


def test_contradicted_on_paper_table_is_data_integrity() -> None:
    _, s2 = _base_spans()
    verdict = _contradicted(s2, EvidenceTier.PAPER_TABLE, BasisCode.INTERNAL_CONSISTENCY)
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MAJOR_REVISION, Confidence.LOW)
        }
    )
    report = lint(record, _clean_resolver(), RUN_ID)
    _assert_rule(report, "contradicted_weak_tier")
    messages = [
        finding.message for finding in report.findings if finding.rule == "contradicted_weak_tier"
    ]
    assert any("data-integrity" in message for message in messages)


def test_contradicted_on_transcription_is_data_integrity() -> None:
    _, s2 = _base_spans()
    verdict = _contradicted(s2, EvidenceTier.TRANSCRIPTION, BasisCode.NONE)
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MAJOR_REVISION, Confidence.LOW)
        }
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "contradicted_weak_tier")


def test_contradicted_on_author_data_is_accepted() -> None:
    _, s2 = _base_spans()
    verdict = _contradicted(s2, EvidenceTier.AUTHOR_DATA, BasisCode.INTERNAL_CONSISTENCY)
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MAJOR_REVISION, Confidence.LOW)
        }
    )
    report = lint(record, _clean_resolver(), RUN_ID)
    assert "contradicted_weak_tier" not in _rule_names(report)
    assert report.ok


def test_contradicted_with_mixed_conflict_tiers_is_accepted() -> None:
    _, s2 = _base_spans()
    verdict = VerdictRecord(
        value=VerdictValue.CONTRADICTED,
        reason_code=VerdictReason.EVIDENCE_CONFLICTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=["S2"],
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="The author data conflicts with the claim.",
        evidence_refs=[
            _evidence(s2, EvidenceTier.AUTHOR_DATA, matches=False),
            _evidence(s2, EvidenceTier.PAPER_TABLE, matches=False),
        ],
    )
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MAJOR_REVISION, Confidence.LOW)
        }
    )
    report = lint(record, _clean_resolver(), RUN_ID)
    assert "contradicted_weak_tier" not in _rule_names(report)
    assert report.ok


def test_contradicted_with_only_weak_conflicts_fails() -> None:
    _, s2 = _base_spans()
    verdict = VerdictRecord(
        value=VerdictValue.CONTRADICTED,
        reason_code=VerdictReason.EVIDENCE_CONFLICTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=["S2"],
        evidence_confidence=Confidence.LOW,
        evidence_confidence_rationale="Only a paper table and a transcription conflict.",
        evidence_refs=[
            _evidence(s2, EvidenceTier.PAPER_TABLE, matches=False),
            _evidence(s2, EvidenceTier.TRANSCRIPTION, matches=False),
        ],
    )
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MAJOR_REVISION, Confidence.LOW)
        }
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "contradicted_weak_tier")


def test_cannot_with_conflict_reason_and_gap_is_accepted() -> None:
    report = lint(_cannot_with_conflict_record(with_gap=True), _clean_resolver(), RUN_ID)
    assert "data_integrity_gap_missing" not in _rule_names(report)
    assert report.ok


def test_cannot_with_conflict_without_gap_fails() -> None:
    report = lint(_cannot_with_conflict_record(with_gap=False), _clean_resolver(), RUN_ID)
    _assert_rule(report, "data_integrity_gap_missing")


def test_cannot_with_conflict_needs_conflict_reason() -> None:
    record = _cannot_with_conflict_record(
        with_gap=True,
        reason=VerdictReason.NO_EVIDENCE,
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "evidence_requirements")


def test_claim_text_outside_span_fails() -> None:
    record = _clean_record()
    claim = record.main_claims[1].model_copy(update={"text": "A fabricated claim sentence."})
    _assert_rule(
        lint(_replace_claim(record, claim), _clean_resolver(), RUN_ID),
        "claim_text_mismatch",
    )


def test_evidence_text_outside_span_fails() -> None:
    record = _clean_record()
    verdict = record.evidence_check[0].verdict
    reference = verdict.evidence_refs[0].model_copy(update={"text": "A fabricated quote."})
    record = _replace_verdict(
        record,
        "C1",
        verdict.model_copy(update={"evidence_refs": [reference]}),
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "evidence_text_mismatch")


def test_truncated_quote_prefix_is_accepted() -> None:
    words = ["alpha"] * 30
    span = _span("S3", " ".join(words))
    claim = _claim("C3", " ".join(words[:6]), ClaimType.DESCRIPTIVE, span=span)
    verdict = _verified(span, EvidenceTier.PAPER_TABLE, BasisCode.INTERNAL_CONSISTENCY)
    reference = verdict.evidence_refs[0].model_copy(update={"text": " ".join(words[:25]) + " …"})
    verdict = verdict.model_copy(update={"evidence_refs": [reference]})
    base = _clean_record()
    record = base.model_copy(
        update={
            "main_claims": [*base.main_claims, claim],
            "evidence_check": [
                *base.evidence_check,
                ClaimVerdict(claim_id="C3", verdict=verdict),
            ],
        }
    )
    resolver = _clean_resolver(spans=[*_base_spans(), span])
    report = lint(record, resolver, RUN_ID)
    assert "claim_text_mismatch" not in _rule_names(report)
    assert "evidence_text_mismatch" not in _rule_names(report)
    assert report.ok


def test_matrix_rejects_causal_on_paper_table() -> None:
    s1, _ = _base_spans()
    verdict = _verified(s1, EvidenceTier.PAPER_TABLE, BasisCode.RANDOMIZED)
    record = _replace_verdict(_clean_record(), "C1", verdict).model_copy(
        update={
            "recommendation": _recommendation(
                RecommendationDecision.MINOR_REVISION, Confidence.MEDIUM
            )
        }
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "matrix")


def test_matrix_rejects_novelty_verified() -> None:
    record = _clean_record()
    s3 = _span("S3", "This is the first study to test the intervention.")
    novelty = _claim("C3", s3.text, ClaimType.NOVELTY, span=s3)
    verdict = ClaimVerdict(
        claim_id="C3",
        verdict=_verified(s3, EvidenceTier.INDEPENDENT_DATA, BasisCode.NONE),
    )
    record = record.model_copy(
        update={
            "main_claims": [*record.main_claims, novelty],
            "evidence_check": [*record.evidence_check, verdict],
        }
    )
    _assert_rule(lint(record, _clean_resolver(spans=[*_base_spans(), s3]), RUN_ID), "matrix")


def test_matrix_rejects_vision_only_support() -> None:
    _, s2 = _base_spans()
    verdict = _verified(
        s2,
        EvidenceTier.TRANSCRIPTION,
        BasisCode.NONE,
        confidence=Confidence.LOW,
        source_kind=SourceKind.VISION_TRANSCRIPTION,
    )
    record = _replace_verdict(_clean_record(), "C2", verdict)
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "matrix")


def test_lowered_type_without_dispute_fails() -> None:
    record = _clean_record()
    claim = record.main_claims[1].model_copy(
        update={
            "claim_type_source": ClaimTypeSource.REVIEWER_DISPUTE,
            "type_dispute": None,
        }
    )
    _assert_rule(lint(_replace_claim(record, claim), _clean_resolver(), RUN_ID), "type_disputes")


def test_type_dispute_record_is_accepted() -> None:
    record = _clean_record()
    dispute = TypeDispute(
        claim_id="C2",
        original_type=ClaimType.CAUSAL,
        proposed_type=ClaimType.DESCRIPTIVE,
        reason="The design is observational.",
        rerun_result=ClaimType.DESCRIPTIVE,
    )
    claim = record.main_claims[1].model_copy(
        update={
            "claim_type_source": ClaimTypeSource.REVIEWER_DISPUTE,
            "type_dispute": dispute,
        }
    )
    report = lint(_replace_claim(record, claim), _clean_resolver(), RUN_ID)
    assert "type_disputes" not in _rule_names(report)


def test_recommendation_percent_and_level_mismatch_fails() -> None:
    record = _clean_record().model_copy(
        update={
            "recommendation": _recommendation(
                RecommendationDecision.MINOR_REVISION,
                Confidence.MEDIUM,
                percent=85,
            )
        }
    )

    report = lint(record, _clean_resolver(), RUN_ID)

    _assert_rule(report, "confidence")
    assert any(
        "does not match the percentage 85 (high)" in finding.message
        for finding in report.findings
        if finding.rule == "confidence"
    )


def test_recommendation_without_a_percent_fails() -> None:
    recommendation = Recommendation(
        decision=RecommendationDecision.MINOR_REVISION,
        confidence=Confidence.HIGH,
        rationale="Only reporting gaps remain.",
        basis_refs=["C1", "G1"],
    )
    record = _clean_record().model_copy(update={"recommendation": recommendation})

    report = lint(record, _clean_resolver(), RUN_ID)

    _assert_rule(report, "confidence")
    assert any(
        finding.rule == "confidence"
        and finding.message == "recommendation confidence_percent is missing"
        for finding in report.findings
    )


def test_recommendation_with_an_empty_rationale_fails() -> None:
    recommendation = _recommendation(
        RecommendationDecision.MINOR_REVISION,
        Confidence.HIGH,
    ).model_copy(update={"rationale": ""})
    record = _clean_record().model_copy(update={"recommendation": recommendation})

    report = lint(record, _clean_resolver(), RUN_ID)

    _assert_rule(report, "confidence")
    assert any(
        finding.rule == "confidence" and finding.message == "recommendation rationale is empty"
        for finding in report.findings
    )


def test_contradicted_main_with_a_high_percent_passes_the_confidence_rule() -> None:
    _, s2 = _base_spans()
    verdict = _contradicted(
        s2,
        EvidenceTier.AUTHOR_DATA,
        BasisCode.INTERNAL_CONSISTENCY,
        confidence=Confidence.HIGH,
    )
    record = _replace_verdict(_clean_record(), "C2", verdict).model_copy(
        update={
            "recommendation": _recommendation(
                RecommendationDecision.MAJOR_REVISION,
                Confidence.HIGH,
                percent=85,
            )
        }
    )

    report = lint(record, _clean_resolver(), RUN_ID)

    assert "confidence" not in _rule_names(report)
    assert report.ok


def test_wrong_recommendation_fails() -> None:
    s1, _ = _base_spans()
    verdict = _contradicted(s1, EvidenceTier.AUTHOR_DATA, BasisCode.RANDOMIZED)
    record = _replace_verdict(_clean_record(), "C1", verdict).model_copy(
        update={
            "recommendation": _recommendation(RecommendationDecision.MINOR_REVISION, Confidence.LOW)
        }
    )
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "recommendation")


def test_documented_problem_as_inference_fails() -> None:
    record = _clean_record()
    gap = ReportingGap(
        id="G2",
        gap_type=GapType.DOCUMENTED_PROBLEM,
        text="The article documents a limitation.",
        basis_refs=["S2"],
        inference=True,
        inference_reason="The reviewer inferred it.",
    )
    record = record.model_copy(update={"reporting_gaps": [*record.reporting_gaps, gap]})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "basis_refs")


def test_unresolved_basis_ref_fails() -> None:
    record = _clean_record()
    recommendation = Recommendation(
        decision=RecommendationDecision.MINOR_REVISION,
        confidence=Confidence.HIGH,
        confidence_percent=85,
        rationale="Only reporting gaps remain.",
        basis_refs=["C404"],
    )
    record = record.model_copy(update={"recommendation": recommendation})
    _assert_rule(lint(record, _clean_resolver(), RUN_ID), "basis_refs")


def test_inference_question_with_reason_is_accepted() -> None:
    record = _clean_record()
    question = Question(
        text="Could the effect be explained by unmeasured confounding?",
        inference=True,
        inference_reason="The paper reports no confounder model.",
    )
    record = record.model_copy(update={"questions": [question]})
    report = lint(record, _clean_resolver(), RUN_ID)
    assert "basis_refs" not in _rule_names(report)


def test_citation_to_quarantine_fails() -> None:
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version=POLICY_VERSION,
        parse_quality=[
            PageQuality(file="paper.pdf", page=1, chars=1200),
            PageQuality(file="paper.pdf", page=2, chars=800),
        ],
        quarantined_span_ids={"S1"},
    )
    _assert_rule(lint(_clean_record(), resolver, RUN_ID), "quarantine")


def test_policy_version_drift_fails() -> None:
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version="1",
        parse_quality=[
            PageQuality(file="paper.pdf", page=1, chars=1200),
            PageQuality(file="paper.pdf", page=2, chars=800),
        ],
    )
    _assert_rule(lint(_clean_record(), resolver, RUN_ID), "policy_version")


def test_parse_quality_mismatch_fails() -> None:
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version=POLICY_VERSION,
        parse_quality=[PageQuality(file="paper.pdf", page=1, chars=10)],
    )
    _assert_rule(lint(_clean_record(), resolver, RUN_ID), "parse_quality")


def test_parse_quality_accepts_duplicate_page_across_files() -> None:
    pages = [
        PageQuality(file="paper.pdf", page=1, chars=1200),
        PageQuality(
            file="supplements/supplementary_information.pdf",
            page=1,
            chars=400,
            tables=1,
        ),
    ]
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version=POLICY_VERSION,
        parse_quality=pages,
    )
    record = _clean_record().model_copy(update={"parse_quality": pages})

    report = lint(record, resolver, RUN_ID)

    assert "parse_quality" not in _rule_names(report)


def test_parse_quality_rejects_duplicate_page_in_one_file() -> None:
    pages = [
        PageQuality(file="paper.pdf", page=3, chars=1200),
        PageQuality(file="paper.pdf", page=3, chars=800),
    ]
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version=POLICY_VERSION,
        parse_quality=pages,
    )
    record = _clean_record().model_copy(update={"parse_quality": pages})

    _assert_rule(lint(record, resolver, RUN_ID), "parse_quality")


def test_parse_quality_page_is_one_based_per_file() -> None:
    pages = [PageQuality(file="supplements/supplementary_information.pdf", page=0, chars=10)]
    resolver = FakeResolver(
        spans=list(_base_spans()),
        policy_version=POLICY_VERSION,
        parse_quality=pages,
    )
    record = _clean_record().model_copy(update={"parse_quality": pages})

    _assert_rule(lint(record, resolver, RUN_ID), "parse_quality")


def test_repair_expands_placeholders_and_normalizes_whitespace() -> None:
    s1, _ = _base_spans()
    record = _clean_record().model_copy(
        update={"summary": "  The {{span:S1}}   result \n appears.  "}
    )
    repaired = repair(record, _clean_resolver())
    assert repaired.summary == f"The {s1.text} result appears."
    assert "{{" not in repaired.summary


def test_repair_leaves_unknown_placeholders_untouched() -> None:
    record = _clean_record().model_copy(update={"summary": "Report {{span:S999}} here."})
    repaired = repair(record, _clean_resolver())
    assert repaired.summary == "Report {{span:S999}} here."


def test_lint_accepts_failed_system_record() -> None:
    failed = DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="broken_paper",
        status=PaperStatus.FAILED,
        failure_reason="pipeline_error",
    )
    report = lint(failed, FakeResolver(policy_version=POLICY_VERSION), RUN_ID)
    assert report.ok


def test_lint_accepts_a_too_long_stop_record() -> None:
    record = DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="paper",
        status=PaperStatus.TOO_LONG,
        failure_reason="too_long",
        sections_not_assessed=["Results", "Discussion"],
        metadata={"too_long": {"policy": "stop"}},
    )

    report = lint(record, FakeResolver(), RUN_ID)

    assert report.findings == []


def test_lint_accepts_a_summarized_too_long_record() -> None:
    record = DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="paper",
        status=PaperStatus.TOO_LONG,
        failure_reason="too_long",
        sections_not_assessed=["Results"],
        summary=(
            "The paper exceeded the provider context limit; only the deterministic "
            "extract was reviewed."
        ),
        recommendation=Recommendation(
            decision=RecommendationDecision.MAJOR_REVISION,
            confidence=Confidence.MEDIUM,
            confidence_percent=55,
            rationale="The review covers only the deterministic extract.",
            basis_refs=[],
        ),
        metadata={"too_long": {"policy": "summarize"}},
    )

    report = lint(record, FakeResolver(), RUN_ID)

    assert report.findings == []


def test_lint_rejects_a_too_long_record_without_missing_sections() -> None:
    record = DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="paper",
        status=PaperStatus.TOO_LONG,
        failure_reason="too_long",
        metadata={"too_long": {"policy": "stop"}},
    )

    report = lint(record, FakeResolver(), RUN_ID)

    assert any(finding.rule == "too_long" for finding in report.findings)


def test_lint_rejects_high_confidence_on_a_too_long_record() -> None:
    record = DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="paper",
        status=PaperStatus.TOO_LONG,
        failure_reason="too_long",
        sections_not_assessed=["Results"],
        summary="Only the deterministic extract was reviewed.",
        recommendation=Recommendation(
            decision=RecommendationDecision.MAJOR_REVISION,
            confidence=Confidence.HIGH,
            confidence_percent=85,
            rationale="The extract supports the decision.",
            basis_refs=[],
        ),
        metadata={"too_long": {"policy": "summarize"}},
    )

    report = lint(record, FakeResolver(), RUN_ID)

    assert any(finding.rule == "too_long" for finding in report.findings)


def test_write_validation_creates_json(tmp_path: Path) -> None:
    record = _clean_record().model_copy(update={"schema_version": "2"})
    report = lint(record, _clean_resolver(), RUN_ID)
    target = tmp_path / "validation.json"
    write_validation(report, target)
    payload: dict[str, object] = json.loads(target.read_text(encoding="utf-8"))
    assert payload["paper_id"] == "mini_paper"
    assert isinstance(payload["findings"], list)


def _code_span() -> Span:
    text = "print(sum(values) / len(values))"
    return Span(
        span_id="S3",
        file="analysis.py",
        kind=LocatorKind.FILE_LINE,
        text=text,
        text_hash=_hash(text),
        line_start=3,
        line_end=3,
        visible=True,
    )


def _code_check(span: Span) -> CheckResult:
    return CheckResult(
        check_id="E1",
        claim_id="C1",
        template_id=EXECUTION_TEMPLATE_ID,
        inputs={
            "file": "analysis.py",
            "line_start": 3,
            "line_end": 3,
            "command": "python analysis.py",
            "execution_id": "X1234",
            "computed": "2",
            "match": True,
        },
        output="python analysis.py -> 2",
        reported_value="2",
        locator=span.to_locator(),
        status=CheckStatus.OK,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.FILE,
        evidence_ref=_evidence(
            span,
            EvidenceTier.AUTHOR_DATA,
            source_kind=SourceKind.FILE,
        ),
    )


def _record_with_code_check(check: CheckResult) -> DossierRecord:
    return _clean_record().model_copy(
        update={
            "data_code_check": DataCodeCheck(
                files=["analysis.py"],
                tiers=[EvidenceTier.AUTHOR_DATA],
                checks=[check],
                execution_status=CheckStatus.OK,
                isolation_tier=IsolationTier.PROCESS,
                outcomes=["Execution: 1 run with process isolation."],
            )
        }
    )


def test_valid_code_execution_check_passes_every_rule() -> None:
    span = _code_span()
    record = _record_with_code_check(_code_check(span))

    report = lint(record, _clean_resolver(spans=[*_base_spans(), span]), RUN_ID)

    assert report.findings == []


def test_code_check_rejects_a_missing_execution_id() -> None:
    span = _code_span()
    check = _code_check(span).model_copy(
        update={"inputs": {**_code_check(span).inputs, "execution_id": ""}}
    )

    report = lint(_record_with_code_check(check), _clean_resolver(spans=[span]), RUN_ID)

    assert any(finding.rule == "execution_check" for finding in report.findings)


def test_code_check_rejects_an_unknown_failure_class() -> None:
    span = _code_span()
    failed = _code_check(span).model_copy(
        update={
            "status": CheckStatus.FAILED,
            "inputs": {
                "reason": "because_it_failed",
                "execution_id": "X1234",
                "command": "python analysis.py",
            },
            "locator": None,
            "tier": EvidenceTier.NONE,
            "basis_code": BasisCode.NONE,
            "evidence_ref": None,
            "output": None,
        }
    )

    report = lint(_record_with_code_check(failed), _clean_resolver(spans=[span]), RUN_ID)

    assert any(finding.rule == "execution_check" for finding in report.findings)


def test_execution_disabled_cannot_carry_a_code_check() -> None:
    span = _code_span()
    record = _record_with_code_check(_code_check(span))
    section = record.data_code_check.model_copy(
        update={"execution_status": CheckStatus.EXECUTION_DISABLED}
    )

    report = lint(
        record.model_copy(update={"data_code_check": section}),
        _clean_resolver(spans=[span]),
        RUN_ID,
    )

    assert any(finding.rule == "execution_check" for finding in report.findings)


def test_code_check_requires_a_file_line_locator() -> None:
    span = _code_span()
    check = _code_check(span).model_copy(
        update={
            "locator": _base_spans()[0].to_locator(),
            "evidence_ref": _evidence(_base_spans()[0], EvidenceTier.AUTHOR_DATA),
        }
    )

    report = lint(
        _record_with_code_check(check),
        _clean_resolver(spans=[*_base_spans(), span]),
        RUN_ID,
    )

    assert any(finding.rule == "execution_check" for finding in report.findings)
