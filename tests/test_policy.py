"""Tests for the versioned review policy and its decision functions."""

from __future__ import annotations

import inspect
from typing import cast

import pytest

from aivony.policy import (
    BASIS_CODES,
    CLAIM_MATRIX,
    CONFIDENCE_FALLBACK_PERCENT,
    CONFIDENCE_PERCENT_BANDS,
    CONFIDENCE_RULES,
    MATERIAL_TYPE_MAP,
    NUMERIC_LITERAL_ALLOWLIST,
    POLICY_VERSION,
    RECOMMENDATION_RULES,
    capped_recommendation_confidence,
    confidence_level,
    confidence_percent_cap,
    evidence_confidence,
    is_allowed_numeric_literal,
    recommendation_confidence,
    recommendation_for,
    render_policy_table,
    verified_allowed,
)
from aivony.types import (
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    Confidence,
    EvidenceRef,
    EvidenceTier,
    GapType,
    PageQuality,
    PageSpan,
    RecommendationDecision,
    ReportingGap,
    SourceKind,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)

_ALL_DATA_TIERS = frozenset(
    {
        EvidenceTier.INDEPENDENT_DATA,
        EvidenceTier.AUTHOR_DATA,
        EvidenceTier.PROCESSED_DATA,
    }
)


def _claim(
    claim_id: str,
    *,
    main: bool = False,
    central: bool = False,
    status: ClaimStatus = ClaimStatus.OK,
) -> Claim:
    return Claim(
        id=claim_id,
        text=f"Claim {claim_id}.",
        claim_type=ClaimType.CAUSAL,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=main,
        is_central=central,
        status=status,
    )


def _verdict(
    value: VerdictValue,
    tier: EvidenceTier = EvidenceTier.AUTHOR_DATA,
) -> VerdictRecord:
    locator = PageSpan(file="paper.pdf", page=1, char_start=0, char_end=10)
    if value is VerdictValue.VERIFIED:
        return VerdictRecord(
            value=value,
            reason_code=VerdictReason.EVIDENCE_SUPPORTS,
            basis_code=BasisCode.RANDOMIZED,
            basis_refs=["S1"],
            evidence_confidence=evidence_confidence(tier),
            evidence_confidence_rationale="The cited evidence supports the claim.",
            evidence_refs=[
                EvidenceRef(
                    span_id="S1",
                    locator=locator,
                    text="The trial reports the outcome.",
                    tier=tier,
                    source_kind=SourceKind.TEXT,
                    matches_claim=True,
                )
            ],
        )
    if value is VerdictValue.CONTRADICTED:
        return VerdictRecord(
            value=value,
            reason_code=VerdictReason.EVIDENCE_CONFLICTS,
            basis_code=BasisCode.RANDOMIZED,
            basis_refs=["S2"],
            evidence_confidence=evidence_confidence(tier),
            evidence_confidence_rationale="The cited evidence conflicts with the claim.",
            evidence_refs=[
                EvidenceRef(
                    span_id="S2",
                    locator=locator,
                    text="The trial reports the opposite outcome.",
                    tier=tier,
                    source_kind=SourceKind.TEXT,
                    matches_claim=False,
                )
            ],
        )
    return VerdictRecord(
        value=value,
        reason_code=VerdictReason.NO_EVIDENCE,
        basis_code=BasisCode.NONE,
        evidence_confidence=Confidence.LOW,
        evidence_confidence_rationale="No locatable evidence was found.",
    )


def _failed_check() -> CheckResult:
    return CheckResult(
        check_id="K1",
        claim_id="C1",
        template_id="row_count",
        inputs={"file": "data/measurements.csv"},
        status=CheckStatus.FAILED,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.FILE,
    )


def test_policy_version() -> None:
    assert POLICY_VERSION == "2"


def test_claim_matrix_is_total() -> None:
    assert set(CLAIM_MATRIX) == set(ClaimType)
    assert CLAIM_MATRIX[ClaimType.DESCRIPTIVE].allowed_tiers == frozenset(
        {
            EvidenceTier.INDEPENDENT_DATA,
            EvidenceTier.AUTHOR_DATA,
            EvidenceTier.PROCESSED_DATA,
            EvidenceTier.PAPER_TABLE,
            EvidenceTier.TRANSCRIPTION,
        }
    )
    assert CLAIM_MATRIX[ClaimType.DESCRIPTIVE].required_basis == frozenset(
        {BasisCode.INTERNAL_CONSISTENCY, BasisCode.NONE}
    )
    for claim_type in (
        ClaimType.PREDICTIVE,
        ClaimType.CAUSAL,
        ClaimType.PREVALENCE,
        ClaimType.COMPARATIVE,
        ClaimType.MECHANISTIC,
    ):
        assert CLAIM_MATRIX[claim_type].allowed_tiers == _ALL_DATA_TIERS
    assert CLAIM_MATRIX[ClaimType.PREDICTIVE].required_basis == frozenset(
        {BasisCode.OUT_OF_SAMPLE, BasisCode.HELD_OUT_VALIDATION}
    )
    assert CLAIM_MATRIX[ClaimType.CAUSAL].required_basis == frozenset(
        {
            BasisCode.RANDOMIZED,
            BasisCode.INTERVENTION,
            BasisCode.ADJUSTED_OBSERVATIONAL,
        }
    )
    assert CLAIM_MATRIX[ClaimType.PREVALENCE].required_basis == frozenset(
        {BasisCode.DENOMINATOR_AND_FRAME}
    )
    assert CLAIM_MATRIX[ClaimType.COMPARATIVE].required_basis == frozenset(
        {BasisCode.COMPARATOR_AND_TEST}
    )
    assert CLAIM_MATRIX[ClaimType.MECHANISTIC].required_basis == frozenset(
        {BasisCode.PERTURBATION_OR_ASSAY}
    )
    assert CLAIM_MATRIX[ClaimType.NOVELTY].allowed_tiers == frozenset()
    assert CLAIM_MATRIX[ClaimType.NOVELTY].required_basis == frozenset()
    for rule in CLAIM_MATRIX.values():
        assert rule.fallback is VerdictValue.CANNOT_ASSESS


def test_basis_codes_cover_every_code() -> None:
    assert set(BASIS_CODES) == set(BasisCode)
    assert all(description for description in BASIS_CODES.values())


def test_confidence_rules_cover_evidence_tiers() -> None:
    evidence_rules = cast(dict[str, str], CONFIDENCE_RULES["evidence"])
    assert set(evidence_rules) == {tier.value for tier in EvidenceTier}
    recommendation_rules = cast(dict[str, list[str]], CONFIDENCE_RULES["recommendation"])
    assert set(recommendation_rules) == {"low", "medium", "high"}


def test_recommendation_rules_are_ordered() -> None:
    assert [rule["order"] for rule in RECOMMENDATION_RULES] == [1, 2, 3, 4, 5]
    decisions = [rule["decision"] for rule in RECOMMENDATION_RULES]
    assert decisions[:4] == [
        "Reject",
        "Major revision",
        "Minor revision",
        "Accept",
    ]
    assert decisions[4] is None


def test_policy_function_signatures() -> None:
    assert list(inspect.signature(verified_allowed).parameters) == [
        "claim_type",
        "tier",
        "basis",
    ]
    assert list(inspect.signature(evidence_confidence).parameters) == ["tier"]
    assert list(inspect.signature(recommendation_for).parameters) == [
        "claims",
        "verdicts",
        "key_analyses",
        "reporting_gaps",
    ]
    assert list(inspect.signature(recommendation_confidence).parameters) == [
        "claims",
        "verdicts",
        "parse_quality",
    ]


def test_verified_allowed_accepts_matrix_rows() -> None:
    assert verified_allowed(
        ClaimType.DESCRIPTIVE,
        EvidenceTier.PAPER_TABLE,
        BasisCode.INTERNAL_CONSISTENCY,
    )
    assert verified_allowed(
        ClaimType.DESCRIPTIVE,
        EvidenceTier.TRANSCRIPTION,
        BasisCode.NONE,
    )
    assert verified_allowed(
        ClaimType.CAUSAL,
        EvidenceTier.AUTHOR_DATA,
        BasisCode.RANDOMIZED,
    )
    assert verified_allowed(
        ClaimType.PREVALENCE,
        EvidenceTier.INDEPENDENT_DATA,
        BasisCode.DENOMINATOR_AND_FRAME,
    )


def test_verified_allowed_rejects_off_matrix_rows() -> None:
    assert not verified_allowed(
        ClaimType.CAUSAL,
        EvidenceTier.PAPER_TABLE,
        BasisCode.RANDOMIZED,
    )
    assert not verified_allowed(
        ClaimType.PREVALENCE,
        EvidenceTier.TRANSCRIPTION,
        BasisCode.DENOMINATOR_AND_FRAME,
    )
    assert not verified_allowed(
        ClaimType.PREDICTIVE,
        EvidenceTier.AUTHOR_DATA,
        BasisCode.INTERVENTION,
    )
    assert not verified_allowed(
        ClaimType.DESCRIPTIVE,
        EvidenceTier.AUTHOR_DATA,
        BasisCode.RANDOMIZED,
    )
    assert not verified_allowed(
        ClaimType.NOVELTY,
        EvidenceTier.INDEPENDENT_DATA,
        BasisCode.NONE,
    )


def test_evidence_confidence_mapping() -> None:
    assert evidence_confidence(EvidenceTier.INDEPENDENT_DATA) is Confidence.HIGH
    assert evidence_confidence(EvidenceTier.AUTHOR_DATA) is Confidence.HIGH
    assert evidence_confidence(EvidenceTier.PROCESSED_DATA) is Confidence.MEDIUM
    assert evidence_confidence(EvidenceTier.PAPER_TABLE) is Confidence.MEDIUM
    assert evidence_confidence(EvidenceTier.TRANSCRIPTION) is Confidence.LOW
    assert evidence_confidence(EvidenceTier.NONE) is Confidence.LOW


def test_confidence_percent_bands_are_contiguous() -> None:
    assert CONFIDENCE_PERCENT_BANDS == (
        (0, 39, Confidence.LOW),
        (40, 69, Confidence.MEDIUM),
        (70, 100, Confidence.HIGH),
    )


@pytest.mark.parametrize(
    ("percent", "level"),
    [
        (0, Confidence.LOW),
        (39, Confidence.LOW),
        (40, Confidence.MEDIUM),
        (69, Confidence.MEDIUM),
        (70, Confidence.HIGH),
        (100, Confidence.HIGH),
    ],
)
def test_confidence_level_derives_from_percent(percent: int, level: Confidence) -> None:
    assert confidence_level(percent) is level


@pytest.mark.parametrize("percent", [-1, 101])
def test_confidence_level_rejects_out_of_range(percent: int) -> None:
    with pytest.raises(ValueError):
        confidence_level(percent)


def test_confidence_percent_cap_matches_band_ends() -> None:
    assert confidence_percent_cap(Confidence.LOW) == 39
    assert confidence_percent_cap(Confidence.MEDIUM) == 69
    assert confidence_percent_cap(Confidence.HIGH) == 100


def test_confidence_percent_cap_rejects_unknown_level() -> None:
    with pytest.raises(ValueError):
        confidence_percent_cap(cast(Confidence, "certain"))


def test_confidence_fallback_percent_stays_inside_its_band() -> None:
    assert CONFIDENCE_FALLBACK_PERCENT == {
        Confidence.LOW: 20,
        Confidence.MEDIUM: 55,
        Confidence.HIGH: 85,
    }
    for level, percent in CONFIDENCE_FALLBACK_PERCENT.items():
        assert confidence_level(percent) is level


def test_capped_recommendation_confidence_caps_to_level() -> None:
    assert capped_recommendation_confidence(90, Confidence.MEDIUM) == (69, Confidence.MEDIUM)


def test_capped_recommendation_confidence_keeps_lower_percent() -> None:
    assert capped_recommendation_confidence(55, Confidence.HIGH) == (55, Confidence.MEDIUM)


def test_capped_recommendation_confidence_uses_cap_for_none() -> None:
    assert capped_recommendation_confidence(None, Confidence.LOW) == (39, Confidence.LOW)


def test_recommendation_rejects_contradicted_central_claim() -> None:
    claims = [_claim("C1", main=True, central=True), _claim("C2", main=True)]
    verdicts = {
        "C1": _verdict(VerdictValue.CONTRADICTED),
        "C2": _verdict(VerdictValue.VERIFIED),
    }
    assert recommendation_for(claims, verdicts, []) is RecommendationDecision.REJECT


def test_recommendation_major_for_contradicted_main_claim() -> None:
    claims = [_claim("C1", main=True, central=True), _claim("C2", main=True)]
    verdicts = {
        "C1": _verdict(VerdictValue.VERIFIED),
        "C2": _verdict(VerdictValue.CONTRADICTED),
    }
    assert recommendation_for(claims, verdicts, []) is RecommendationDecision.MAJOR_REVISION


def test_recommendation_major_for_unassessable_main_claim() -> None:
    claims = [_claim("C1", main=True), _claim("C2", main=True)]
    verdicts = {
        "C1": _verdict(VerdictValue.VERIFIED),
        "C2": _verdict(VerdictValue.CANNOT_ASSESS),
    }
    assert recommendation_for(claims, verdicts, []) is RecommendationDecision.MAJOR_REVISION


def test_recommendation_major_for_missing_main_verdict() -> None:
    claims = [_claim("C1", main=True)]
    assert recommendation_for(claims, {}, []) is RecommendationDecision.MAJOR_REVISION


def test_recommendation_major_for_failed_main_status() -> None:
    claims = [_claim("C1", main=True, status=ClaimStatus.PIPELINE_ERROR)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED)}
    assert recommendation_for(claims, verdicts, []) is RecommendationDecision.MAJOR_REVISION


def test_recommendation_major_for_unassessable_key_analysis() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED)}
    assert (
        recommendation_for(claims, verdicts, [_failed_check()])
        is RecommendationDecision.MAJOR_REVISION
    )


def test_recommendation_minor_for_reporting_gaps_only() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED)}
    gaps = [
        ReportingGap(
            id="G1",
            gap_type=GapType.MISSING_INFORMATION,
            text="The sampling frame is not described.",
        )
    ]
    assert recommendation_for(claims, verdicts, [], gaps) is RecommendationDecision.MINOR_REVISION


def test_recommendation_accepts_all_verified_claims() -> None:
    claims = [_claim("C1", main=True, central=True), _claim("C2", main=True)]
    verdicts = {
        "C1": _verdict(VerdictValue.VERIFIED),
        "C2": _verdict(VerdictValue.VERIFIED),
    }
    assert recommendation_for(claims, verdicts, []) is RecommendationDecision.ACCEPT
    assert recommendation_for(claims, verdicts, [], []) is RecommendationDecision.ACCEPT


def test_recommendation_none_without_main_claims() -> None:
    assert recommendation_for([], {}, []) is None
    assert recommendation_for([_claim("C1")], {}, []) is None


def test_recommendation_confidence_low_for_contradicted_main() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.CONTRADICTED)}
    assert recommendation_confidence(claims, verdicts, []) is Confidence.LOW


def test_recommendation_confidence_low_for_pipeline_error() -> None:
    claims = [_claim("C1", main=True, status=ClaimStatus.MODEL_UNAVAILABLE)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED)}
    assert recommendation_confidence(claims, verdicts, []) is Confidence.LOW


def test_recommendation_confidence_low_for_degraded_parse() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED)}
    skipped = PageQuality(file="paper.pdf", page=2, chars=0, skipped_reason="no_text_layer")
    assert recommendation_confidence(claims, verdicts, [skipped]) is Confidence.LOW

    empty = PageQuality(file="paper.pdf", page=3, chars=0)
    assert recommendation_confidence(claims, verdicts, [empty]) is Confidence.LOW


def test_recommendation_confidence_caps_on_a_broken_supplement() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED)}
    clean = [
        PageQuality(file="paper.pdf", page=1, chars=1200),
        PageQuality(file="supplements/supplementary_information.pdf", page=1, chars=400),
    ]
    assert recommendation_confidence(claims, verdicts, clean) is Confidence.HIGH

    broken_supplement = [
        PageQuality(file="paper.pdf", page=1, chars=1200),
        PageQuality(
            file="supplements/supplementary_information.pdf",
            page=1,
            chars=0,
            skipped_reason="no_text_layer",
        ),
    ]
    assert recommendation_confidence(claims, verdicts, broken_supplement) is Confidence.LOW

    broken_article = [
        PageQuality(file="paper.pdf", page=1, chars=0, skipped_reason="no_text_layer"),
        PageQuality(file="supplements/supplementary_information.pdf", page=1, chars=400),
    ]
    assert recommendation_confidence(claims, verdicts, broken_article) is Confidence.LOW


def test_recommendation_confidence_high_for_verified_author_data() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED, EvidenceTier.AUTHOR_DATA)}
    assert recommendation_confidence(claims, verdicts, []) is Confidence.HIGH


def test_recommendation_confidence_medium_for_weak_tiers() -> None:
    claims = [_claim("C1", main=True)]
    verdicts = {"C1": _verdict(VerdictValue.VERIFIED, EvidenceTier.PAPER_TABLE)}
    assert recommendation_confidence(claims, verdicts, []) is Confidence.MEDIUM


def test_recommendation_confidence_medium_for_unassessable_main() -> None:
    claims = [_claim("C1", main=True), _claim("C2", main=True)]
    verdicts = {
        "C1": _verdict(VerdictValue.VERIFIED, EvidenceTier.AUTHOR_DATA),
        "C2": _verdict(VerdictValue.CANNOT_ASSESS),
    }
    assert recommendation_confidence(claims, verdicts, []) is Confidence.MEDIUM


def test_material_type_map() -> None:
    assert len(MATERIAL_TYPE_MAP) == 8
    article = MATERIAL_TYPE_MAP["Article PDF"]
    assert article.label == "paper"
    assert article.visible is True
    assert article.tier is EvidenceTier.PAPER_TABLE
    assert article.quarantine_reason is None

    correction = MATERIAL_TYPE_MAP["Correction PDF"]
    assert correction.visible is False
    assert correction.tier is EvidenceTier.NONE
    assert correction.quarantine_reason == "prohibited_type"

    extract = MATERIAL_TYPE_MAP["Extract from publication"]
    assert extract.label == "transcription"
    assert extract.tier is EvidenceTier.TRANSCRIPTION

    for key in ("Author workbook", "Author supplementary table"):
        assert MATERIAL_TYPE_MAP[key].label == "data"
        assert MATERIAL_TYPE_MAP[key].tier is EvidenceTier.AUTHOR_DATA

    assert MATERIAL_TYPE_MAP["Processed study data"].tier is EvidenceTier.PROCESSED_DATA
    documentation = MATERIAL_TYPE_MAP["Data documentation"]
    assert documentation.label == "metadata"
    assert documentation.visible is True
    assert documentation.tier is EvidenceTier.NONE
    supplement = MATERIAL_TYPE_MAP["Supplement PDF"]
    assert supplement.label == "supplement"
    assert supplement.tier is EvidenceTier.PAPER_TABLE


@pytest.mark.parametrize(
    "token",
    [
        "2024",
        "1999",
        "Table 2",
        "Tab. 3",
        "Fig. 1",
        "Section 4.1",
        "p. 7",
        "[12]",
        "[3-5]",
        "\u00a72.1",
        "5",
        "12",
    ],
)
def test_numeric_literal_allowlist_accepts_references(token: str) -> None:
    assert is_allowed_numeric_literal(token)


@pytest.mark.parametrize(
    "token",
    ["0.03", "12%", "3.5", "1,234", "38.2%", "-4", "p = 0.03", ""],
)
def test_numeric_literal_allowlist_rejects_results(token: str) -> None:
    assert not is_allowed_numeric_literal(token)


def test_numeric_literal_allowlist_patterns_are_exposed() -> None:
    assert NUMERIC_LITERAL_ALLOWLIST
    assert all(hasattr(pattern, "fullmatch") for pattern in NUMERIC_LITERAL_ALLOWLIST)


def test_render_policy_table_contains_every_claim_type() -> None:
    table = render_policy_table()
    for claim_type in ClaimType:
        assert f"| `{claim_type.value}` |" in table
    assert "| `novelty` | (none) | (none) |" in table
    assert "Recommendation order:" in table
    assert "Evidence confidence:" in table
    assert (
        "Recommendation confidence is an integer 0-100 chosen by the reviewer; "
        "the level is derived: low 0-39, medium 40-69, high 70-100."
    ) in table
