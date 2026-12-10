"""Reviewer assembly: one review call, validated into a dossier record.

The reviewer never touches the filesystem, the store, or quarantine. It only
sees the visible spans passed in the request and materializes evidence refs by
resolving span IDs against that same visible set.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Final, Protocol

from pydantic import ValidationError

from aivony.inspect.vision import VisionTranscription
from aivony.llm import LLMClient, LLMError, LLMResponse
from aivony.parse import Figure, ParsedDocument, SheetData, Table
from aivony.types import (
    SCHEMA_VERSION,
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DerivedValue,
    DossierRecord,
    EvidenceCandidate,
    EvidenceRef,
    EvidenceTier,
    ExcludedFile,
    FileRecord,
    GapType,
    IsolationTier,
    LocatorKind,
    PageQuality,
    PaperStatus,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    ResourceCard,
    Role,
    RunManifest,
    SourceKind,
    Span,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
    VisionNeed,
)

from .claim_type import TypeDisputeRequired, apply_type_change
from .prompt import PROMPT_VERSION, PolicyModule, build_review_request
from .schema import (
    DataCodePlan,
    ReviewCandidate,
    ReviewClaimType,
    ReviewRecommendation,
    ReviewResponse,
    ReviewVerdict,
    review_response_schema,
)

_EXECUTION_DISABLED_NOTE: Final[str] = (
    "Execution is disabled by the run manifest; no data or code check was run."
)
_CHECKS_NOT_RUN_NOTE: Final[str] = "No deterministic data check applied to this paper."
_WEAK_CONTRADICTION_GAP: Final[str] = (
    "The contradiction rests only on paper-table or transcription evidence; "
    "under the policy it is recorded as Cannot be assessed."
)
_WEAK_CONTRADICTION_RATIONALE: Final[str] = (
    "A contradiction resting on paper-table or transcription evidence was recorded as "
    "Cannot be assessed."
)
_POLICY_FALLBACK_SOURCE: Final[str] = "policy_fallback"
_POLICY_FALLBACK_RATIONALE: Final[str] = (
    "The reviewer response omitted a recommendation; the review policy computed this "
    "decision from the recorded verdicts and gaps."
)

_WEAK_TIERS: Final[frozenset[EvidenceTier]] = frozenset(
    {EvidenceTier.PAPER_TABLE, EvidenceTier.TRANSCRIPTION}
)

_MAX_TRANSCRIPTION_QUOTE_WORDS: Final[int] = 40
_MAX_TRANSCRIPTION_QUOTE_CHARS: Final[int] = 400
_NUMBER_RE: Final[re.Pattern[str]] = re.compile(r"\d+(?:[.,]\d+)*")
_VISION_CONFLICT_GAP: Final[str] = (
    "The figure transcription does not repeat the values in the claim; the stronger "
    "evidence governs and the disagreement is recorded."
)
_VISION_CONTRADICTION_GAP: Final[str] = (
    "A figure transcription was recorded but the stronger conflicting evidence governs "
    "this claim; the transcription cannot override it."
)

_FALLBACK_TIER_BY_KIND: dict[LocatorKind, EvidenceTier] = {
    LocatorKind.PAGE_SPAN: EvidenceTier.PAPER_TABLE,
    LocatorKind.SECTION_SPAN: EvidenceTier.PAPER_TABLE,
    LocatorKind.TABLE_CELL: EvidenceTier.PAPER_TABLE,
    LocatorKind.FIGURE_CAPTION: EvidenceTier.PAPER_TABLE,
    LocatorKind.SHEET_CELL: EvidenceTier.AUTHOR_DATA,
    LocatorKind.FILE_LINE: EvidenceTier.TRANSCRIPTION,
    LocatorKind.IMAGE_TRANSCRIPTION: EvidenceTier.TRANSCRIPTION,
}

_SOURCE_KIND_BY_KIND: dict[LocatorKind, SourceKind] = {
    LocatorKind.PAGE_SPAN: SourceKind.TEXT,
    LocatorKind.SECTION_SPAN: SourceKind.TEXT,
    LocatorKind.TABLE_CELL: SourceKind.TABLE,
    LocatorKind.FIGURE_CAPTION: SourceKind.FIGURE,
    LocatorKind.SHEET_CELL: SourceKind.FILE,
    LocatorKind.FILE_LINE: SourceKind.FILE,
    LocatorKind.IMAGE_TRANSCRIPTION: SourceKind.VISION_TRANSCRIPTION,
}


class ReviewPolicy(PolicyModule, Protocol):
    """The policy API the reviewer uses beyond prompt rendering."""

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
        """Derive the confidence level of an integer percentage."""
        ...

    def capped_recommendation_confidence(
        self,
        percent: int | None,
        level: Confidence,
    ) -> tuple[int, Confidence]:
        """Cap a reviewer percentage to the level and derive its level."""
        ...

    @property
    def CONFIDENCE_FALLBACK_PERCENT(self) -> dict[Confidence, int]:
        """Midpoint percentage used when the reviewer omits a recommendation."""
        ...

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


class ReviewError(Exception):
    """A review failure with a stable class used by the service layer."""

    failure_class: str
    message: str

    def __init__(self, failure_class: str, message: str = "") -> None:
        self.failure_class = failure_class
        self.message = message or failure_class
        super().__init__(self.message)


def review_paper(
    parsed: ParsedDocument,
    visible_spans: list[Span],
    claims: list[Claim],
    llm: LLMClient,
    policy: ReviewPolicy,
    manifest: RunManifest,
    *,
    derived_sink: Callable[[DerivedValue], None] | None = None,
    candidate_sink: Callable[[str, EvidenceCandidate], None] | None = None,
    debug_sink: Callable[[str, dict[str, Any]], None] | None = None,
    vision_sink: Callable[[list[VisionNeed]], None] | None = None,
    resource_spans: list[Span] | None = None,
    resource_catalog: list[ResourceCard] | None = None,
) -> DossierRecord:
    """Run the reviewer call and build a dossier record for one paper.

    Spans from files whose tier is ``none`` (for example data documentation)
    never reach the prompt, candidates, or evidence refs. Tables and figures
    are sent only when one of their spans is visible and eligible. Resource
    evidence spans are resolvable but stay out of the visible-span prompt; the
    reviewer sees their catalog cards instead.

    Raises:
        ReviewError: when the response is invalid, a span or claim does not
            resolve, evidence is ineligible, candidates are inconsistent, or a
            missing recommendation cannot be derived from the main claims.
    """
    files_by_path: dict[str, FileRecord] = {record.path: record for record in parsed.files}
    visible_by_id: dict[str, Span] = {span.span_id: span for span in visible_spans}
    eligible_spans = [span for span in visible_spans if _span_is_eligible(span, files_by_path)]
    eligible_by_id: dict[str, Span] = {span.span_id: span for span in eligible_spans}
    for span in resource_spans or []:
        visible_by_id.setdefault(span.span_id, span)
        if _span_is_eligible(span, files_by_path):
            eligible_by_id.setdefault(span.span_id, span)
    tables = _eligible_tables(parsed.tables, eligible_by_id)
    figures = _eligible_figures(parsed.figures, eligible_by_id)
    previews = _eligible_previews(parsed.data_documents, files_by_path)

    request = build_review_request(
        paper_id=parsed.paper_id,
        visible_spans=eligible_spans,
        tables=tables,
        figures=figures,
        data_previews=previews,
        claims=claims,
        policy=policy,
        output_schema=review_response_schema(),
        vision_enabled=manifest.vision_enabled,
        resource_catalog=resource_catalog,
    )
    try:
        response = llm.complete(Role.REVIEWER, request)
    except LLMError as error:
        raise ReviewError(error.failure_class, error.message) from None
    review = _decode(response)
    if debug_sink is not None:
        debug_sink("review_response", review.model_dump(mode="json"))
    if vision_sink is not None:
        vision_sink(list(review.vision_needs))

    typed_claims = _apply_claim_types(claims, review.claim_types)
    all_claim_ids = {claim.id for claim in typed_claims}
    active_claims = [claim for claim in typed_claims if claim.status is ClaimStatus.OK]
    verdicts = _build_verdicts(
        review.verdicts,
        active_claims,
        all_claim_ids,
        visible_by_id,
        eligible_by_id,
        files_by_path,
    )
    verdicts = _apply_vision(verdicts, review.vision_needs, typed_claims, manifest.vision_enabled)
    gaps = list(review.reporting_gaps)
    verdicts, gaps, changed = _downgrade_weak_contradictions(verdicts, gaps)
    _emit_candidates(
        review.evidence_candidates,
        active_claims,
        all_claim_ids,
        visible_by_id,
        eligible_by_id,
        files_by_path,
        candidate_sink,
    )

    if derived_sink is not None:
        for value in review.derived_values:
            derived_sink(value)

    if review.recommendation is None:
        # An omitted recommendation must not fail the paper: the policy can derive
        # it deterministically from the verdicts and gaps already recorded.
        recommendation = _policy_recommendation(
            policy,
            active_claims,
            verdicts,
            gaps,
            parsed.parse_quality,
        )
    else:
        review_rec = review.recommendation
        recommendation = Recommendation(
            decision=review_rec.decision,
            confidence=policy.confidence_level(review_rec.confidence_percent),
            confidence_percent=review_rec.confidence_percent,
            rationale=review_rec.rationale,
            basis_refs=list(review_rec.basis_refs),
        )
        if changed:
            recommendation = _recalculate_recommendation(
                policy,
                active_claims,
                verdicts,
                gaps,
                parsed.parse_quality,
                review_rec,
            )

    instruction_spans = sorted(span.span_id for span in visible_spans if span.instruction_like)
    metadata: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION,
        "vision_enabled": manifest.vision_enabled,
        "instruction_like_spans": instruction_spans,
        "instruction_like_count": len(instruction_spans),
    }
    if review.recommendation is None:
        metadata["recommendation_source"] = _POLICY_FALLBACK_SOURCE
    return DossierRecord(
        schema_version=SCHEMA_VERSION,
        policy_version=policy.POLICY_VERSION,
        paper_id=parsed.paper_id,
        status=PaperStatus.OK,
        summary=review.summary,
        main_claims=typed_claims,
        evidence_check=verdicts,
        data_code_check=_data_code_check(review.data_code_plan, manifest),
        reporting_gaps=gaps,
        questions=review.questions,
        recommendation=recommendation,
        parse_quality=parsed.parse_quality,
        metadata=metadata,
    )


def failure_dossier(
    paper_id: str,
    reason: str,
    policy_version: str,
    parse_quality: list[PageQuality] | None = None,
    excluded_files: list[ExcludedFile] | None = None,
) -> DossierRecord:
    """Build the empty failed system record for a paper-level failure."""
    return DossierRecord(
        schema_version=SCHEMA_VERSION,
        policy_version=policy_version,
        paper_id=paper_id,
        status=PaperStatus.FAILED,
        failure_reason=reason,
        parse_quality=list(parse_quality or []),
        excluded_files=list(excluded_files or []),
    )


def _decode(response: LLMResponse) -> ReviewResponse:
    """Validate the reviewer response without echoing its content on failure."""
    raw: object = response.data
    if raw is None:
        try:
            raw = json.loads(response.text)
        except (TypeError, json.JSONDecodeError):
            raise ReviewError(
                "invalid_response",
                "the reviewer returned text that is not JSON",
            ) from None
    if not isinstance(raw, dict):
        raise ReviewError(
            "invalid_response",
            "the reviewer returned JSON that is not an object",
        )
    try:
        return ReviewResponse.model_validate(raw)
    except ValidationError as error:
        raise ReviewError(
            "invalid_response",
            f"the reviewer response does not match the schema: {_validation_summary(error)}",
        ) from None


def _validation_summary(error: ValidationError) -> str:
    """Summarize validation errors without including the model's raw content."""
    locations = ", ".join(".".join(str(part) for part in item["loc"]) for item in error.errors())
    return locations or "unknown field"


def _apply_claim_types(claims: list[Claim], entries: list[ReviewClaimType]) -> list[Claim]:
    """Apply reviewer type changes to the extracted claims."""
    known = {claim.id for claim in claims}
    by_id: dict[str, ReviewClaimType] = {}
    for entry in entries:
        if entry.claim_id not in known:
            raise ReviewError(
                "unknown_claim",
                f"claim type entry references unknown claim '{entry.claim_id}'",
            )
        by_id[entry.claim_id] = entry

    result: list[Claim] = []
    for claim in claims:
        entry = by_id.get(claim.id)
        if entry is None or claim.status is not ClaimStatus.OK:
            result.append(claim)
            continue
        current = claim
        if entry.type_dispute is not None and claim.claim_type is not None:
            current = claim.model_copy(update={"type_dispute": entry.type_dispute})
        try:
            result.append(apply_type_change(current, entry.claim_type, entry.reason or ""))
        except TypeDisputeRequired as error:
            raise ReviewError("type_dispute_required", str(error)) from None
    return result


def _build_verdicts(
    entries: list[ReviewVerdict],
    claims: list[Claim],
    all_claim_ids: set[str],
    visible_by_id: dict[str, Span],
    eligible_by_id: dict[str, Span],
    files_by_path: dict[str, FileRecord],
) -> list[ClaimVerdict]:
    """Materialize verdicts and their evidence refs from visible spans.

    Verdicts for claims with a non-ok status are dropped so a failed claim is
    never counted as a scientific verdict; only main claims must have one.
    """
    claim_by_id = {claim.id: claim for claim in claims}
    required = {claim.id for claim in claims if claim.is_main}
    seen: set[str] = set()
    verdicts: list[ClaimVerdict] = []
    for entry in entries:
        if entry.claim_id not in all_claim_ids:
            raise ReviewError(
                "unknown_claim",
                f"verdict references an unknown claim '{entry.claim_id}'",
            )
        claim = claim_by_id.get(entry.claim_id)
        if claim is None:
            # The claim carries a claim-scoped failure; its verdict is ignored.
            continue
        if entry.claim_id in seen:
            raise ReviewError(
                "duplicate_verdict",
                f"claim '{entry.claim_id}' has more than one verdict",
            )
        seen.add(entry.claim_id)
        evidence_refs = _evidence_refs(
            entry.evidence_span_ids,
            visible_by_id,
            eligible_by_id,
            files_by_path,
            matches_claim=True,
            claim_text=claim.text,
        )
        evidence_refs.extend(
            _evidence_refs(
                entry.conflict_span_ids,
                visible_by_id,
                eligible_by_id,
                files_by_path,
                matches_claim=False,
                claim_text=claim.text,
            )
        )
        verdicts.append(
            ClaimVerdict(
                claim_id=entry.claim_id,
                verdict=VerdictRecord(
                    value=entry.value,
                    reason_code=entry.reason_code,
                    basis_code=entry.basis_code,
                    basis_refs=list(entry.basis_refs),
                    evidence_confidence=entry.evidence_confidence,
                    evidence_confidence_rationale=entry.evidence_confidence_rationale,
                    evidence_refs=evidence_refs,
                ),
            )
        )

    missing = required - seen
    if missing:
        raise ReviewError(
            "missing_verdict",
            "no verdict for main claims: " + ", ".join(sorted(missing)),
        )
    return verdicts


def _evidence_refs(
    span_ids: list[str],
    visible_by_id: dict[str, Span],
    eligible_by_id: dict[str, Span],
    files_by_path: dict[str, FileRecord],
    *,
    matches_claim: bool,
    claim_text: str,
) -> list[EvidenceRef]:
    """Resolve span IDs into evidence refs, rejecting unknown or ineligible spans."""
    refs: list[EvidenceRef] = []
    for span_id in span_ids:
        span = _resolve_span(span_id, visible_by_id, eligible_by_id)
        text = claim_text if claim_text and claim_text in span.text else span.text
        refs.append(
            EvidenceRef(
                span_id=span.span_id,
                locator=span.to_locator(),
                text=text,
                tier=_span_tier(span, files_by_path),
                source_kind=_SOURCE_KIND_BY_KIND[span.kind],
                matches_claim=matches_claim,
            )
        )
    return refs


def _emit_candidates(
    entries: list[ReviewCandidate],
    claims: list[Claim],
    all_claim_ids: set[str],
    visible_by_id: dict[str, Span],
    eligible_by_id: dict[str, Span],
    files_by_path: dict[str, FileRecord],
    sink: Callable[[str, EvidenceCandidate], None] | None,
) -> None:
    """Validate two or three ranked candidates per active claim and emit them."""
    claim_ids = {claim.id for claim in claims}
    grouped: dict[str, list[ReviewCandidate]] = {}
    for entry in entries:
        if entry.claim_id not in all_claim_ids:
            raise ReviewError(
                "unknown_claim",
                f"candidate references an unknown claim '{entry.claim_id}'",
            )
        if entry.claim_id not in claim_ids:
            # The claim carries a claim-scoped failure; its candidates are ignored.
            continue
        grouped.setdefault(entry.claim_id, []).append(entry)

    for claim in claims:
        candidates = grouped.get(claim.id, [])
        if not 2 <= len(candidates) <= 3:
            raise ReviewError(
                "candidate_count",
                f"claim '{claim.id}' has {len(candidates)} candidates; expected 2 or 3",
            )
        selected = [entry for entry in candidates if entry.selected]
        if len(selected) != 1:
            raise ReviewError(
                "candidate_selection",
                f"claim '{claim.id}' must select exactly one candidate",
            )
        for entry in candidates:
            span = _resolve_span(entry.span_id, visible_by_id, eligible_by_id)
            if not entry.selected and not (entry.reject_reason or "").strip():
                raise ReviewError(
                    "missing_reject_reason",
                    f"rejected candidate for claim '{claim.id}' has no reject reason",
                )
            candidate = EvidenceCandidate(
                span_id=span.span_id,
                locator=span.to_locator(),
                text=span.text,
                rank=entry.rank,
                selected=entry.selected,
                reject_reason=entry.reject_reason,
                tier=_span_tier(span, files_by_path),
                source_kind=_SOURCE_KIND_BY_KIND[span.kind],
            )
            if sink is not None:
                sink(claim.id, candidate)


def _apply_vision(
    verdicts: list[ClaimVerdict],
    vision_needs: list[VisionNeed],
    claims: list[Claim],
    vision_enabled: bool,
) -> list[ClaimVerdict]:
    """Downgrade figure-body claims when vision is disabled.

    With vision enabled the needs are still validated here; the service applies
    successful transcriptions after the review call.
    """
    needed = _vision_claim_ids(vision_needs, claims)
    if vision_enabled:
        return verdicts
    return _downgrade_claims(verdicts, needed)


def _vision_claim_ids(vision_needs: list[VisionNeed], claims: list[Claim]) -> set[str]:
    """Validate that every vision need names an extracted claim."""
    known = {claim.id for claim in claims}
    needed: set[str] = set()
    for need in vision_needs:
        if need.claim_id not in known:
            raise ReviewError(
                "unknown_claim",
                f"vision need references unknown claim '{need.claim_id}'",
            )
        needed.add(need.claim_id)
    return needed


def _downgrade_claims(
    verdicts: list[ClaimVerdict],
    needed: set[str],
) -> list[ClaimVerdict]:
    """Downgrade every non-contradicted verdict for a claim that needs vision."""
    result: list[ClaimVerdict] = []
    for entry in verdicts:
        if entry.claim_id not in needed or entry.verdict.value is VerdictValue.CONTRADICTED:
            result.append(entry)
            continue
        result.append(
            ClaimVerdict(
                claim_id=entry.claim_id,
                verdict=entry.verdict.model_copy(
                    update={
                        "value": VerdictValue.CANNOT_ASSESS,
                        "reason_code": VerdictReason.VISION_DISABLED,
                    }
                ),
            )
        )
    return result


def downgrade_vision_claims(
    dossier: DossierRecord,
    claim_ids: set[str] | frozenset[str],
) -> DossierRecord:
    """Apply the vision-disabled downgrade to the claims with no transcription."""
    if not claim_ids or dossier.status is not PaperStatus.OK:
        return dossier
    return dossier.model_copy(
        update={"evidence_check": _downgrade_claims(dossier.evidence_check, set(claim_ids))}
    )


def apply_vision_transcriptions(
    dossier: DossierRecord,
    transcriptions: list[VisionTranscription],
    policy: ReviewPolicy,
) -> DossierRecord:
    """Attach successful figure transcriptions as corroborating evidence.

    A transcription is tier ``transcription`` with
    ``source_kind=vision_transcription``. It may upgrade a ``vision_disabled``
    claim only when a non-vision reference already satisfies the policy matrix;
    vision-only support stays ``Cannot be assessed`` with
    ``vision_transcription_only``. A numeric disagreement with stronger evidence
    keeps the stronger verdict and records a documented-problem gap.
    """
    if not transcriptions or dossier.status is not PaperStatus.OK:
        return dossier
    claims = {claim.id: claim for claim in dossier.main_claims}
    by_claim: dict[str, list[Span]] = {}
    for transcription in transcriptions:
        for claim_id in transcription.claim_ids:
            by_claim.setdefault(claim_id, []).append(transcription.span)

    gaps = list(dossier.reporting_gaps)
    entries: list[ClaimVerdict] = []
    changed = False
    gaps_changed = False
    changed_claims: list[str] = []
    for entry in dossier.evidence_check:
        claim = claims.get(entry.claim_id)
        spans = by_claim.get(entry.claim_id, [])
        if claim is None or not spans:
            entries.append(entry)
            continue
        verdict = entry.verdict
        non_vision = [
            reference
            for reference in verdict.evidence_refs
            if reference.source_kind is not SourceKind.VISION_TRANSCRIPTION
        ]
        strong_conflicts = [
            reference for reference in non_vision if reference.matches_claim is False
        ]
        if verdict.value is VerdictValue.CONTRADICTED and strong_conflicts:
            # A contradiction backed by stronger evidence is never softened or
            # overturned by the figure transcription; record the tension.
            gaps.append(
                ReportingGap(
                    id=_next_gap_id(gaps),
                    gap_type=GapType.DOCUMENTED_PROBLEM,
                    text=_VISION_CONTRADICTION_GAP,
                    basis_refs=list(
                        dict.fromkeys(
                            [
                                claim.id,
                                *(span.span_id for span in spans),
                                *(reference.span_id for reference in strong_conflicts),
                            ]
                        )
                    ),
                    inference=False,
                )
            )
            gaps_changed = True
            entries.append(entry)
            continue
        conflicts = [span for span in spans if _numbers_disagree(claim.text, span.text)]
        if (
            conflicts
            and non_vision
            and verdict.value
            in {
                VerdictValue.VERIFIED,
                VerdictValue.CONTRADICTED,
            }
        ):
            # The stronger evidence wins; the disagreement is auditable.
            gaps.append(
                ReportingGap(
                    id=_next_gap_id(gaps),
                    gap_type=GapType.DOCUMENTED_PROBLEM,
                    text=_VISION_CONFLICT_GAP,
                    basis_refs=list(
                        dict.fromkeys(
                            [
                                claim.id,
                                *(span.span_id for span in conflicts),
                                *(reference.span_id for reference in non_vision),
                            ]
                        )
                    ),
                    inference=False,
                )
            )
            gaps_changed = True
            entries.append(entry)
            continue

        evidence = list(verdict.evidence_refs)
        for span in spans:
            evidence.append(_transcription_evidence(span, verdict.value))
        updated = verdict.model_copy(update={"evidence_refs": evidence})

        if verdict.value is VerdictValue.CANNOT_ASSESS and (
            verdict.reason_code is VerdictReason.VISION_DISABLED
        ):
            strong_tier = _strongest_ref_tier(non_vision)
            if (
                strong_tier is not None
                and claim.claim_type is not None
                and policy.verified_allowed(claim.claim_type, strong_tier, verdict.basis_code)
            ):
                updated = updated.model_copy(
                    update={
                        "value": VerdictValue.VERIFIED,
                        "reason_code": VerdictReason.EVIDENCE_SUPPORTS,
                        "evidence_confidence_rationale": (
                            "The figure transcription corroborates the non-vision evidence "
                            "already cited for this claim."
                        ),
                    }
                )
                changed = True
                changed_claims.append(claim.id)
            elif non_vision:
                updated = updated.model_copy(
                    update={"reason_code": VerdictReason.INFERENCE_STANDARD_NOT_MET}
                )
            else:
                updated = updated.model_copy(
                    update={"reason_code": VerdictReason.VISION_TRANSCRIPTION_ONLY}
                )

        entries.append(ClaimVerdict(claim_id=entry.claim_id, verdict=updated))

    recommendation = dossier.recommendation
    if recommendation is not None and (changed or gaps_changed):
        verdict_map = {entry.claim_id: entry.verdict for entry in entries}
        decision = policy.recommendation_for(dossier.main_claims, verdict_map, [], gaps)
        if decision is not None:
            basis_refs = list(dict.fromkeys([*changed_claims, *recommendation.basis_refs]))
            if not basis_refs:
                basis_refs = [gap.id for gap in gaps]
            if not basis_refs:
                basis_refs = [claim.id for claim in dossier.main_claims]
            level = policy.recommendation_confidence(
                dossier.main_claims,
                verdict_map,
                dossier.parse_quality,
            )
            percent, level = policy.capped_recommendation_confidence(
                recommendation.confidence_percent,
                level,
            )
            recommendation = recommendation.model_copy(
                update={
                    "decision": decision,
                    "confidence": level,
                    "confidence_percent": percent,
                    "rationale": (
                        "The figure transcription changed the evidence record; the "
                        "recommendation follows the policy."
                    ),
                    "basis_refs": basis_refs,
                }
            )

    return dossier.model_copy(
        update={
            "evidence_check": entries,
            "reporting_gaps": gaps,
            "recommendation": recommendation,
        }
    )


def _transcription_evidence(span: Span, verdict: VerdictValue) -> EvidenceRef:
    """Build a bounded evidence ref for one stored transcription span."""
    return EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=_bounded_quote(span.text),
        tier=EvidenceTier.TRANSCRIPTION,
        source_kind=SourceKind.VISION_TRANSCRIPTION,
        matches_claim=None if verdict is VerdictValue.CONTRADICTED else True,
    )


def _bounded_quote(text: str) -> str:
    """Return a short prefix of the transcription for the published dossier."""
    words = text.split()
    quote = " ".join(words[:_MAX_TRANSCRIPTION_QUOTE_WORDS])
    if len(words) > _MAX_TRANSCRIPTION_QUOTE_WORDS:
        quote += " …"
    if len(quote) > _MAX_TRANSCRIPTION_QUOTE_CHARS:
        quote = quote[: _MAX_TRANSCRIPTION_QUOTE_CHARS - 1].rstrip() + "…"
    return quote


def _numbers_disagree(claim_text: str, transcription_text: str) -> bool:
    """Whether both texts carry numbers and none of the claim numbers appear."""
    claim_numbers = set(_NUMBER_RE.findall(claim_text))
    transcription_numbers = set(_NUMBER_RE.findall(transcription_text))
    if not claim_numbers or not transcription_numbers:
        return False
    return claim_numbers.isdisjoint(transcription_numbers)


def _strongest_ref_tier(references: list[EvidenceRef]) -> EvidenceTier | None:
    """Return the strongest non-vision evidence tier among the references."""
    for tier in EvidenceTier:
        if tier is EvidenceTier.NONE:
            continue
        if any(reference.tier is tier for reference in references):
            return tier
    return None


def _downgrade_weak_contradictions(
    verdicts: list[ClaimVerdict],
    gaps: list[ReportingGap],
) -> tuple[list[ClaimVerdict], list[ReportingGap], bool]:
    """Turn weak contradictions into Cannot be assessed and record a gap.

    A contradiction is weak when every conflict reference comes from a
    paper-table or transcription tier, which the policy cannot use to establish
    a contradiction. The conflict refs stay on the verdict for auditability.
    """
    updated: list[ClaimVerdict] = []
    working_gaps = list(gaps)
    changed = False
    for entry in verdicts:
        conflicts = [
            reference
            for reference in entry.verdict.evidence_refs
            if reference.matches_claim is False
        ]
        if (
            entry.verdict.value is not VerdictValue.CONTRADICTED
            or not conflicts
            or not all(reference.tier in _WEAK_TIERS for reference in conflicts)
        ):
            updated.append(entry)
            continue
        changed = True
        updated.append(
            ClaimVerdict(
                claim_id=entry.claim_id,
                verdict=entry.verdict.model_copy(
                    update={
                        "value": VerdictValue.CANNOT_ASSESS,
                        "reason_code": VerdictReason.EVIDENCE_CONFLICTS,
                    }
                ),
            )
        )
        working_gaps.append(
            ReportingGap(
                id=_next_gap_id(working_gaps),
                gap_type=GapType.DOCUMENTED_PROBLEM,
                text=_WEAK_CONTRADICTION_GAP,
                basis_refs=[reference.span_id for reference in conflicts],
                inference=False,
            )
        )
    return updated, working_gaps, changed


def _policy_recommendation(
    policy: ReviewPolicy,
    claims: list[Claim],
    verdicts: list[ClaimVerdict],
    gaps: list[ReportingGap],
    parse_quality: list[PageQuality],
) -> Recommendation:
    """Derive the recommendation an omitted reviewer response cannot provide."""
    verdict_map = {entry.claim_id: entry.verdict for entry in verdicts}
    decision = policy.recommendation_for(
        claims,
        verdict_map,
        [],
        reporting_gaps=gaps,
    )
    if decision is None:
        # The extractor rejects a paper without main claims, so this is a
        # defensive failure: never invent a decision without a main claim.
        raise ReviewError(
            "missing_recommendation",
            "the review response has no recommendation and no main claim to derive one",
        )
    basis_refs = [claim.id for claim in claims if claim.is_main]
    if not basis_refs:
        basis_refs = [claim.id for claim in claims]
    level = policy.recommendation_confidence(claims, verdict_map, parse_quality)
    percent = policy.CONFIDENCE_FALLBACK_PERCENT[level]
    return Recommendation(
        decision=decision,
        confidence=policy.confidence_level(percent),
        confidence_percent=percent,
        rationale=_POLICY_FALLBACK_RATIONALE,
        basis_refs=basis_refs,
    )


def _recalculate_recommendation(
    policy: ReviewPolicy,
    claims: list[Claim],
    verdicts: list[ClaimVerdict],
    gaps: list[ReportingGap],
    parse_quality: list[PageQuality],
    response: ReviewRecommendation,
) -> Recommendation:
    """Recompute a recommendation after a weak contradiction was downgraded."""
    verdict_map = {entry.claim_id: entry.verdict for entry in verdicts}
    decision = policy.recommendation_for(
        claims,
        verdict_map,
        [],
        reporting_gaps=gaps,
    )
    if decision is None:
        raise ReviewError(
            "missing_recommendation",
            "cannot recalculate a recommendation without main claims",
        )
    level = policy.recommendation_confidence(claims, verdict_map, parse_quality)
    percent, level = policy.capped_recommendation_confidence(
        response.confidence_percent,
        level,
    )
    return Recommendation(
        decision=decision,
        confidence=level,
        confidence_percent=percent,
        rationale=_WEAK_CONTRADICTION_RATIONALE,
        basis_refs=list(response.basis_refs),
    )


def _next_gap_id(gaps: list[ReportingGap]) -> str:
    """Return the first unused ``G<n>`` gap identifier."""
    used = {gap.id for gap in gaps}
    index = 1
    while f"G{index}" in used:
        index += 1
    return f"G{index}"


def _span_tier(span: Span, files_by_path: dict[str, FileRecord]) -> EvidenceTier:
    """Return the file's evidence tier, falling back to the locator kind."""
    record = files_by_path.get(span.file)
    if record is not None:
        return record.tier
    return _FALLBACK_TIER_BY_KIND[span.kind]


def _span_is_eligible(span: Span, files_by_path: dict[str, FileRecord]) -> bool:
    """Whether a span is visible and not from a tier-none file."""
    return span.visible and _span_tier(span, files_by_path) is not EvidenceTier.NONE


def _file_is_eligible(path: str, files_by_path: dict[str, FileRecord]) -> bool:
    """Whether a file may contribute prompt content."""
    record = files_by_path.get(path)
    return record is None or record.tier is not EvidenceTier.NONE


def _resolve_span(
    span_id: str,
    visible_by_id: dict[str, Span],
    eligible_by_id: dict[str, Span],
) -> Span:
    """Resolve a span ID, distinguishing unknown from ineligible evidence."""
    span = visible_by_id.get(span_id)
    if span is None:
        raise ReviewError("unknown_span", f"evidence references unknown span '{span_id}'")
    if span_id not in eligible_by_id:
        raise ReviewError(
            "ineligible_evidence",
            f"span '{span_id}' comes from a file that cannot be used as evidence",
        )
    return span


def _eligible_tables(
    tables: list[Table],
    eligible_by_id: dict[str, Span],
) -> list[Table]:
    """Keep tables with at least one visible, eligible cell span."""
    return [
        table
        for table in tables
        if any(cell.span_id in eligible_by_id for cell in table.cell_spans)
    ]


def _eligible_figures(
    figures: list[Figure],
    eligible_by_id: dict[str, Span],
) -> list[Figure]:
    """Keep figures whose caption span is visible and eligible."""
    return [
        figure
        for figure in figures
        if figure.caption_span is not None and figure.caption_span.span_id in eligible_by_id
    ]


def _eligible_previews(
    previews: list[SheetData],
    files_by_path: dict[str, FileRecord],
) -> list[SheetData]:
    """Keep data previews from files that may be used as evidence."""
    return [sheet for sheet in previews if _file_is_eligible(sheet.file, files_by_path)]


def _data_code_check(plan: DataCodePlan, manifest: RunManifest) -> DataCodeCheck:
    """Record the data/code plan with an honest not-run outcome and no checks."""
    if manifest.execution_consent == "disabled":
        status = CheckStatus.EXECUTION_DISABLED
        outcomes = [*plan.outcomes, _EXECUTION_DISABLED_NOTE]
    else:
        status = CheckStatus.NOT_RUN
        outcomes = [*plan.outcomes, _CHECKS_NOT_RUN_NOTE]
    return DataCodeCheck(
        files=list(plan.files),
        tiers=list(plan.tiers),
        checks=[],
        execution_status=status,
        isolation_tier=IsolationTier.NONE,
        outcomes=outcomes,
    )
