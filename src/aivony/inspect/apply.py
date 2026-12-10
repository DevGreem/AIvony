"""Apply inspected check results to a dossier record.

``apply_checks`` is deterministic and pure: it resolves each check's locator
against the visible spans, materializes an :class:`EvidenceRef` when the result
is valid, and applies the support, contradiction, or cannot-assess rule. A
result that cannot be resolved is kept in the data/code section as ``failed``
and never changes a verdict. A non-ok supplementary check does not downgrade a
``Verified`` claim whose cited evidence already satisfies the matrix; the check
is recorded under ``metadata["checks"]["not_applied_due_to_existing_evidence"]``.
Every main-verdict change is recorded in ``metadata["checks"]`` (including the
prior verdict) and marks confidence stale. A recomputed recommendation keeps the
reviewer's confidence percentage and records any cap under
``metadata["checks"]["recommendation_confidence"]``.
"""

from __future__ import annotations

from typing import Any, Final, cast

import aivony.policy as policy_module
from aivony.types import (
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimType,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    GapType,
    PaperStatus,
    Recommendation,
    ReportingGap,
    SourceKind,
    Span,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
    locator_stable_str,
)

_STRONG_TIERS: Final[frozenset[EvidenceTier]] = frozenset(
    {
        EvidenceTier.INDEPENDENT_DATA,
        EvidenceTier.AUTHOR_DATA,
        EvidenceTier.PROCESSED_DATA,
    }
)
_CONFIDENCE_ORDER: Final[dict[Confidence, int]] = {
    Confidence.LOW: 0,
    Confidence.MEDIUM: 1,
    Confidence.HIGH: 2,
}
_DOWNGRADE_REASON: Final[dict[CheckStatus, VerdictReason]] = {
    CheckStatus.NOT_RUN: VerdictReason.NO_EVIDENCE,
    CheckStatus.NO_TEMPLATE: VerdictReason.NO_EVIDENCE,
    CheckStatus.FAILED: VerdictReason.EVIDENCE_UNREADABLE,
    CheckStatus.EXECUTION_DISABLED: VerdictReason.EXECUTION_DISABLED,
}
_SUPPORT_RATIONALE: Final[str] = (
    "A data or code check reproduced the reported value; the cited evidence supports the claim."
)
_CONTRADICTION_RATIONALE: Final[str] = (
    "A data or code check recomputed a value that conflicts with the claim."
)
_DOWNGRADE_RATIONALE: Final[str] = (
    "A data or code check did not complete, so the claim cannot be assessed "
    "from the supplied material."
)
_CONTRADICTION_SUMMARY: Final[str] = (
    "Under the review policy, a data or code check contradicts a main claim, so "
    "the dossier does not support accepting the paper as it stands."
)
_CANNOT_ASSESS_SUMMARY: Final[str] = (
    "Under the review policy, a main claim depends on a data or code check that could "
    "not be completed, so the dossier does not support accepting the paper as it stands."
)
_RECOMMENDATION_RATIONALE: Final[str] = (
    "Data or code checks changed a main verdict; the recommendation follows the policy."
)
_GAP_RATIONALE: Final[str] = (
    "Data or code checks recorded a data-integrity finding; the recommendation follows the policy."
)
_EVIDENCE_RATIONALE: Final[str] = (
    "Data or code checks added supporting evidence; the recommendation follows the policy."
)
_LEGACY_NO_CHECKS_NOTE: Final[str] = (
    "Execution is disabled by the run manifest; no data or code check was run."
)
_EXECUTION_NOTE_WITH_CHECKS: Final[str] = (
    "Execution is disabled by the run manifest; no code was executed."
)


def apply_checks(
    record: DossierRecord,
    checks: list[CheckResult],
    spans_by_id: dict[str, Span],
) -> DossierRecord:
    """Attach check results and apply their verdict effects to ``record``.

    A check changes a verdict only when its status is ``ok``, it carries a valid
    tier and basis code, and its locator resolves to a visible stored span whose
    text hash matches. A non-ok check that a claim depends on downgrades that
    claim to ``Cannot be assessed``; a claim whose existing citation already
    satisfies the matrix keeps its verdict and the check is logged as not
    applied. A contradiction becomes a scientific ``Contradicted`` only for
    author, processed, or independent data; a weaker tier leaves the verdict in
    place and records a data-integrity gap.

    Applying the same checks twice returns the record unchanged.
    """
    if record.status is not PaperStatus.OK or not checks:
        return record

    check_ids = [check.check_id for check in checks]
    previous = record.metadata.get("checks")
    if (
        isinstance(previous, dict)
        and cast(dict[str, Any], previous).get("applied_ids") == check_ids
    ):
        return record

    not_applied: list[dict[str, str]] = []

    by_locator: dict[str, Span] = {
        locator_stable_str(span.to_locator()): span for span in spans_by_id.values() if span.visible
    }
    claims: dict[str, Claim] = {claim.id: claim for claim in record.main_claims}
    verdicts: dict[str, VerdictRecord] = {
        entry.claim_id: entry.verdict for entry in record.evidence_check
    }
    gaps: list[ReportingGap] = list(record.reporting_gaps)
    resolved_checks: list[CheckResult] = []
    verdict_changes: list[dict[str, Any]] = []
    evidence_added: list[str] = []
    new_gaps: list[str] = []
    downgraded_claims: set[str] = set()
    main_changed = False
    main_downgraded = False

    for check in checks:
        effective, originated_ok = _resolve_check(check, by_locator)
        resolved_checks.append(effective)
        claim = claims.get(effective.claim_id)
        verdict = verdicts.get(effective.claim_id)
        if claim is None or verdict is None:
            continue

        if effective.status is CheckStatus.OK and effective.evidence_ref is not None:
            matched = bool(effective.inputs.get("match", False))
            if matched:
                supported = _support(effective, claim, verdict)
                if supported is not None and supported != verdict:
                    verdicts[claim.id] = supported
                    evidence_added.append(claim.id)
                    if claim.is_main and supported.value is not verdict.value:
                        main_changed = True
                        verdict_changes.append(
                            _verdict_change(claim.id, verdict, supported, effective.check_id)
                        )
            else:
                contradicted = _contradict(effective, claim, verdict)
                if contradicted is not None and contradicted != verdict:
                    verdicts[claim.id] = contradicted
                    if claim.is_main:
                        main_changed = True
                        verdict_changes.append(
                            _verdict_change(claim.id, verdict, contradicted, effective.check_id)
                        )
                gap = _documented_gap(effective, gaps)
                if gap is not None:
                    gaps.append(gap)
                    new_gaps.append(gap.id)
            continue

        if originated_ok:
            # An ``ok`` result whose locator did not resolve cannot change a
            # verdict; it is kept as failed for audit only.
            continue

        if _has_matrix_support(claim, verdict):
            # A supplementary check that did not run cannot overturn evidence the
            # reviewer already cited and the matrix already accepts. Keep the
            # verdict, record the check as not applied, and add no gap.
            not_applied.append(
                {
                    "claim_id": claim.id,
                    "check_id": effective.check_id,
                    "status": effective.status.value,
                }
            )
            continue

        downgraded = _downgrade(effective, verdict)
        if downgraded is None:
            continue
        verdicts[claim.id] = downgraded
        if claim.id not in downgraded_claims:
            downgraded_claims.add(claim.id)
            gap = _downgrade_gap(effective, claim, gaps)
            if gap is not None:
                gaps.append(gap)
                new_gaps.append(gap.id)
        if claim.is_main and downgraded.value is not verdict.value:
            main_changed = True
            main_downgraded = True
        if (
            downgraded.value is not verdict.value
            or downgraded.reason_code is not verdict.reason_code
        ):
            verdict_changes.append(
                _verdict_change(claim.id, verdict, downgraded, effective.check_id)
            )

    if not verdict_changes and not new_gaps and not evidence_added:
        return _with_section(
            record,
            resolved_checks,
            applied_ids=check_ids,
            not_applied=not_applied,
        )

    entries = [
        ClaimVerdict(claim_id=entry.claim_id, verdict=verdicts.get(entry.claim_id, entry.verdict))
        for entry in record.evidence_check
    ]
    recommendation = record.recommendation
    recommendation_recomputed = False
    recommendation_confidence: dict[str, Any] | None = None
    if recommendation is not None and (verdict_changes or new_gaps or evidence_added):
        recomputed = _recompute_recommendation(
            record,
            verdicts,
            gaps,
            verdict_changes,
            new_gaps,
        )
        if recomputed is not None:
            recommendation = recomputed
            recommendation_recomputed = True
            recommendation_confidence = _recommendation_confidence_metadata(
                record.recommendation, recomputed
            )

    summary = record.summary
    if main_changed:
        contradicted = any(
            claim.is_main
            and verdicts.get(claim.id) is not None
            and verdicts[claim.id].value is VerdictValue.CONTRADICTED
            for claim in record.main_claims
        )
        summary = _CONTRADICTION_SUMMARY if contradicted else _CANNOT_ASSESS_SUMMARY

    checks_meta: dict[str, Any] = {
        "applied_ids": check_ids,
        "verdict_changes": verdict_changes,
        "evidence_added": evidence_added,
        "gap_ids": new_gaps,
        "confidence_stale": bool(main_changed or main_downgraded),
        "summary_regenerated": bool(main_changed),
        "recommendation_recomputed": recommendation_recomputed,
        "not_applied_due_to_existing_evidence": _not_applied_meta(not_applied),
    }
    if recommendation_confidence is not None:
        checks_meta["recommendation_confidence"] = recommendation_confidence
    metadata: dict[str, Any] = dict(record.metadata)
    metadata["checks"] = checks_meta
    section = _merged_section(record.data_code_check, resolved_checks)
    return record.model_copy(
        update={
            "summary": summary,
            "evidence_check": entries,
            "data_code_check": section,
            "reporting_gaps": gaps,
            "recommendation": recommendation,
            "metadata": metadata,
        }
    )


def _with_section(
    record: DossierRecord,
    checks: list[CheckResult],
    *,
    applied_ids: list[str],
    not_applied: list[dict[str, str]],
) -> DossierRecord:
    """Return the record with the check section and applied-id marker only."""
    metadata: dict[str, Any] = dict(record.metadata)
    metadata["checks"] = {
        "applied_ids": applied_ids,
        "verdict_changes": [],
        "evidence_added": [],
        "gap_ids": [],
        "confidence_stale": False,
        "summary_regenerated": False,
        "recommendation_recomputed": False,
        "not_applied_due_to_existing_evidence": _not_applied_meta(not_applied),
    }
    return record.model_copy(
        update={
            "data_code_check": _merged_section(record.data_code_check, checks),
            "metadata": metadata,
        }
    )


def _resolve_check(
    check: CheckResult,
    by_locator: dict[str, Span],
) -> tuple[CheckResult, bool]:
    """Resolve an ``ok`` check's locator and materialize its evidence ref.

    Returns the effective result and whether it originated as ``ok``. An ``ok``
    result that cannot be resolved is downgraded to ``failed`` and will not
    change a verdict; a non-ok result is returned unchanged.
    """
    if check.status is not CheckStatus.OK:
        return check, False
    if check.locator is None:
        return _invalid(check, "missing_locator"), True
    span = by_locator.get(locator_stable_str(check.locator))
    if span is None:
        return _invalid(check, "unresolved_locator"), True
    if check.locator.text_hash is None or span.text_hash != check.locator.text_hash:
        return _invalid(check, "text_hash_mismatch"), True
    if check.tier is EvidenceTier.NONE:
        return _invalid(check, "invalid_tier"), True
    reference = EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=check.tier,
        source_kind=check.source_kind,
        matches_claim=bool(check.inputs.get("match", False)),
    )
    return check.model_copy(update={"evidence_ref": reference}), True


def _invalid(check: CheckResult, reason: str) -> CheckResult:
    """Downgrade an unresolved ``ok`` result without inventing evidence."""
    inputs = dict(check.inputs)
    inputs["reason"] = reason
    return check.model_copy(
        update={
            "status": CheckStatus.FAILED,
            "inputs": inputs,
            "output": None,
            "locator": None,
            "basis_code": BasisCode.NONE,
            "tier": EvidenceTier.NONE,
            "evidence_ref": None,
        }
    )


def _has_matrix_support(claim: Claim, verdict: VerdictRecord) -> bool:
    """Whether the current ``Verified`` verdict already meets the evidence matrix.

    Only a matching, non-vision reference whose tier and basis satisfy the policy
    counts. A ``Verified`` verdict without that support keeps the historical
    downgrade behavior for a check that did not run.
    """
    if verdict.value is not VerdictValue.VERIFIED or claim.claim_type is None:
        return False
    basis = _support_basis(claim.claim_type, verdict)
    return any(
        reference.matches_claim is True
        and reference.source_kind is not SourceKind.VISION_TRANSCRIPTION
        and policy_module.verified_allowed(claim.claim_type, reference.tier, basis)
        for reference in verdict.evidence_refs
    )


def _support_basis(claim_type: ClaimType, verdict: VerdictRecord) -> BasisCode:
    """Return the basis the matrix should evaluate for an existing citation.

    A reviewer can omit the basis code for a descriptive claim whose support is
    the paper's own table or a transcription. Synthesis records the conservative
    ``internal_consistency`` fallback; evaluating it here too keeps both stages
    consistent so a non-ok check cannot degrade support the matrix already
    accepts.
    """
    if verdict.basis_code is not BasisCode.NONE:
        return verdict.basis_code
    table_support = any(
        reference.matches_claim is True
        and reference.source_kind is not SourceKind.VISION_TRANSCRIPTION
        and reference.tier in {EvidenceTier.PAPER_TABLE, EvidenceTier.TRANSCRIPTION}
        for reference in verdict.evidence_refs
    )
    if claim_type is ClaimType.DESCRIPTIVE and table_support:
        return BasisCode.INTERNAL_CONSISTENCY
    return BasisCode.NONE


def _not_applied_meta(not_applied: list[dict[str, str]]) -> dict[str, list[str]]:
    """Summarize the checks kept out of the verdict because support already existed."""
    return {
        "claim_ids": list(dict.fromkeys(entry["claim_id"] for entry in not_applied)),
        "check_ids": list(dict.fromkeys(entry["check_id"] for entry in not_applied)),
    }


def _support(
    check: CheckResult,
    claim: Claim,
    verdict: VerdictRecord,
) -> VerdictRecord | None:
    """Add check evidence and, when the matrix allows, upgrade to ``Verified``."""
    reference = check.evidence_ref
    if reference is None or claim.claim_type is None:
        return None
    if verdict.value is VerdictValue.CONTRADICTED:
        return None
    if not policy_module.verified_allowed(claim.claim_type, check.tier, check.basis_code):
        return None
    references = list(verdict.evidence_refs)
    if not any(item.span_id == reference.span_id for item in references):
        references.append(reference)
    confidence = _expected_confidence(references)
    if verdict.value is VerdictValue.VERIFIED:
        if references == verdict.evidence_refs:
            return None
        update: dict[str, Any] = {"evidence_refs": references}
        if confidence is not verdict.evidence_confidence:
            update["evidence_confidence"] = confidence
            update["evidence_confidence_rationale"] = _confidence_rationale(confidence)
        return verdict.model_copy(update=update)
    return verdict.model_copy(
        update={
            "value": VerdictValue.VERIFIED,
            "reason_code": VerdictReason.EVIDENCE_SUPPORTS,
            "basis_code": check.basis_code,
            "evidence_refs": references,
            "evidence_confidence": confidence,
            "evidence_confidence_rationale": (
                f"{_SUPPORT_RATIONALE} The cited evidence maps to {confidence.value} confidence."
            ),
        }
    )


def _contradict(
    check: CheckResult,
    claim: Claim,
    verdict: VerdictRecord,
) -> VerdictRecord | None:
    """Turn a strong-tier mismatch into a scientific contradiction."""
    reference = check.evidence_ref
    if reference is None or claim.claim_type is None:
        return None
    if check.tier not in _STRONG_TIERS:
        return None
    if verdict.value is VerdictValue.CONTRADICTED:
        return None
    conflict = reference.model_copy(update={"matches_claim": False})
    references = [*verdict.evidence_refs, conflict]
    confidence = _expected_confidence(references)
    return verdict.model_copy(
        update={
            "value": VerdictValue.CONTRADICTED,
            "reason_code": VerdictReason.EVIDENCE_CONFLICTS,
            "basis_code": check.basis_code,
            "evidence_refs": references,
            "evidence_confidence": confidence,
            "evidence_confidence_rationale": (
                f"{_CONTRADICTION_RATIONALE} The cited evidence maps to "
                f"{confidence.value} confidence."
            ),
        }
    )


def _downgrade(check: CheckResult, verdict: VerdictRecord) -> VerdictRecord | None:
    """Make an unrun or failed check's dependent claim ``Cannot be assessed``."""
    if verdict.value is VerdictValue.CONTRADICTED:
        return None
    references = [
        reference for reference in verdict.evidence_refs if reference.matches_claim is not False
    ]
    confidence = _expected_confidence(references)
    return verdict.model_copy(
        update={
            "value": VerdictValue.CANNOT_ASSESS,
            "reason_code": _DOWNGRADE_REASON[check.status],
            "basis_code": BasisCode.NONE,
            "evidence_refs": references,
            "evidence_confidence": confidence,
            "evidence_confidence_rationale": (
                f"{_DOWNGRADE_RATIONALE} The check status is {check.status.value}."
            ),
        }
    )


def _expected_confidence(references: list[EvidenceRef]) -> Confidence:
    """Return the lowest confidence implied by the cited evidence tiers."""
    if not references:
        return policy_module.evidence_confidence(EvidenceTier.NONE)
    levels = [policy_module.evidence_confidence(reference.tier) for reference in references]
    return min(levels, key=lambda level: _CONFIDENCE_ORDER[level])


def _confidence_rationale(confidence: Confidence) -> str:
    """Build a deterministic rationale for a changed evidence confidence."""
    return f"The cited deterministic evidence maps to {confidence.value} confidence."


def _documented_gap(
    check: CheckResult,
    gaps: list[ReportingGap],
) -> ReportingGap | None:
    """Record a weak-tier mismatch as a data-integrity finding."""
    span_id = check.evidence_ref.span_id if check.evidence_ref is not None else None
    if span_id is None:
        return None
    if any(gap.basis_refs == [span_id] for gap in gaps):
        return None
    return ReportingGap(
        id=_next_gap_id(gaps),
        gap_type=GapType.DOCUMENTED_PROBLEM,
        text=(
            "A data or code check recomputed a value that conflicts with this claim; "
            "the cited evidence is a data-integrity finding, not a scientific contradiction."
        ),
        basis_refs=[span_id],
        inference=False,
    )


def _downgrade_gap(
    check: CheckResult,
    claim: Claim,
    gaps: list[ReportingGap],
) -> ReportingGap | None:
    """Record why a dependent claim could not be assessed."""
    if any(claim.id in gap.basis_refs for gap in gaps):
        return None
    return ReportingGap(
        id=_next_gap_id(gaps),
        gap_type=GapType.MISSING_INFORMATION,
        text=(
            "The claim depends on a data or code check that did not complete "
            f"({check.status.value}); it cannot be assessed from the supplied data."
        ),
        basis_refs=[claim.id],
        inference=False,
    )


def _next_gap_id(gaps: list[ReportingGap]) -> str:
    """Return the first unused ``GC<n>`` gap identifier."""
    used = {gap.id for gap in gaps}
    index = 1
    while f"GC{index}" in used:
        index += 1
    return f"GC{index}"


def _verdict_change(
    claim_id: str,
    prior: VerdictRecord,
    current: VerdictRecord,
    check_id: str,
) -> dict[str, Any]:
    """Serialize one verdict change with the prior verdict for the event log."""
    return {
        "claim_id": claim_id,
        "check_id": check_id,
        "prior_value": prior.value.value,
        "prior_reason": prior.reason_code.value,
        "new_value": current.value.value,
        "new_reason": current.reason_code.value,
    }


def _recompute_recommendation(
    record: DossierRecord,
    verdicts: dict[str, VerdictRecord],
    gaps: list[ReportingGap],
    verdict_changes: list[dict[str, Any]],
    new_gaps: list[str],
) -> Recommendation | None:
    """Recompute the recommendation and cap the reviewer percentage after a check."""
    decision = policy_module.recommendation_for(record.main_claims, verdicts, [], gaps)
    if decision is None:
        return None
    level = policy_module.recommendation_confidence(
        record.main_claims,
        verdicts,
        record.parse_quality,
    )
    prior_percent = (
        None if record.recommendation is None else record.recommendation.confidence_percent
    )
    percent, level = policy_module.capped_recommendation_confidence(prior_percent, level)
    changed = [str(change["claim_id"]) for change in verdict_changes]
    existing = [] if record.recommendation is None else record.recommendation.basis_refs
    basis_refs: list[str] = list(
        dict.fromkeys([str(item) for item in [*changed, *new_gaps, *existing]])
    )
    if not basis_refs and record.recommendation is not None:
        basis_refs = list(record.recommendation.basis_refs)
    if verdict_changes:
        rationale = _RECOMMENDATION_RATIONALE
    elif new_gaps:
        rationale = _GAP_RATIONALE
    else:
        rationale = _EVIDENCE_RATIONALE
    return Recommendation(
        decision=decision,
        confidence=level,
        confidence_percent=percent,
        rationale=rationale,
        basis_refs=basis_refs,
    )


def _recommendation_confidence_metadata(
    prior: Recommendation | None,
    current: Recommendation,
) -> dict[str, Any] | None:
    """Record a reviewer percentage cap when a check changes the percentage."""
    prior_percent = None if prior is None else prior.confidence_percent
    new_percent = current.confidence_percent
    if new_percent is None or new_percent == prior_percent:
        return None
    confidence = current.confidence
    return {
        "prior_percent": prior_percent,
        "new_percent": new_percent,
        "cap": policy_module.confidence_percent_cap(confidence),
    }


def _merged_section(base: DataCodeCheck, checks: list[CheckResult]) -> DataCodeCheck:
    """Merge inspected checks into the reviewer's data/code section.

    The reviewer's execution status and isolation tier are kept when no
    execution path ran; the service updates them from the inspector outcome.
    Files and tiers named by a check are added when missing.
    """
    files = list(base.files)
    tiers = list(base.tiers)
    for check in checks:
        file = check.inputs.get("file")
        if isinstance(file, str) and file not in files:
            files.append(file)
        if check.tier is not EvidenceTier.NONE and check.tier not in tiers:
            tiers.append(check.tier)
    outcomes = [
        outcome
        for outcome in base.outcomes
        if outcome != _LEGACY_NO_CHECKS_NOTE
        and not outcome.startswith("No deterministic data check applied")
    ]
    if base.execution_status is CheckStatus.EXECUTION_DISABLED:
        outcomes.append(_EXECUTION_NOTE_WITH_CHECKS)
    executed = sum(1 for check in checks if check.status is CheckStatus.OK)
    unrun = sum(
        1
        for check in checks
        if check.status in {CheckStatus.NOT_RUN, CheckStatus.EXECUTION_DISABLED}
    )
    no_template = sum(1 for check in checks if check.status is CheckStatus.NO_TEMPLATE)
    failed = sum(1 for check in checks if check.status is CheckStatus.FAILED)
    summary = (
        f"Data/code checks: {executed} completed, {no_template} no template, "
        f"{failed} failed, {unrun} not run."
    )
    if summary not in outcomes:
        outcomes.append(summary)
    return base.model_copy(
        update={
            "files": files,
            "tiers": tiers,
            "checks": checks,
            "outcomes": outcomes,
        }
    )


__all__ = ["apply_checks"]
