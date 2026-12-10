"""Single versioned source of the Review Policy.

The review prompt, the linter, and the renderer derive their compatibility
rules from this module so they cannot drift. A policy change requires bumping
``POLICY_VERSION`` together with the schema and prompt versions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final

from aivony.types import (
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    Confidence,
    EvidenceTier,
    PageQuality,
    RecommendationDecision,
    ReportingGap,
    VerdictRecord,
    VerdictValue,
)

POLICY_VERSION: Final[str] = "2"
NO_MAIN_CLAIMS_REASON: Final[str] = "no_main_claims"


@dataclass(frozen=True, slots=True)
class ClaimRule:
    """Evidence standard for one claim type."""

    allowed_tiers: frozenset[EvidenceTier]
    required_basis: frozenset[BasisCode]
    fallback: VerdictValue = VerdictValue.CANNOT_ASSESS


@dataclass(frozen=True, slots=True)
class MaterialRule:
    """Classifier outcome for one manifest material type."""

    label: str
    visible: bool
    tier: EvidenceTier
    quarantine_reason: str | None = None


_DATA_TIERS: Final[frozenset[EvidenceTier]] = frozenset(
    {
        EvidenceTier.INDEPENDENT_DATA,
        EvidenceTier.AUTHOR_DATA,
        EvidenceTier.PROCESSED_DATA,
    }
)
_DESCRIPTIVE_TIERS: Final[frozenset[EvidenceTier]] = _DATA_TIERS | {
    EvidenceTier.PAPER_TABLE,
    EvidenceTier.TRANSCRIPTION,
}

CLAIM_MATRIX: dict[ClaimType, ClaimRule] = {
    ClaimType.DESCRIPTIVE: ClaimRule(
        allowed_tiers=_DESCRIPTIVE_TIERS,
        required_basis=frozenset({BasisCode.INTERNAL_CONSISTENCY, BasisCode.NONE}),
    ),
    ClaimType.PREDICTIVE: ClaimRule(
        allowed_tiers=_DATA_TIERS,
        required_basis=frozenset({BasisCode.OUT_OF_SAMPLE, BasisCode.HELD_OUT_VALIDATION}),
    ),
    ClaimType.CAUSAL: ClaimRule(
        allowed_tiers=_DATA_TIERS,
        required_basis=frozenset(
            {
                BasisCode.RANDOMIZED,
                BasisCode.INTERVENTION,
                BasisCode.ADJUSTED_OBSERVATIONAL,
            }
        ),
    ),
    ClaimType.PREVALENCE: ClaimRule(
        allowed_tiers=_DATA_TIERS,
        required_basis=frozenset({BasisCode.DENOMINATOR_AND_FRAME}),
    ),
    ClaimType.COMPARATIVE: ClaimRule(
        allowed_tiers=_DATA_TIERS,
        required_basis=frozenset({BasisCode.COMPARATOR_AND_TEST}),
    ),
    ClaimType.MECHANISTIC: ClaimRule(
        allowed_tiers=_DATA_TIERS,
        required_basis=frozenset({BasisCode.PERTURBATION_OR_ASSAY}),
    ),
    ClaimType.NOVELTY: ClaimRule(
        allowed_tiers=frozenset(),
        required_basis=frozenset(),
    ),
}

BASIS_CODES: dict[BasisCode, str] = {
    BasisCode.RANDOMIZED: "Participants or units were randomly assigned to the compared groups.",
    BasisCode.INTERVENTION: "The study manipulated the supposed cause.",
    BasisCode.ADJUSTED_OBSERVATIONAL: (
        "The study is observational and adjusts for named confounders."
    ),
    BasisCode.OUT_OF_SAMPLE: ("The model or score was evaluated on data not used to fit it."),
    BasisCode.HELD_OUT_VALIDATION: ("A held-out split or external cohort was used for validation."),
    BasisCode.DENOMINATOR_AND_FRAME: (
        "The frequency has a denominator and a described sampling frame."
    ),
    BasisCode.COMPARATOR_AND_TEST: (
        "The comparison has a control group and a statistical test with variance."
    ),
    BasisCode.PERTURBATION_OR_ASSAY: (
        "The mechanism was tested by a perturbation or a direct assay."
    ),
    BasisCode.INTERNAL_CONSISTENCY: ("The paper's own reported numbers agree; descriptive only."),
    BasisCode.NONE: (
        "No design basis; a contradiction of a reported value, or a descriptive claim."
    ),
}

CONFIDENCE_RULES: dict[str, Any] = {
    "evidence": {
        EvidenceTier.INDEPENDENT_DATA.value: Confidence.HIGH.value,
        EvidenceTier.AUTHOR_DATA.value: Confidence.HIGH.value,
        EvidenceTier.PROCESSED_DATA.value: Confidence.MEDIUM.value,
        EvidenceTier.PAPER_TABLE.value: Confidence.MEDIUM.value,
        EvidenceTier.TRANSCRIPTION.value: Confidence.LOW.value,
        EvidenceTier.NONE.value: Confidence.LOW.value,
    },
    "recommendation": {
        Confidence.LOW.value: [
            "a main claim is Contradicted",
            "a main claim has status pipeline_error or model_unavailable",
            "parse quality reports a skipped page or zero spans",
        ],
        Confidence.MEDIUM.value: [
            "no low condition matches and a main claim is not Verified",
            "all main claims are Verified but none uses independent_data or author_data",
        ],
        Confidence.HIGH.value: [
            "every main claim is Verified",
            "at least one main claim uses independent_data or author_data",
            "no main claim is Contradicted and no pipeline error affects a main claim",
        ],
    },
}

CONFIDENCE_PERCENT_BANDS: Final[tuple[tuple[int, int, Confidence], ...]] = (
    (0, 39, Confidence.LOW),
    (40, 69, Confidence.MEDIUM),
    (70, 100, Confidence.HIGH),
)
CONFIDENCE_FALLBACK_PERCENT: Final[dict[Confidence, int]] = {
    Confidence.LOW: 20,
    Confidence.MEDIUM: 55,
    Confidence.HIGH: 85,
}

RECOMMENDATION_RULES: list[dict[str, Any]] = [
    {
        "order": 1,
        "decision": RecommendationDecision.REJECT.value,
        "when": "the central claim is Contradicted",
    },
    {
        "order": 2,
        "decision": RecommendationDecision.MAJOR_REVISION.value,
        "when": (
            "any main claim is Contradicted, any key analysis is Cannot be assessed, "
            "or any main claim is Cannot be assessed"
        ),
    },
    {
        "order": 3,
        "decision": RecommendationDecision.MINOR_REVISION.value,
        "when": (
            "no main claim is Contradicted or Cannot be assessed and the only gaps "
            "are reporting gaps"
        ),
    },
    {
        "order": 4,
        "decision": RecommendationDecision.ACCEPT.value,
        "when": "every main claim is Verified",
    },
    {
        "order": 5,
        "decision": None,
        "when": "no main claim was extracted; the paper is failed with no_main_claims",
    },
]

MATERIAL_TYPE_MAP: dict[str, MaterialRule] = {
    "Article PDF": MaterialRule(
        label="paper",
        visible=True,
        tier=EvidenceTier.PAPER_TABLE,
    ),
    "Correction PDF": MaterialRule(
        label="correction",
        visible=False,
        tier=EvidenceTier.NONE,
        quarantine_reason="prohibited_type",
    ),
    "Extract from publication": MaterialRule(
        label="transcription",
        visible=True,
        tier=EvidenceTier.TRANSCRIPTION,
    ),
    "Author workbook": MaterialRule(
        label="data",
        visible=True,
        tier=EvidenceTier.AUTHOR_DATA,
    ),
    "Author supplementary table": MaterialRule(
        label="data",
        visible=True,
        tier=EvidenceTier.AUTHOR_DATA,
    ),
    "Processed study data": MaterialRule(
        label="data",
        visible=True,
        tier=EvidenceTier.PROCESSED_DATA,
    ),
    "Data documentation": MaterialRule(
        label="metadata",
        visible=True,
        tier=EvidenceTier.NONE,
    ),
    "Supplement PDF": MaterialRule(
        label="supplement",
        visible=True,
        tier=EvidenceTier.PAPER_TABLE,
    ),
}

_REFERENCE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:table|tab\.?|figure|fig\.?|section|sec\.?|equation|eq\.?|appendix|"
    r"step|chapter|part|page|pp?\.|line|row|col(?:umn)?|version|v)"
    r"\s*#?\s*[A-Z]?\d+(?:[.\-\u2013]\d+)*",
    re.IGNORECASE,
)
_SECTION_SIGN_RE: Final[re.Pattern[str]] = re.compile(r"\u00a7\s*\d+(?:\.\d+)*")
_CITATION_RE: Final[re.Pattern[str]] = re.compile(r"\[\s*\d+(?:\s*[,;\u2013-]\s*\d+)*\s*\]")
_YEAR_RE: Final[re.Pattern[str]] = re.compile(r"(?:18|19|20)\d{2}")
_SMALL_COUNT_RE: Final[re.Pattern[str]] = re.compile(r"\d{1,2}")

NUMERIC_LITERAL_ALLOWLIST: tuple[re.Pattern[str], ...] = (
    _REFERENCE_RE,
    _SECTION_SIGN_RE,
    _CITATION_RE,
    _YEAR_RE,
    _SMALL_COUNT_RE,
)

_EVIDENCE_CONFIDENCE: dict[EvidenceTier, Confidence] = {
    EvidenceTier.INDEPENDENT_DATA: Confidence.HIGH,
    EvidenceTier.AUTHOR_DATA: Confidence.HIGH,
    EvidenceTier.PROCESSED_DATA: Confidence.MEDIUM,
    EvidenceTier.PAPER_TABLE: Confidence.MEDIUM,
    EvidenceTier.TRANSCRIPTION: Confidence.LOW,
    EvidenceTier.NONE: Confidence.LOW,
}


def verified_allowed(
    claim_type: ClaimType,
    tier: EvidenceTier,
    basis: BasisCode,
) -> bool:
    """Whether the policy matrix allows ``Verified`` for this combination."""
    rule = CLAIM_MATRIX[claim_type]
    return tier in rule.allowed_tiers and basis in rule.required_basis


def evidence_confidence(tier: EvidenceTier) -> Confidence:
    """Map an evidence tier to its per-claim confidence level."""
    return _EVIDENCE_CONFIDENCE[tier]


def recommendation_for(
    claims: list[Claim],
    verdicts: dict[str, VerdictRecord],
    key_analyses: list[CheckResult],
    reporting_gaps: list[ReportingGap] | None = None,
) -> RecommendationDecision | None:
    """Apply the ordered recommendation rules and return the first match.

    ``None`` means no main claim was extracted; the dossier must then be a
    ``failed`` system record with reason ``no_main_claims``. A main claim
    without a verdict, or with a non-ok status, is treated as
    ``Cannot be assessed``.

    ``reporting_gaps`` is optional because the frozen v1 signature only passes
    claims, verdicts, and key analyses; when it is omitted the function cannot
    observe gaps and therefore returns ``Accept`` for all-verified papers.
    """
    mains = [claim for claim in claims if claim.is_main]
    if not mains:
        return None

    central = next((claim for claim in claims if claim.is_central), None)
    if central is not None and _effective_value(central, verdicts) is VerdictValue.CONTRADICTED:
        return RecommendationDecision.REJECT

    main_values = [_effective_value(claim, verdicts) for claim in mains]
    if any(value is VerdictValue.CONTRADICTED for value in main_values):
        return RecommendationDecision.MAJOR_REVISION
    if any(check.status is not CheckStatus.OK for check in key_analyses):
        return RecommendationDecision.MAJOR_REVISION
    if any(value is not VerdictValue.VERIFIED for value in main_values):
        return RecommendationDecision.MAJOR_REVISION

    if reporting_gaps:
        return RecommendationDecision.MINOR_REVISION
    return RecommendationDecision.ACCEPT


def recommendation_confidence(
    claims: list[Claim],
    verdicts: dict[str, VerdictRecord],
    parse_quality: list[PageQuality],
) -> Confidence:
    """Return the lowest matching recommendation confidence level."""
    mains = [claim for claim in claims if claim.is_main]

    low = any(
        claim.status is not ClaimStatus.OK
        or (
            verdicts.get(claim.id) is not None
            and verdicts[claim.id].value is VerdictValue.CONTRADICTED
        )
        for claim in mains
    )
    if low:
        return Confidence.LOW
    if any(page.skipped_reason is not None or page.chars == 0 for page in parse_quality):
        return Confidence.LOW
    if not mains:
        return Confidence.LOW

    all_verified = all(
        verdicts.get(claim.id) is not None and verdicts[claim.id].value is VerdictValue.VERIFIED
        for claim in mains
    )
    if all_verified:
        has_strong_tier = any(
            ref.tier in {EvidenceTier.INDEPENDENT_DATA, EvidenceTier.AUTHOR_DATA}
            for claim in mains
            for ref in verdicts[claim.id].evidence_refs
        )
        if has_strong_tier:
            return Confidence.HIGH
    return Confidence.MEDIUM


def confidence_level(percent: int) -> Confidence:
    """Return the level for an integer 0..100; raise ValueError outside it."""
    if not 0 <= percent <= 100:
        raise ValueError(f"confidence percent must be between 0 and 100, got {percent}")
    for start, end, level in CONFIDENCE_PERCENT_BANDS:
        if start <= percent <= end:
            return level
    raise ValueError(f"no confidence band covers percent {percent}")


def confidence_percent_cap(level: Confidence) -> int:
    """Return the maximum percent allowed for a level: low 39, medium 69, high 100."""
    for _start, end, band_level in CONFIDENCE_PERCENT_BANDS:
        if band_level is level:
            return end
    raise ValueError(f"unknown confidence level: {level!r}")


def capped_recommendation_confidence(
    percent: int | None,
    level: Confidence,
) -> tuple[int, Confidence]:
    """Cap a reviewer percent to the level; None becomes the cap.

    Returns the effective percent and its derived level.
    """
    cap = confidence_percent_cap(level)
    value = cap if percent is None else min(percent, cap)
    return value, confidence_level(value)


def is_allowed_numeric_literal(token: str) -> bool:
    """Whether a numeric literal is an allowed non-result reference.

    Allowed literals are years, table/figure/section/line references, citation
    brackets, and small non-result counts. Reported values with decimals,
    percentages, or thousands separators are not allowed in model prose.
    """
    text = token.strip()
    if not text:
        return False
    return any(pattern.fullmatch(text) for pattern in NUMERIC_LITERAL_ALLOWLIST)


def render_policy_table() -> str:
    """Render the compact policy table embedded in the review prompt."""
    lines: list[str] = [
        "| Claim type | Allowed tiers for Verified | Required basis code |",
        "| --- | --- | --- |",
    ]
    for claim_type in ClaimType:
        rule = CLAIM_MATRIX[claim_type]
        tiers = ", ".join(tier.value for tier in EvidenceTier if tier in rule.allowed_tiers)
        basis = ", ".join(code.value for code in BasisCode if code in rule.required_basis)
        lines.append(f"| `{claim_type.value}` | {tiers or '(none)'} | {basis or '(none)'} |")
    lines.extend(
        [
            "",
            (
                "Evidence confidence: independent_data/author_data = high; "
                "processed_data/paper_table = medium; transcription/none = low."
            ),
            (
                "Recommendation order: Reject if the central claim is Contradicted; "
                "Major revision if any main claim is Contradicted or Cannot be assessed, "
                "or a key analysis Cannot be assessed; Minor revision if only reporting "
                "gaps remain; Accept if every main claim is Verified."
            ),
            (
                "Recommendation confidence is an integer 0-100 chosen by the reviewer; "
                "the level is derived: low 0-39, medium 40-69, high 70-100."
            ),
        ]
    )
    return "\n".join(lines)


def _effective_value(claim: Claim, verdicts: dict[str, VerdictRecord]) -> VerdictValue:
    """Resolve a claim's verdict, degrading missing or failed claims to non-assessable."""
    if claim.status is not ClaimStatus.OK:
        return VerdictValue.CANNOT_ASSESS
    verdict = verdicts.get(claim.id)
    if verdict is None:
        return VerdictValue.CANNOT_ASSESS
    return verdict.value
