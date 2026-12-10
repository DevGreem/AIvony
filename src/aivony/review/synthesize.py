"""Deterministic policy synthesis after the model review.

The reviewer proposes verdicts, evidence confidence, and a recommendation. This
pass applies the versioned Review Policy to the structured record: it downgrades
``Verified`` verdicts without a matrix row, infers the conservative descriptive
basis when the reviewer omitted it, recomputes evidence confidence from the
cited tiers, and, when a main claim's verdict value changes or a new gap appears,
recomputes the recommendation and replaces an overtaken summary. It never calls
a model, adds evidence, changes a claim type, or fabricates a check. Every change
is recorded under ``metadata["synthesis"]`` (and an inferred basis under
``metadata["basis_fallback"]``) so the transformation is auditable, and a second
pass over the result makes no further changes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final, Protocol, cast

import aivony.policy as policy_module
from aivony.types import (
    BasisCode,
    CheckResult,
    Claim,
    ClaimType,
    ClaimVerdict,
    Confidence,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    GapType,
    PageQuality,
    PaperStatus,
    Question,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    SourceKind,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)

from .prompt import PolicyModule

_TIER_ORDER: Final[tuple[EvidenceTier, ...]] = (
    EvidenceTier.INDEPENDENT_DATA,
    EvidenceTier.AUTHOR_DATA,
    EvidenceTier.PROCESSED_DATA,
    EvidenceTier.PAPER_TABLE,
    EvidenceTier.TRANSCRIPTION,
    EvidenceTier.NONE,
)
_CONFIDENCE_ORDER: Final[dict[Confidence, int]] = {
    Confidence.LOW: 0,
    Confidence.MEDIUM: 1,
    Confidence.HIGH: 2,
}

_SYNTHESIS_SUMMARY: Final[str] = (
    "Under the review policy, one or more main claims cannot be assessed with the "
    "evidence available, so the dossier does not support accepting the paper as it "
    "stands. The structured verdicts, evidence references, and reporting gaps record "
    "which claims fell short and why."
)
_RECOMMENDATION_RATIONALE: Final[str] = (
    "Synthesized: one or more main claims could not be assessed under the evidence "
    "matrix; the recommendation follows the policy."
)
_GENERAL_RATIONALE: Final[str] = (
    "Synthesized: the evidence confidence or the reporting gaps changed under the "
    "policy; the recommendation follows the policy."
)
_CONFIDENCE_REASON: Final[str] = "confidence_recomputed"
_POLICY_FALLBACK_SOURCE: Final[str] = "policy_fallback"
_POLICY_FALLBACK_RATIONALE: Final[str] = (
    "The reviewer response omitted a recommendation; the review policy computed this "
    "decision from the recorded verdicts and gaps."
)

_GAP_TEXT_BY_REASON: Final[dict[VerdictReason, str]] = {
    VerdictReason.NO_EVIDENCE: (
        "The reviewer marked this claim as Verified without citing any evidence, so the "
        "policy cannot assess it."
    ),
    VerdictReason.VISION_TRANSCRIPTION_ONLY: (
        "The only evidence cited for this claim is a vision transcription, which the "
        "policy does not accept as sole support."
    ),
    VerdictReason.INFERENCE_STANDARD_NOT_MET: (
        "The cited evidence does not meet the policy evidence standard for this claim "
        "type, so the claim cannot be assessed."
    ),
}


class SynthesisPolicy(PolicyModule, Protocol):
    """The policy API the synthesis pass needs beyond prompt rendering."""

    CONFIDENCE_FALLBACK_PERCENT: dict[Confidence, int]

    def verified_allowed(
        self,
        claim_type: ClaimType,
        tier: EvidenceTier,
        basis: BasisCode,
    ) -> bool:
        """Whether the matrix allows ``Verified`` for this combination."""
        ...

    def evidence_confidence(self, tier: EvidenceTier) -> Confidence:
        """Map an evidence tier to its per-claim confidence level."""
        ...

    def recommendation_for(
        self,
        claims: list[Claim],
        verdicts: dict[str, VerdictRecord],
        key_analyses: list[CheckResult],
        reporting_gaps: list[ReportingGap] | None = None,
    ) -> RecommendationDecision | None:
        """Apply the ordered recommendation rules."""
        ...

    def recommendation_confidence(
        self,
        claims: list[Claim],
        verdicts: dict[str, VerdictRecord],
        parse_quality: list[PageQuality],
    ) -> Confidence:
        """Return the recommendation confidence for the record."""
        ...

    def confidence_level(self, percent: int) -> Confidence:
        """Return the level derived from an integer percentage."""
        ...

    def confidence_percent_cap(self, level: Confidence) -> int:
        """Return the maximum percentage allowed for a level."""
        ...

    def capped_recommendation_confidence(
        self,
        percent: int | None,
        level: Confidence,
    ) -> tuple[int, Confidence]:
        """Cap a reviewer percentage to a level and return the effective pair."""
        ...


@dataclass(frozen=True, slots=True)
class _Change:
    """One claim whose verdict or evidence confidence synthesis rewrote."""

    claim_id: str
    prior_value: VerdictValue
    new_value: VerdictValue
    prior_confidence: Confidence
    new_confidence: Confidence
    reason: str
    downgraded: bool


def synthesize(record: DossierRecord, policy: PolicyModule | None = None) -> DossierRecord:
    """Apply the Review Policy to a reviewed record without calling a model.

    Matrix-invalid ``Verified`` verdicts become ``Cannot be assessed`` with a
    policy reason code, except that a descriptive claim whose omitted basis has
    a single safe value records ``internal_consistency`` instead. Evidence
    confidence is mapped from the cited tiers; a main-claim verdict value change
    or a new gap recomputes the recommendation and, for a value change, replaces
    the summary. A confidence-only change is audited but touches neither the
    recommendation nor the summary. Resolvable
    evidence references are kept so the downgrade stays auditable, and each
    downgraded claim gets a reporting gap. A recommendation the reviewer omitted
    (``metadata["recommendation_source"] == "policy_fallback"``) is always
    recomputed from the final record so it stays consistent with the verdicts
    and gaps the linter evaluates. The input record is frozen: a record without
    changes is returned as is, and the transform is idempotent.

    Args:
        record: the dossier produced by the reviewer.
        policy: the policy module to apply; defaults to the versioned one.

    Returns:
        The same record when nothing changed, otherwise a copy with the
        synthesized verdicts, gaps, recommendation, summary, and audit metadata.
    """
    active = _active_policy(policy)
    if record.status is not PaperStatus.OK:
        return record
    policy_fallback = record.metadata.get("recommendation_source") == _POLICY_FALLBACK_SOURCE

    claims = {claim.id: claim for claim in record.main_claims}
    main_ids = {claim.id for claim in record.main_claims if claim.is_main}
    gaps: list[ReportingGap] = list(record.reporting_gaps)
    new_gaps: list[ReportingGap] = []
    changes: list[_Change] = []
    basis_fallbacks: list[dict[str, str]] = []
    entries: list[ClaimVerdict] = []

    for entry in record.evidence_check:
        prior = entry.verdict
        verdict, downgraded, inferred = _synthesized_verdict(prior, entry.claim_id, claims, active)
        if inferred is not None:
            basis_fallbacks.append(
                {
                    "claim_id": entry.claim_id,
                    "prior_basis": prior.basis_code.value,
                    "new_basis": inferred.value,
                }
            )
        confidence = _expected_confidence(verdict.evidence_refs, active)
        if confidence is not verdict.evidence_confidence:
            verdict = verdict.model_copy(
                update={
                    "evidence_confidence": confidence,
                    "evidence_confidence_rationale": _confidence_rationale(
                        verdict.evidence_refs, active, confidence
                    ),
                }
            )
        entries.append(ClaimVerdict(claim_id=entry.claim_id, verdict=verdict))
        if verdict == prior:
            continue
        if inferred is not None and _basis_only_change(prior, verdict):
            # The inferred basis is audited under ``basis_fallback``; it does not
            # alter the verdict, its confidence, or the summary.
            continue
        changes.append(
            _Change(
                claim_id=entry.claim_id,
                prior_value=prior.value,
                new_value=verdict.value,
                prior_confidence=prior.evidence_confidence,
                new_confidence=verdict.evidence_confidence,
                reason=(
                    verdict.reason_code.value
                    if verdict.value is not prior.value
                    else _CONFIDENCE_REASON
                ),
                downgraded=downgraded,
            )
        )
        if downgraded:
            gap = ReportingGap(
                id=_next_gap_id(gaps),
                gap_type=GapType.MISSING_INFORMATION,
                text=_GAP_TEXT_BY_REASON[verdict.reason_code],
                basis_refs=_gap_basis_refs(entry.claim_id, verdict.evidence_refs),
                inference=False,
            )
            gaps.append(gap)
            new_gaps.append(gap)

    new_questions = _questions_from_gaps(gaps, record.questions)
    questions = [*record.questions, *(question for _, question in new_questions)]
    if not changes and not new_questions and not basis_fallbacks:
        if not policy_fallback:
            return record
        if _fallback_recommendation(record, entries, gaps, active) == record.recommendation:
            # The previous pass already wrote this fallback and its audit
            # metadata; a second pass must not replace it.
            return record

    main_value_changed = bool(
        {change.claim_id for change in changes if change.prior_value is not change.new_value}
        & main_ids
    )
    main_downgraded = any(change.downgraded and change.claim_id in main_ids for change in changes)

    recommendation = record.recommendation
    recommendation_recomputed = False
    recommendation_confidence: dict[str, Any] | None = None
    if policy_fallback:
        recomputed = _fallback_recommendation(record, entries, gaps, active)
        if recomputed is not None:
            recommendation = recomputed
            recommendation_confidence = _recommendation_confidence_metadata(
                record.recommendation, recomputed, active
            )
    elif recommendation is not None and (main_value_changed or new_gaps):
        recomputed = _recompute_recommendation(
            record,
            entries,
            gaps,
            changes,
            new_gaps,
            main_ids,
            main_downgraded,
            active,
        )
        if recomputed is not None:
            recommendation = recomputed
            recommendation_recomputed = True
            recommendation_confidence = _recommendation_confidence_metadata(
                record.recommendation, recomputed, active
            )

    summary = _SYNTHESIS_SUMMARY if main_value_changed else record.summary

    metadata: dict[str, Any] = dict(record.metadata)
    if basis_fallbacks:
        metadata["basis_fallback"] = {
            "claim_ids": [item["claim_id"] for item in basis_fallbacks],
            "changes": basis_fallbacks,
        }
    synthesis: dict[str, Any] = {
        "policy_version": active.POLICY_VERSION,
        "changed_claims": [
            {
                "claim_id": change.claim_id,
                "prior_value": change.prior_value.value,
                "new_value": change.new_value.value,
                "prior_confidence": change.prior_confidence.value,
                "new_confidence": change.new_confidence.value,
                "reason": change.reason,
            }
            for change in changes
        ],
        "summary_regenerated": main_value_changed,
        "recommendation_recomputed": recommendation_recomputed,
        "questions_added": [gap_id for gap_id, _ in new_questions],
    }
    if recommendation_confidence is not None:
        synthesis["recommendation_confidence"] = recommendation_confidence
    metadata["synthesis"] = synthesis

    return record.model_copy(
        update={
            "summary": summary,
            "evidence_check": entries,
            "reporting_gaps": gaps,
            "questions": questions,
            "recommendation": recommendation,
            "metadata": metadata,
        }
    )


def _active_policy(policy: PolicyModule | None) -> SynthesisPolicy:
    """Return the injected policy or the versioned default module."""
    return cast(SynthesisPolicy, policy_module if policy is None else policy)


def _synthesized_verdict(
    verdict: VerdictRecord,
    claim_id: str,
    claims: dict[str, Claim],
    policy: SynthesisPolicy,
) -> tuple[VerdictRecord, bool, BasisCode | None]:
    """Apply the matrix to a ``Verified`` verdict, inferring an omitted basis.

    Returns the (possibly rewritten) verdict, whether it was downgraded, and the
    inferred basis when the reviewer omitted one. A ``Contradicted`` verdict is
    left for the review and linter rules, and a ``Cannot be assessed`` verdict is
    already at the policy floor.
    """
    if verdict.value is not VerdictValue.VERIFIED:
        return verdict, False, None
    if not verdict.evidence_refs:
        return _downgraded(verdict, VerdictReason.NO_EVIDENCE, keep_refs=False), True, None
    if all(
        reference.source_kind is SourceKind.VISION_TRANSCRIPTION
        for reference in verdict.evidence_refs
    ):
        return (
            _downgraded(
                verdict,
                VerdictReason.VISION_TRANSCRIPTION_ONLY,
                keep_refs=True,
            ),
            True,
            None,
        )
    claim = claims.get(claim_id)
    if claim is None or claim.claim_type is None:
        # Without a final claim type the linter has no matrix row to compare.
        return verdict, False, None
    inferred = _inferred_basis(claim, verdict, policy)
    if inferred is not None:
        return verdict.model_copy(update={"basis_code": inferred}), False, inferred
    tier = _strongest_tier(verdict.evidence_refs)
    if tier is None or policy.verified_allowed(claim.claim_type, tier, verdict.basis_code):
        return verdict, False, None
    return (
        _downgraded(
            verdict,
            VerdictReason.INFERENCE_STANDARD_NOT_MET,
            keep_refs=True,
        ),
        True,
        None,
    )


def _inferred_basis(
    claim: Claim,
    verdict: VerdictRecord,
    policy: SynthesisPolicy,
) -> BasisCode | None:
    """Return a conservative matrix-valid basis for a ``Verified`` claim.

    Only a descriptive claim supported by the paper's own table or by a
    transcription has a single safe basis (``internal_consistency``). Other claim
    types keep the historical downgrade path because the matrix allows several
    bases and inferring one would be a guess.
    """
    if verdict.basis_code is not BasisCode.NONE:
        return None
    if claim.claim_type is not ClaimType.DESCRIPTIVE:
        return None
    tier = _strongest_non_vision_tier(verdict.evidence_refs)
    if tier is None or tier not in {EvidenceTier.PAPER_TABLE, EvidenceTier.TRANSCRIPTION}:
        return None
    if not any(
        reference.matches_claim is True
        and reference.tier is tier
        and reference.source_kind is not SourceKind.VISION_TRANSCRIPTION
        for reference in verdict.evidence_refs
    ):
        return None
    if not policy.verified_allowed(claim.claim_type, tier, BasisCode.INTERNAL_CONSISTENCY):
        return None
    return BasisCode.INTERNAL_CONSISTENCY


def _strongest_non_vision_tier(references: list[EvidenceRef]) -> EvidenceTier | None:
    """Return the strongest tier among the non-vision references."""
    return _strongest_tier(
        [
            reference
            for reference in references
            if reference.source_kind is not SourceKind.VISION_TRANSCRIPTION
        ]
    )


def _basis_only_change(prior: VerdictRecord, current: VerdictRecord) -> bool:
    """Whether ``current`` differs from ``prior`` only in its basis code."""
    return prior.model_copy(update={"basis_code": current.basis_code}) == current


def _downgraded(
    verdict: VerdictRecord,
    reason: VerdictReason,
    *,
    keep_refs: bool,
) -> VerdictRecord:
    """Rewrite a verdict to a non-assessable one, dropping conflict references.

    A ``Cannot be assessed`` verdict with conflict references would need the
    evidence_conflicts reason and a documented-problem gap; a matrix downgrade
    is not a contradiction, so conflict references are dropped and the
    non-conflict references kept for audit.
    """
    references = (
        [reference for reference in verdict.evidence_refs if reference.matches_claim is not False]
        if keep_refs
        else []
    )
    return verdict.model_copy(
        update={
            "value": VerdictValue.CANNOT_ASSESS,
            "reason_code": reason,
            "basis_code": BasisCode.NONE,
            "evidence_refs": references,
        }
    )


def _expected_confidence(references: list[EvidenceRef], policy: SynthesisPolicy) -> Confidence:
    """Return the lowest confidence implied by the cited evidence tiers."""
    if not references:
        return policy.evidence_confidence(EvidenceTier.NONE)
    levels = [policy.evidence_confidence(reference.tier) for reference in references]
    return min(levels, key=lambda level: _CONFIDENCE_ORDER[level])


def _confidence_rationale(
    references: list[EvidenceRef],
    policy: SynthesisPolicy,
    confidence: Confidence,
) -> str:
    """Build the deterministic tier-to-confidence rationale for a rewrite."""
    if not references:
        return f"Synthesized: no cited evidence maps to {confidence.value} confidence."
    tier = next(
        reference.tier
        for reference in references
        if policy.evidence_confidence(reference.tier) is confidence
    )
    return f"Synthesized: the cited {tier.value} evidence maps to {confidence.value} confidence."


def _strongest_tier(references: list[EvidenceRef]) -> EvidenceTier | None:
    """Return the strongest evidence tier cited by a verdict."""
    for tier in _TIER_ORDER:
        if any(reference.tier is tier for reference in references):
            return tier
    return None


def _gap_basis_refs(claim_id: str, references: list[EvidenceRef]) -> list[str]:
    """Return the claim id followed by the distinct evidence span ids."""
    values = [claim_id, *(reference.span_id for reference in references)]
    return list(dict.fromkeys(values))


def _next_gap_id(gaps: list[ReportingGap]) -> str:
    """Return the first unused ``GS<n>`` gap identifier."""
    used = {gap.id for gap in gaps}
    index = 1
    while f"GS{index}" in used:
        index += 1
    return f"GS{index}"


def _questions_from_gaps(
    gaps: list[ReportingGap],
    existing: list[Question],
) -> list[tuple[str, Question]]:
    """Derive one author question per missing-information gap.

    A question already referencing the gap id is reused. The returned pairs
    carry the gap id for the synthesis audit. Only missing-information gaps
    produce questions; documented problems are not questions.
    """
    referenced = {ref for question in existing for ref in question.basis_refs}
    added: list[tuple[str, Question]] = []
    for gap in gaps:
        if gap.gap_type is not GapType.MISSING_INFORMATION:
            continue
        if gap.id in referenced:
            continue
        question = Question(
            text=(
                "Can the authors provide the evidence described in reporting gap "
                f"{gap.id}? {gap.text}"
            ),
            basis_refs=list(dict.fromkeys([gap.id, *gap.basis_refs])),
            inference=False,
        )
        added.append((gap.id, question))
    return added


def _fallback_recommendation(
    record: DossierRecord,
    entries: list[ClaimVerdict],
    gaps: list[ReportingGap],
    policy: SynthesisPolicy,
) -> Recommendation | None:
    """Recompute a policy-derived recommendation from the final record.

    ``apply_checks`` runs before synthesis, so the final verdicts already carry
    every check outcome that can change a decision. Passing the raw checks again
    would double-count them and could disagree with the linter, which evaluates
    the same final verdicts and gaps.
    """
    verdicts = {entry.claim_id: entry.verdict for entry in entries}
    decision = policy.recommendation_for(record.main_claims, verdicts, [], gaps)
    if decision is None:
        return None
    basis_refs = [claim.id for claim in record.main_claims if claim.is_main]
    if not basis_refs:
        basis_refs = [claim.id for claim in record.main_claims]
    level = policy.recommendation_confidence(
        record.main_claims,
        verdicts,
        record.parse_quality,
    )
    percent = policy.CONFIDENCE_FALLBACK_PERCENT[level]
    return Recommendation(
        decision=decision,
        confidence=policy.confidence_level(percent),
        confidence_percent=percent,
        rationale=_POLICY_FALLBACK_RATIONALE,
        basis_refs=basis_refs,
    )


def _recompute_recommendation(
    record: DossierRecord,
    entries: list[ClaimVerdict],
    gaps: list[ReportingGap],
    changes: list[_Change],
    new_gaps: list[ReportingGap],
    main_ids: set[str],
    main_downgraded: bool,
    policy: SynthesisPolicy,
) -> Recommendation | None:
    """Recompute the recommendation after a main change or a new gap.

    A new reporting gap can also change the policy outcome (an all-verified
    paper moves from Accept to Minor revision), so it triggers a recomputation
    even when the downgraded claim is not a main one.
    """
    verdicts = {entry.claim_id: entry.verdict for entry in entries}
    decision = policy.recommendation_for(record.main_claims, verdicts, [], gaps)
    if decision is None:
        return None
    level = policy.recommendation_confidence(
        record.main_claims,
        verdicts,
        record.parse_quality,
    )
    prior_percent = (
        None if record.recommendation is None else record.recommendation.confidence_percent
    )
    percent, level = policy.capped_recommendation_confidence(prior_percent, level)
    changed_main = [change.claim_id for change in changes if change.claim_id in main_ids]
    basis_refs = list(dict.fromkeys([*changed_main, *(gap.id for gap in new_gaps)]))
    return Recommendation(
        decision=decision,
        confidence=level,
        confidence_percent=percent,
        rationale=_RECOMMENDATION_RATIONALE if main_downgraded else _GENERAL_RATIONALE,
        basis_refs=basis_refs,
    )


def _recommendation_confidence_metadata(
    prior: Recommendation | None,
    current: Recommendation,
    policy: SynthesisPolicy,
) -> dict[str, Any] | None:
    """Record a reviewer percentage cap when synthesis changes the percentage."""
    prior_percent = None if prior is None else prior.confidence_percent
    new_percent = current.confidence_percent
    if prior_percent is None or new_percent is None or new_percent == prior_percent:
        return None
    return {
        "prior_percent": prior_percent,
        "new_percent": new_percent,
        "cap": policy.confidence_percent_cap(current.confidence),
    }


__all__ = ["synthesize"]
