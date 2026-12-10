"""Pure validation rules for a dossier record.

Each rule is a function over ``RuleContext`` returning findings. Rules never
mutate the record and never render prose: the linter validates the canonical
record, not the Markdown artifact.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol, cast

from aivony import policy
from aivony.inspect import (
    EXECUTION_TEMPLATE_ID,
    FAILURE_CLASSES,
    NO_TEMPLATE_ID,
    TEMPLATE_IDS,
)
from aivony.policy import POLICY_VERSION
from aivony.render.placeholders import PlaceholderError, compute_derived, expand_text
from aivony.types import (
    SCHEMA_VERSION,
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    CollectionSummaryRecord,
    Confidence,
    DataCodeCheck,
    DerivedValue,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    FigureCaption,
    FileLine,
    GapType,
    ImageTranscription,
    IndependenceStatus,
    IsolationTier,
    Locator,
    PageQuality,
    PageSpan,
    PaperStatus,
    ReportingGap,
    ResourceAccess,
    ResourceCard,
    SectionSpan,
    SheetCell,
    SourceKind,
    Span,
    SummaryAssertion,
    TableCell,
    ValidationFinding,
    ValidationReport,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
    locator_stable_str,
)

_PLACEHOLDER_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"\{\{\s*(?P<kind>span|derived)\s*:\s*(?P<id>[A-Za-z0-9_.-]+)\s*\}\}"
)
_NUMERIC_LITERAL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?%?(?!\w|\.\d)"
)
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
_WEAK_CONTRADICTION_TIERS: Final[frozenset[EvidenceTier]] = frozenset(
    {
        EvidenceTier.PAPER_TABLE,
        EvidenceTier.TRANSCRIPTION,
        EvidenceTier.NONE,
    }
)


class SpanResolver(Protocol):
    """Narrow store surface the linter needs; the repository satisfies it."""

    def get_span(self, span_id: str) -> Span | None:
        """Return the stored span with ``span_id`` or ``None``."""
        ...

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        """Return the stored derived value with ``derived_id`` or ``None``."""
        ...

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        """Whether a span, file, or file page sits in the quarantine manifest."""
        ...

    def get_policy_version(self, run_id: str) -> str | None:
        """Return the policy version recorded for the run, if any."""
        ...

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        """Return the stored parse quality for one paper."""
        ...


class CollectionSummaryResolver(Protocol):
    """Cross-paper lookup surface used to validate a collection summary.

    Unlike the per-paper resolver, every lookup names the paper that owns the
    span or claim. Span IDs restart per paper, so a resolver that ignored the
    paper would validate or reject the wrong citation.
    """

    def has_paper(self, paper_id: str) -> bool:
        """Whether the run contains ``paper_id``."""
        ...

    def get_claim(self, paper_id: str, claim_id: str) -> Claim | None:
        """Return the stored claim of ``paper_id`` or ``None``."""
        ...

    def resolve_locator(self, paper_id: str, locator: Locator) -> Span | None:
        """Return a stored span of ``paper_id`` that contains ``locator``."""
        ...

    def is_quarantined(
        self,
        paper_id: str,
        *,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        """Whether a span, file, or file page of ``paper_id`` is quarantined."""
        ...


@dataclass(frozen=True, slots=True)
class RuleContext:
    """Everything a rule needs: the record under test and its resolver."""

    record: DossierRecord
    resolver: SpanResolver
    run_id: str


type RuleFunction = Callable[[RuleContext], list[ValidationFinding]]


@dataclass(frozen=True, slots=True)
class _ProseField:
    """A model-authored prose field scanned for placeholders and literals.

    ``source_texts`` holds the stored claim and evidence text the field is
    allowed to quote verbatim; an empty tuple keeps the field conservative.
    """

    label: str
    text: str
    claim_id: str | None = None
    source_texts: tuple[str, ...] = ()


def check_schema(context: RuleContext) -> list[ValidationFinding]:
    """Validate versions, identifiers, status consistency, and cardinality."""
    record = context.record
    findings: list[ValidationFinding] = []
    if record.schema_version != SCHEMA_VERSION:
        findings.append(
            _finding(
                "schema",
                f"schema_version {record.schema_version!r} does not match {SCHEMA_VERSION!r}",
                context,
            )
        )
    if not record.paper_id.strip():
        findings.append(_finding("schema", "paper_id is empty", context))
    if not record.policy_version.strip():
        findings.append(_finding("schema", "policy_version is empty", context))
    if str(record.status) not in {status.value for status in PaperStatus}:
        findings.append(_finding("schema", f"unknown paper status {record.status!r}", context))

    if _is_system_record(record):
        if not _text(record.failure_reason):
            findings.append(
                _finding("schema", "a failed system record needs failure_reason", context)
            )
    elif record.failure_reason is not None:
        findings.append(_finding("schema", "an ok record must not carry failure_reason", context))

    claim_ids = [claim.id for claim in record.main_claims]
    if any(not claim_id.strip() for claim_id in claim_ids):
        findings.append(_finding("schema", "claim ids must not be empty", context))
    for duplicate in _duplicates(claim_ids):
        findings.append(_finding("schema", f"duplicate claim id {duplicate}", context))

    verdict_ids = [entry.claim_id for entry in record.evidence_check]
    for duplicate in _duplicates(verdict_ids):
        findings.append(_finding("schema", f"duplicate verdict for claim {duplicate}", context))

    centrals = [claim for claim in record.main_claims if claim.is_central]
    if len(centrals) > 1:
        findings.append(_finding("schema", "at most one claim can be central", context))
    for claim in centrals:
        if not claim.is_main:
            findings.append(
                _finding(
                    "schema",
                    "a central claim must also be a main claim",
                    context,
                    claim_id=claim.id,
                )
            )
    return findings


def check_required_sections(context: RuleContext) -> list[ValidationFinding]:
    """Ensure every required section has content, or is empty for a failure."""
    record = context.record
    findings: list[ValidationFinding] = []
    if record.status is PaperStatus.TOO_LONG:
        return _check_too_long_sections(record, context)
    if _is_system_record(record):
        if not _text(record.failure_reason):
            findings.append(
                _finding(
                    "required_sections",
                    "a failed system record needs failure_reason",
                    context,
                )
            )
        empty_checks: tuple[tuple[str, bool], ...] = (
            ("summary", bool(record.summary.strip())),
            ("main claims", bool(record.main_claims)),
            ("evidence check", bool(record.evidence_check)),
            ("reporting gaps", bool(record.reporting_gaps)),
            ("questions", bool(record.questions)),
            ("recommendation", record.recommendation is not None),
        )
        for section, has_content in empty_checks:
            if has_content:
                findings.append(
                    _finding(
                        "required_sections",
                        f"a failed system record must leave {section} empty",
                        context,
                    )
                )
        section = record.data_code_check
        if section != DataCodeCheck():
            findings.append(
                _finding(
                    "required_sections",
                    "a failed system record must leave the data and code section empty",
                    context,
                )
            )
        return findings

    if not record.summary.strip():
        findings.append(_finding("required_sections", "summary is missing", context))
    if not record.main_claims:
        findings.append(_finding("required_sections", "main claims are missing", context))
    if not record.evidence_check:
        findings.append(_finding("required_sections", "evidence check is missing", context))
    if record.recommendation is None:
        findings.append(_finding("required_sections", "recommendation is missing", context))
    elif not record.recommendation.rationale.strip():
        findings.append(_finding("required_sections", "recommendation rationale is empty", context))
    if record.data_code_check == DataCodeCheck():
        findings.append(
            _finding("required_sections", "data and code check section is missing", context)
        )
    return findings


def _check_too_long_sections(
    record: DossierRecord,
    context: RuleContext,
) -> list[ValidationFinding]:
    """Validate the optional sections of a too-long system record."""
    findings: list[ValidationFinding] = []
    if not record.sections_not_assessed:
        findings.append(
            _finding(
                "required_sections",
                "a too_long record must list the sections it did not assess",
                context,
            )
        )
    policy = _too_long_policy(record)
    if policy == "summarize" and not record.summary.strip():
        findings.append(
            _finding(
                "required_sections",
                "a summarized too-long record needs the deterministic extract summary",
                context,
            )
        )
    if record.recommendation is not None and not record.recommendation.rationale.strip():
        findings.append(
            _finding(
                "required_sections",
                "a too-long recommendation needs a rationale",
                context,
            )
        )
    return findings


def check_too_long(context: RuleContext) -> list[ValidationFinding]:
    """Enforce the honesty invariants of a too-long record.

    A too-long record is a system record: it can carry a deterministic summary
    and a capped recommendation, but it may not claim a verdict for a section it
    recorded as not assessed, and its confidence may not exceed ``medium``.
    """
    record = context.record
    if record.status is not PaperStatus.TOO_LONG:
        return []
    findings: list[ValidationFinding] = []
    if record.failure_reason is None or not record.failure_reason.strip():
        findings.append(
            _finding(
                "too_long",
                "a too_long record needs a failure_reason",
                context,
            )
        )
    if not record.sections_not_assessed:
        findings.append(
            _finding(
                "too_long",
                "a too_long record must list the sections it did not assess",
                context,
            )
        )
    missing = {section.strip().lower() for section in record.sections_not_assessed}
    too_long_policy = _too_long_policy(record)
    if too_long_policy == "stop":
        if record.main_claims or record.evidence_check:
            findings.append(
                _finding(
                    "too_long",
                    "a stop record must not carry claims or verdicts for unassessed text",
                    context,
                )
            )
        if record.recommendation is not None:
            findings.append(
                _finding(
                    "too_long",
                    "a stop record must not carry a recommendation",
                    context,
                )
            )
    for claim in record.main_claims:
        span = context.resolver.get_span(claim.span_id) if claim.span_id is not None else None
        if span is None or span.section is None:
            continue
        section = span.section.strip().lower()
        if section in missing:
            findings.append(
                _finding(
                    "too_long",
                    f"claim {claim.id} cites the unassessed section {span.section!r}",
                    context,
                    claim_id=claim.id,
                    span_id=claim.span_id,
                )
            )
    recommendation = record.recommendation
    if recommendation is not None:
        exceeds_cap = recommendation.confidence is Confidence.HIGH or (
            recommendation.confidence_percent is not None
            and recommendation.confidence_percent > policy.confidence_percent_cap(Confidence.MEDIUM)
        )
        if exceeds_cap:
            findings.append(
                _finding(
                    "too_long",
                    "a too-long recommendation confidence is capped at medium",
                    context,
                )
            )
    return findings


def check_summary_word_count(context: RuleContext) -> list[ValidationFinding]:
    """Reject a summary longer than 150 words after placeholder expansion."""
    expanded = _expanded_or_raw(context.record.summary, context)
    words = len(expanded.split())
    if words > 150:
        return [
            _finding(
                "summary_word_count",
                f"summary has {words} words after expansion; the limit is 150",
                context,
            )
        ]
    return []


def check_locator_resolution(context: RuleContext) -> list[ValidationFinding]:
    """Resolve every claim and evidence citation to a visible stored span."""
    record = context.record
    findings: list[ValidationFinding] = []
    for claim in record.main_claims:
        findings.extend(_check_claim_locator(claim, context))
        findings.extend(_check_claim_text(claim, context))
        quantitative = claim.quantitative
        if quantitative is not None:
            span = context.resolver.get_span(quantitative.source_span)
            if span is None:
                findings.append(
                    _finding(
                        "locator_resolution",
                        f"quantitative source span {quantitative.source_span} does not resolve",
                        context,
                        claim_id=claim.id,
                        span_id=quantitative.source_span,
                    )
                )
    for entry in record.evidence_check:
        for reference in entry.verdict.evidence_refs:
            findings.extend(
                _check_span_reference(
                    reference.span_id,
                    reference.locator,
                    f"evidence for claim {entry.claim_id}",
                    context,
                    claim_id=entry.claim_id,
                )
            )
            findings.extend(_check_evidence_text(reference, entry.claim_id, context))
    for check in record.data_code_check.checks:
        if check.evidence_ref is not None:
            findings.extend(
                _check_span_reference(
                    check.evidence_ref.span_id,
                    check.evidence_ref.locator,
                    f"check {check.check_id}",
                    context,
                    claim_id=check.claim_id,
                )
            )
            findings.extend(_check_evidence_text(check.evidence_ref, check.claim_id, context))
    return findings


def check_placeholder_resolution(context: RuleContext) -> list[ValidationFinding]:
    """Expand every placeholder and verify derived arithmetic against the record."""
    record = context.record
    findings: list[ValidationFinding] = []
    for field in _prose_fields(record, context.resolver):
        try:
            expand_text(field.text, record, context.resolver)
        except PlaceholderError as error:
            unknown = ", ".join(error.unknown_ids)
            findings.append(
                _finding(
                    "placeholder_resolution",
                    f"{field.label} references unknown ids: {unknown}",
                    context,
                    claim_id=field.claim_id,
                )
            )
        except ValueError as error:
            findings.append(
                _finding(
                    "placeholder_resolution",
                    f"{field.label} cannot expand: {error}",
                    context,
                    claim_id=field.claim_id,
                )
            )
        findings.extend(_check_derived_mismatches(field, context))
        for match in _PLACEHOLDER_ID_RE.finditer(field.text):
            if match.group("kind") != "span":
                continue
            span = context.resolver.get_span(match.group("id"))
            if span is not None and not span.visible:
                findings.append(
                    _finding(
                        "placeholder_resolution",
                        f"{field.label} quotes a span that is not visible",
                        context,
                        claim_id=field.claim_id,
                        span_id=span.span_id,
                    )
                )
    return findings


def check_no_raw_numeric_literals(context: RuleContext) -> list[ValidationFinding]:
    """Reject reported numbers outside placeholders, except allowed or cited ones.

    A literal is allowed when the policy allowlist covers it (years, table or
    figure references, citation brackets, small counts) or when the exact token
    appears in the claim or the evidence text the prose field cites. Model-authored
    prose with no cited source stays conservative: every non-allowlisted literal
    is a finding.
    """
    findings: list[ValidationFinding] = []
    for field in _prose_fields(context.record, context.resolver):
        without_placeholders = _PLACEHOLDER_ID_RE.sub("", field.text)
        cited = _numeric_tokens(field.source_texts)
        seen: set[str] = set()
        for match in _NUMERIC_LITERAL_RE.finditer(without_placeholders):
            token = match.group(0)
            if token in seen:
                continue
            seen.add(token)
            if policy.is_allowed_numeric_literal(token):
                continue
            if token in cited:
                continue
            findings.append(
                _finding(
                    "numeric_literals",
                    f"{field.label} contains the raw numeric literal {token!r}",
                    context,
                    claim_id=field.claim_id,
                )
            )
    return findings


def check_verdict_vocabulary(context: RuleContext) -> list[ValidationFinding]:
    """Enforce the closed verdict, reason, basis, and claim-status vocabularies."""
    record = context.record
    findings: list[ValidationFinding] = []
    verdict_values = {value.value for value in VerdictValue}
    reason_values = {reason.value for reason in VerdictReason}
    basis_values = {basis.value for basis in BasisCode}
    status_values = {status.value for status in ClaimStatus}
    claim_ids = {claim.id for claim in record.main_claims}

    for claim in record.main_claims:
        if str(claim.status) not in status_values:
            findings.append(
                _finding(
                    "verdict_vocabulary",
                    f"claim status {claim.status!r} is not a claim status",
                    context,
                    claim_id=claim.id,
                )
            )
    for entry in record.evidence_check:
        verdict = entry.verdict
        if str(verdict.value) not in verdict_values:
            findings.append(
                _finding(
                    "verdict_vocabulary",
                    f"verdict {verdict.value!r} is not one of the three allowed values",
                    context,
                    claim_id=entry.claim_id,
                )
            )
        if str(verdict.reason_code) not in reason_values:
            findings.append(
                _finding(
                    "verdict_vocabulary",
                    f"reason code {verdict.reason_code!r} is not in the policy vocabulary",
                    context,
                    claim_id=entry.claim_id,
                )
            )
        if str(verdict.basis_code) not in basis_values:
            findings.append(
                _finding(
                    "verdict_vocabulary",
                    f"basis code {verdict.basis_code!r} is not in the policy vocabulary",
                    context,
                    claim_id=entry.claim_id,
                )
            )
        if entry.claim_id not in claim_ids:
            findings.append(
                _finding(
                    "verdict_vocabulary",
                    f"verdict references unknown claim {entry.claim_id}",
                    context,
                    claim_id=entry.claim_id,
                )
            )
    return findings


def check_evidence_requirements(context: RuleContext) -> list[ValidationFinding]:
    """Enforce evidence, conflict, and reason-code requirements per verdict."""
    record = context.record
    findings: list[ValidationFinding] = []
    claims = {claim.id: claim for claim in record.main_claims}
    verdicts = {entry.claim_id: entry.verdict for entry in record.evidence_check}

    for entry in record.evidence_check:
        claim = claims.get(entry.claim_id)
        if claim is None:
            continue
        verdict = entry.verdict
        if claim.status is not ClaimStatus.OK:
            findings.append(
                _finding(
                    "evidence_requirements",
                    f"claim has status {claim.status.value} and must not carry a verdict",
                    context,
                    claim_id=claim.id,
                )
            )
            continue
        if verdict.value is VerdictValue.VERIFIED:
            if not verdict.evidence_refs:
                findings.append(
                    _finding(
                        "evidence_requirements",
                        "Verified requires at least one evidence reference",
                        context,
                        claim_id=claim.id,
                    )
                )
            if verdict.reason_code is not VerdictReason.EVIDENCE_SUPPORTS:
                findings.append(
                    _finding(
                        "evidence_requirements",
                        f"Verified is incompatible with reason {verdict.reason_code.value}",
                        context,
                        claim_id=claim.id,
                    )
                )
        elif verdict.value is VerdictValue.CONTRADICTED:
            if not verdict.evidence_refs:
                findings.append(
                    _finding(
                        "evidence_requirements",
                        "Contradicted requires at least one evidence reference",
                        context,
                        claim_id=claim.id,
                    )
                )
            elif not any(ref.matches_claim is False for ref in verdict.evidence_refs):
                findings.append(
                    _finding(
                        "evidence_requirements",
                        "Contradicted requires an evidence reference with matches_claim=False",
                        context,
                        claim_id=claim.id,
                    )
                )
            if verdict.reason_code in {
                VerdictReason.EVIDENCE_SUPPORTS,
                VerdictReason.NO_EVIDENCE,
            }:
                findings.append(
                    _finding(
                        "evidence_requirements",
                        f"Contradicted is incompatible with reason {verdict.reason_code.value}",
                        context,
                        claim_id=claim.id,
                    )
                )
            conflict_refs = [
                reference for reference in verdict.evidence_refs if reference.matches_claim is False
            ]
            if conflict_refs and all(
                reference.tier in _WEAK_CONTRADICTION_TIERS for reference in conflict_refs
            ):
                tiers = ", ".join(sorted({reference.tier.value for reference in conflict_refs}))
                findings.append(
                    _finding(
                        "contradicted_weak_tier",
                        (
                            f"Contradicted has only weak conflict tiers ({tiers}); "
                            "this is a data-integrity finding, not a scientific contradiction"
                        ),
                        context,
                        claim_id=claim.id,
                        span_id=conflict_refs[0].span_id,
                    )
                )
        elif verdict.value is VerdictValue.CANNOT_ASSESS:
            if verdict.reason_code is VerdictReason.EVIDENCE_SUPPORTS:
                findings.append(
                    _finding(
                        "evidence_requirements",
                        "Cannot be assessed cannot use reason evidence_supports",
                        context,
                        claim_id=claim.id,
                    )
                )
            conflict_span_ids = {
                reference.span_id
                for reference in verdict.evidence_refs
                if reference.matches_claim is False
            }
            if conflict_span_ids:
                if verdict.reason_code is not VerdictReason.EVIDENCE_CONFLICTS:
                    findings.append(
                        _finding(
                            "evidence_requirements",
                            (
                                "Cannot be assessed with conflict references requires reason "
                                f"{VerdictReason.EVIDENCE_CONFLICTS.value}"
                            ),
                            context,
                            claim_id=claim.id,
                        )
                    )
                if not _has_data_integrity_gap(record.reporting_gaps, conflict_span_ids):
                    findings.append(
                        _finding(
                            "data_integrity_gap_missing",
                            (
                                "Cannot be assessed with conflict references requires a "
                                "documented_problem reporting gap with basis_refs covering "
                                + ", ".join(sorted(conflict_span_ids))
                            ),
                            context,
                            claim_id=claim.id,
                        )
                    )

    for claim in record.main_claims:
        if claim.is_main and claim.status is ClaimStatus.OK and claim.id not in verdicts:
            findings.append(
                _finding(
                    "evidence_requirements",
                    "main claim has no verdict",
                    context,
                    claim_id=claim.id,
                )
            )
    return findings


def check_matrix(context: RuleContext) -> list[ValidationFinding]:
    """Require the policy matrix row for every Verified verdict."""
    record = context.record
    findings: list[ValidationFinding] = []
    claims = {claim.id: claim for claim in record.main_claims}
    for entry in record.evidence_check:
        verdict = entry.verdict
        if verdict.value is not VerdictValue.VERIFIED:
            continue
        claim = claims.get(entry.claim_id)
        if claim is None or claim.claim_type is None or not verdict.evidence_refs:
            continue
        tier = _strongest_tier(verdict.evidence_refs)
        if tier is None:
            continue
        if claim.claim_type is ClaimType.NOVELTY:
            findings.append(
                _finding(
                    "matrix",
                    "a novelty claim cannot be Verified",
                    context,
                    claim_id=claim.id,
                )
            )
            continue
        if not policy.verified_allowed(claim.claim_type, tier, verdict.basis_code):
            findings.append(
                _finding(
                    "matrix",
                    (
                        f"Verified claim {claim.id} ({claim.claim_type.value}) has no matrix row "
                        f"for tier {tier.value} and basis {verdict.basis_code.value}"
                    ),
                    context,
                    claim_id=claim.id,
                )
            )
        if all(
            reference.source_kind is SourceKind.VISION_TRANSCRIPTION
            for reference in verdict.evidence_refs
        ):
            findings.append(
                _finding(
                    "matrix",
                    "vision_transcription_only: a vision transcription cannot be the sole support",
                    context,
                    claim_id=claim.id,
                )
            )
        if verdict.reason_code is VerdictReason.VISION_TRANSCRIPTION_ONLY:
            findings.append(
                _finding(
                    "matrix",
                    "vision_transcription_only cannot support a Verified verdict",
                    context,
                    claim_id=claim.id,
                )
            )
    return findings


def check_type_disputes(context: RuleContext) -> list[ValidationFinding]:
    """Require a structured dispute for a reviewer-changed claim type."""
    findings: list[ValidationFinding] = []
    for claim in context.record.main_claims:
        if claim.status is not ClaimStatus.OK:
            # A claim-scoped failure has no reliable type to validate.
            continue
        if claim.claim_type is None:
            findings.append(
                _finding(
                    "type_disputes",
                    "claim has no claim type",
                    context,
                    claim_id=claim.id,
                )
            )
        if claim.claim_type_source is None:
            findings.append(
                _finding(
                    "type_disputes",
                    "claim has no claim_type_source",
                    context,
                    claim_id=claim.id,
                )
            )
        dispute = claim.type_dispute
        if dispute is None:
            if claim.claim_type_source is ClaimTypeSource.REVIEWER_DISPUTE:
                findings.append(
                    _finding(
                        "type_disputes",
                        "a reviewer-disputed type requires a structured TypeDispute",
                        context,
                        claim_id=claim.id,
                    )
                )
            continue
        if dispute.claim_id != claim.id:
            findings.append(
                _finding(
                    "type_disputes",
                    "TypeDispute.claim_id does not match the claim",
                    context,
                    claim_id=claim.id,
                )
            )
        if dispute.proposed_type != claim.claim_type:
            findings.append(
                _finding(
                    "type_disputes",
                    "TypeDispute.proposed_type does not match the final claim type",
                    context,
                    claim_id=claim.id,
                )
            )
        if dispute.original_type == dispute.proposed_type:
            findings.append(
                _finding(
                    "type_disputes",
                    "TypeDispute must record an actual type change",
                    context,
                    claim_id=claim.id,
                )
            )
        if not dispute.reason.strip():
            findings.append(
                _finding(
                    "type_disputes",
                    "TypeDispute.reason is empty",
                    context,
                    claim_id=claim.id,
                )
            )
        if dispute.rerun_result is not None and dispute.rerun_result != claim.claim_type:
            findings.append(
                _finding(
                    "type_disputes",
                    "TypeDispute.rerun_result does not match the final claim type",
                    context,
                    claim_id=claim.id,
                )
            )
    return findings


def check_confidence(context: RuleContext) -> list[ValidationFinding]:
    """Enforce the per-claim evidence confidence and the recommendation percentage."""
    record = context.record
    if _is_system_record(record):
        return []
    findings: list[ValidationFinding] = []
    for entry in record.evidence_check:
        verdict = entry.verdict
        expected = _expected_evidence_confidence(verdict)
        if verdict.evidence_confidence is not expected:
            findings.append(
                _finding(
                    "confidence",
                    (
                        f"evidence_confidence {verdict.evidence_confidence.value} does not match "
                        f"the tier mapping ({expected.value})"
                    ),
                    context,
                    claim_id=entry.claim_id,
                )
            )
        if not verdict.evidence_confidence_rationale.strip():
            findings.append(
                _finding(
                    "confidence",
                    "evidence_confidence_rationale is empty",
                    context,
                    claim_id=entry.claim_id,
                )
            )

    recommendation = record.recommendation
    if recommendation is not None:
        percent = recommendation.confidence_percent
        if percent is None:
            findings.append(
                _finding(
                    "confidence",
                    "recommendation confidence_percent is missing",
                    context,
                )
            )
        else:
            expected_level = policy.confidence_level(percent)
            if recommendation.confidence is not expected_level:
                findings.append(
                    _finding(
                        "confidence",
                        (
                            f"recommendation confidence {recommendation.confidence.value} does "
                            f"not match the percentage {percent} ({expected_level.value})"
                        ),
                        context,
                    )
                )
        if not recommendation.rationale.strip():
            findings.append(
                _finding(
                    "confidence",
                    "recommendation rationale is empty",
                    context,
                )
            )
    return findings


def check_recommendation(context: RuleContext) -> list[ValidationFinding]:
    """Compare the recorded recommendation with the deterministic function."""
    record = context.record
    if record.status is PaperStatus.TOO_LONG:
        # A partial extract cannot reproduce the full policy decision; the cap
        # and the no-fabricated-coverage rule are enforced by ``check_too_long``.
        return []
    if _is_system_record(record):
        if record.recommendation is not None:
            return [
                _finding(
                    "recommendation",
                    "a failed system record must not carry a recommendation",
                    context,
                )
            ]
        return []
    verdicts = {entry.claim_id: entry.verdict for entry in record.evidence_check}
    expected = policy.recommendation_for(
        record.main_claims,
        verdicts,
        [],
        record.reporting_gaps,
    )
    if expected is None:
        if record.recommendation is not None:
            return [
                _finding(
                    "recommendation",
                    "no main claims were extracted; the paper must be a failed system record",
                    context,
                )
            ]
        return []
    recommendation = record.recommendation
    if recommendation is None:
        return [
            _finding(
                "recommendation",
                f"recommendation is missing; the policy requires {expected.value}",
                context,
            )
        ]
    if recommendation.decision is not expected:
        return [
            _finding(
                "recommendation",
                (
                    f"recommendation {recommendation.decision.value} does not match "
                    f"the policy decision {expected.value}"
                ),
                context,
            )
        ]
    return []


def check_basis_refs(context: RuleContext) -> list[ValidationFinding]:
    """Resolve basis references and enforce gap and question inference rules."""
    record = context.record
    findings: list[ValidationFinding] = []
    for entry in record.evidence_check:
        for reference in entry.verdict.basis_refs:
            if not _ref_resolves(reference, record, context):
                findings.append(
                    _finding(
                        "basis_refs",
                        f"verdict basis reference {reference!r} does not resolve",
                        context,
                        claim_id=entry.claim_id,
                    )
                )
    for gap in record.reporting_gaps:
        if gap.gap_type is GapType.DOCUMENTED_PROBLEM and gap.inference:
            findings.append(
                _finding(
                    "basis_refs",
                    f"documented problem {gap.id} cannot be marked as inference",
                    context,
                )
            )
        if not gap.inference and not gap.basis_refs:
            findings.append(
                _finding(
                    "basis_refs",
                    f"reporting gap {gap.id} needs a basis reference or an inference reason",
                    context,
                )
            )
        if gap.inference and not _text(gap.inference_reason):
            findings.append(
                _finding(
                    "basis_refs",
                    f"inference gap {gap.id} needs an inference_reason",
                    context,
                )
            )
        for reference in gap.basis_refs:
            if not _ref_resolves(reference, record, context):
                findings.append(
                    _finding(
                        "basis_refs",
                        f"gap basis reference {reference!r} does not resolve",
                        context,
                    )
                )
    for question in record.questions:
        if not question.inference and not question.basis_refs:
            findings.append(
                _finding(
                    "basis_refs",
                    "question needs a basis reference or an inference reason",
                    context,
                )
            )
        if question.inference and not _text(question.inference_reason):
            findings.append(
                _finding(
                    "basis_refs",
                    "inference question needs an inference_reason",
                    context,
                )
            )
        for reference in question.basis_refs:
            if not _ref_resolves(reference, record, context):
                findings.append(
                    _finding(
                        "basis_refs",
                        f"question basis reference {reference!r} does not resolve",
                        context,
                    )
                )
    recommendation = record.recommendation
    if not _is_system_record(record) and recommendation is not None:
        if not recommendation.basis_refs:
            findings.append(
                _finding(
                    "basis_refs",
                    "recommendation needs at least one basis reference",
                    context,
                )
            )
        for reference in recommendation.basis_refs:
            if not _ref_resolves(reference, record, context):
                findings.append(
                    _finding(
                        "basis_refs",
                        f"recommendation basis reference {reference!r} does not resolve",
                        context,
                    )
                )
    return findings


def check_resource_evidence(context: RuleContext) -> list[ValidationFinding]:
    """Allow ``independent_data`` only for an accessible, independent resource.

    A resource ref must match a catalog card stored for this run, be open,
    independent, in scope, and carry a content hash. Missing, controlled,
    forbidden, or fabricated cards are rejected, so a fetch failure can never
    become evidence.
    """
    record = context.record
    findings: list[ValidationFinding] = []
    cards = _metadata_cards(record)
    for entry in record.evidence_check:
        for reference in entry.verdict.evidence_refs:
            if reference.tier is not EvidenceTier.INDEPENDENT_DATA:
                continue
            findings.extend(_check_independent_reference(reference, entry.claim_id, cards, context))
    for check in record.data_code_check.checks:
        reference = check.evidence_ref
        if reference is None or reference.tier is not EvidenceTier.INDEPENDENT_DATA:
            continue
        findings.extend(_check_independent_reference(reference, check.claim_id, cards, context))
    return findings


def _check_independent_reference(
    reference: EvidenceRef,
    claim_id: str | None,
    cards: list[ResourceCard],
    context: RuleContext,
) -> list[ValidationFinding]:
    """Validate one reference that claims the independent-data tier."""
    card = next(
        (
            candidate
            for candidate in cards
            if candidate.evidence_id == reference.span_id
            or candidate.resource_id == reference.span_id
        ),
        None,
    )
    label = f"evidence for claim {claim_id}" if claim_id is not None else "evidence"
    if card is None:
        return [
            _finding(
                "independent_data",
                (
                    f"{label} cites {reference.span_id} at independent_data but the run "
                    "has no matching resource catalog card"
                ),
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        ]
    findings: list[ValidationFinding] = []
    if card.failure_class is not None:
        findings.append(
            _finding(
                "independent_data",
                (
                    f"{label} cites resource {card.evidence_id} at independent_data, "
                    f"but the fetch failed with {card.failure_class}"
                ),
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        )
    if card.access_status is not ResourceAccess.OPEN:
        findings.append(
            _finding(
                "independent_data",
                (
                    f"{label} cites resource {card.evidence_id} at independent_data, "
                    f"but its access status is {card.access_status.value}"
                ),
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        )
    if card.independence is not IndependenceStatus.INDEPENDENT:
        findings.append(
            _finding(
                "independent_data",
                (
                    f"{label} cites resource {card.evidence_id} at independent_data, "
                    f"but its independence is {card.independence.value}"
                ),
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        )
    if not card.in_scope:
        findings.append(
            _finding(
                "independent_data",
                f"{label} cites an out-of-scope resource {card.evidence_id}",
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        )
    if card.sha256 is None:
        findings.append(
            _finding(
                "independent_data",
                f"{label} cites resource {card.evidence_id} without a content hash",
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        )
    if not isinstance(reference.locator, FileLine | SheetCell):
        findings.append(
            _finding(
                "independent_data",
                (
                    f"{label} cites resource {card.evidence_id} without a locator over "
                    "the cached resource catalog"
                ),
                context,
                claim_id=claim_id,
                span_id=reference.span_id,
            )
        )
    getter = cast(Any, getattr(context.resolver, "get_resource", None))
    if callable(getter):
        stored = cast(
            ResourceCard | None,
            getter(context.run_id, context.record.paper_id, card.resource_id),
        )
        if stored is None:
            findings.append(
                _finding(
                    "independent_data",
                    (
                        f"{label} cites resource {card.evidence_id} but no stored "
                        "resource card backs it"
                    ),
                    context,
                    claim_id=claim_id,
                    span_id=reference.span_id,
                )
            )
        elif (
            stored.access_status is not card.access_status
            or stored.independence is not card.independence
            or stored.sha256 != card.sha256
            or stored.failure_class != card.failure_class
            or stored.in_scope != card.in_scope
        ):
            findings.append(
                _finding(
                    "independent_data",
                    (
                        f"{label} catalog card for {card.evidence_id} does not match the "
                        "stored resource record"
                    ),
                    context,
                    claim_id=claim_id,
                    span_id=reference.span_id,
                )
            )
    return findings


def _metadata_cards(record: DossierRecord) -> list[ResourceCard]:
    """Parse the catalog cards stored in dossier metadata, ignoring bad rows."""
    raw = record.metadata.get("resource_catalog")
    if not isinstance(raw, list):
        return []
    cards: list[ResourceCard] = []
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            continue
        try:
            cards.append(ResourceCard.model_validate(item))
        except ValueError:
            continue
    return cards


def check_quarantine(context: RuleContext) -> list[ValidationFinding]:
    """Reject any citation, claim, evidence, or placeholder touching quarantine."""
    record = context.record
    findings: list[ValidationFinding] = []
    for claim in record.main_claims:
        if _is_quarantined(claim.span_id, claim.locator, context):
            findings.append(
                _finding(
                    "quarantine",
                    "claim resolves to a quarantined span, file, or page",
                    context,
                    claim_id=claim.id,
                    span_id=claim.span_id,
                )
            )
    for entry in record.evidence_check:
        for reference in entry.verdict.evidence_refs:
            if _is_quarantined(reference.span_id, reference.locator, context):
                findings.append(
                    _finding(
                        "quarantine",
                        "evidence reference resolves to quarantine",
                        context,
                        claim_id=entry.claim_id,
                        span_id=reference.span_id,
                    )
                )
    for check in record.data_code_check.checks:
        if check.evidence_ref is not None and _is_quarantined(
            check.evidence_ref.span_id,
            check.evidence_ref.locator,
            context,
        ):
            findings.append(
                _finding(
                    "quarantine",
                    f"check {check.check_id} references quarantine",
                    context,
                    claim_id=check.claim_id,
                    span_id=check.evidence_ref.span_id,
                )
            )
    for field in _prose_fields(record, context.resolver):
        for match in _PLACEHOLDER_ID_RE.finditer(field.text):
            if match.group("kind") != "span":
                continue
            span_id = match.group("id")
            if context.resolver.is_quarantined(span_id=span_id):
                findings.append(
                    _finding(
                        "quarantine",
                        f"{field.label} quotes a quarantined span",
                        context,
                        claim_id=field.claim_id,
                        span_id=span_id,
                    )
                )
    return findings


def check_check_results(context: RuleContext) -> list[ValidationFinding]:
    """Validate structured check results, their statuses, and their evidence.

    An ``ok`` result must name a known template, carry a non-empty output and
    reported value, and resolve to a stored evidence ref whose tier, source kind,
    and match flag agree with the result. A non-ok result must carry an explicit
    reason and must not present a locator or evidence ref, so an invented or
    unrun check cannot pass as support.
    """
    record = context.record
    findings: list[ValidationFinding] = []
    claim_ids = {claim.id for claim in record.main_claims}
    checks = record.data_code_check.checks
    for duplicate in _duplicates([check.check_id for check in checks]):
        findings.append(_finding("check_results", f"duplicate check id {duplicate}", context))
    for check in checks:
        findings.extend(_check_one_check(check, claim_ids, context))
    return findings


def _check_one_check(
    check: CheckResult,
    claim_ids: set[str],
    context: RuleContext,
) -> list[ValidationFinding]:
    """Validate one structured check result."""
    findings: list[ValidationFinding] = []
    if not check.check_id.strip():
        findings.append(_finding("check_results", "check id is empty", context))
    if check.claim_id not in claim_ids:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} references unknown claim {check.claim_id}",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.status is CheckStatus.OK:
        findings.extend(_check_ok_result(check, context))
    else:
        findings.extend(_check_non_ok_result(check, context))
    if check.template_id == EXECUTION_TEMPLATE_ID:
        findings.extend(_check_execution_result(check, context))
    if check.locator is not None and _is_quarantined(None, check.locator, context):
        findings.append(
            _finding(
                "quarantine",
                f"check {check.check_id} locator references quarantine",
                context,
                claim_id=check.claim_id,
            )
        )
    return findings


def _check_ok_result(check: CheckResult, context: RuleContext) -> list[ValidationFinding]:
    """Validate the invariants of a completed check result."""
    findings: list[ValidationFinding] = []
    if check.template_id not in TEMPLATE_IDS and check.template_id != EXECUTION_TEMPLATE_ID:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} claims ok with unknown template {check.template_id!r}",
                context,
                claim_id=check.claim_id,
            )
        )
    if not _text(check.output):
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} is ok without an output",
                context,
                claim_id=check.claim_id,
            )
        )
    if not _text(check.reported_value):
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} is ok without a reported value",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.locator is None:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} is ok without a locator",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.tier is EvidenceTier.NONE:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} is ok without an evidence tier",
                context,
                claim_id=check.claim_id,
            )
        )
    reference = check.evidence_ref
    if reference is None:
        findings.append(
            _finding(
                "invented_check_result",
                f"check {check.check_id} claims ok without a stored evidence reference",
                context,
                claim_id=check.claim_id,
            )
        )
        return findings
    if reference.tier is not check.tier:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} evidence tier does not match the result",
                context,
                claim_id=check.claim_id,
                span_id=reference.span_id,
            )
        )
    if reference.source_kind is not check.source_kind:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} source kind does not match the result",
                context,
                claim_id=check.claim_id,
                span_id=reference.span_id,
            )
        )
    expected_match = check.inputs.get("match")
    if not isinstance(expected_match, bool):
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} has no boolean match flag",
                context,
                claim_id=check.claim_id,
            )
        )
    elif reference.matches_claim is not expected_match:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} match flag disagrees with its evidence reference",
                context,
                claim_id=check.claim_id,
                span_id=reference.span_id,
            )
        )
    if check.locator is not None and locator_stable_str(check.locator) != locator_stable_str(
        reference.locator
    ):
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} locator disagrees with its evidence reference",
                context,
                claim_id=check.claim_id,
                span_id=reference.span_id,
            )
        )
    return findings


def _check_non_ok_result(check: CheckResult, context: RuleContext) -> list[ValidationFinding]:
    """Validate the honest not-run invariants of a non-ok check result."""
    findings: list[ValidationFinding] = []
    reason = check.inputs.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} has status {check.status.value} without a reason",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.template_id not in TEMPLATE_IDS and check.template_id not in {
        NO_TEMPLATE_ID,
        EXECUTION_TEMPLATE_ID,
    }:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} has an unknown template {check.template_id!r}",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.locator is not None:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} did not run but carries a locator",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.evidence_ref is not None:
        findings.append(
            _finding(
                "invented_check_result",
                f"check {check.check_id} did not run but carries evidence",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.tier is not EvidenceTier.NONE:
        findings.append(
            _finding(
                "check_results",
                f"check {check.check_id} did not run but claims an evidence tier",
                context,
                claim_id=check.claim_id,
            )
        )
    return findings


_EXECUTION_PROVENANCE_REASONS: Final[frozenset[str]] = frozenset(
    {"unresolved_locator", "uncited_output"}
)
_EXECUTION_FAILURE_REASONS: Final[frozenset[str]] = FAILURE_CLASSES | _EXECUTION_PROVENANCE_REASONS


def _check_execution_result(
    check: CheckResult,
    context: RuleContext,
) -> list[ValidationFinding]:
    """Validate that an execution check cites a run and a resolvable line."""
    findings: list[ValidationFinding] = []
    execution_id = check.inputs.get("execution_id")
    command = check.inputs.get("command")
    if not isinstance(execution_id, str) or not execution_id.strip():
        findings.append(
            _finding(
                "execution_check",
                f"code check {check.check_id} has no execution_id",
                context,
                claim_id=check.claim_id,
            )
        )
    if not isinstance(command, str) or not command.strip():
        findings.append(
            _finding(
                "execution_check",
                f"code check {check.check_id} has no command",
                context,
                claim_id=check.claim_id,
            )
        )
    if check.status is CheckStatus.OK:
        if check.locator is None or check.locator.kind != "file_line":
            findings.append(
                _finding(
                    "execution_check",
                    f"code check {check.check_id} is ok without a file_line locator",
                    context,
                    claim_id=check.claim_id,
                )
            )
        if check.tier is EvidenceTier.NONE:
            findings.append(
                _finding(
                    "execution_check",
                    f"code check {check.check_id} is ok without an evidence tier",
                    context,
                    claim_id=check.claim_id,
                )
            )
    else:
        reason = check.inputs.get("reason")
        if not isinstance(reason, str) or reason not in _EXECUTION_FAILURE_REASONS:
            findings.append(
                _finding(
                    "execution_check",
                    f"code check {check.check_id} failed with an unknown failure class {reason!r}",
                    context,
                    claim_id=check.claim_id,
                )
            )
    return findings


def check_execution_consistency(context: RuleContext) -> list[ValidationFinding]:
    """Validate the dossier's execution status, tier, and code checks agree.

    A code check cannot exist without an execution status, an ``ok`` execution
    cannot claim no isolation tier, and a disabled run cannot present executed
    checks. This keeps a failed or disabled execution from masquerading as a
    successful scientific result.
    """
    section = context.record.data_code_check
    findings: list[ValidationFinding] = []
    code_checks = [check for check in section.checks if check.template_id == EXECUTION_TEMPLATE_ID]
    if not code_checks:
        if section.execution_status is CheckStatus.OK and section.isolation_tier is (
            IsolationTier.NONE
        ):
            findings.append(
                _finding(
                    "execution_check",
                    "execution status is ok without an isolation tier",
                    context,
                )
            )
        return findings
    if section.execution_status is CheckStatus.EXECUTION_DISABLED:
        findings.append(
            _finding(
                "execution_check",
                "code checks exist but the dossier records execution_disabled",
                context,
            )
        )
    elif section.execution_status is CheckStatus.NOT_RUN:
        findings.append(
            _finding(
                "execution_check",
                "code checks exist but the dossier records the execution as not run",
                context,
            )
        )
    if section.isolation_tier is IsolationTier.NONE:
        findings.append(
            _finding(
                "execution_check",
                "code checks exist without an isolation tier",
                context,
            )
        )
    return findings


def check_policy_version(context: RuleContext) -> list[ValidationFinding]:
    """Reject policy-version drift between the record, policy, and run."""
    record = context.record
    findings: list[ValidationFinding] = []
    if record.policy_version != POLICY_VERSION:
        findings.append(
            _finding(
                "policy_version",
                (
                    f"record policy_version {record.policy_version!r} does not match "
                    f"the running policy {POLICY_VERSION!r}"
                ),
                context,
            )
        )
    stored = context.resolver.get_policy_version(context.run_id)
    if stored is None:
        findings.append(
            _finding(
                "policy_version",
                f"run {context.run_id} has no recorded policy version",
                context,
            )
        )
    elif stored != POLICY_VERSION:
        findings.append(
            _finding(
                "policy_version",
                f"run policy_version {stored!r} does not match {POLICY_VERSION!r}",
                context,
            )
        )
    return findings


def check_parse_quality(context: RuleContext) -> list[ValidationFinding]:
    """Check parse-quality file pages are well formed and match the stored data.

    Duplicates are keyed by ``(file, page)``, so an article and a supplement
    that both have a page 1 are distinct records. Every page must be 1-based
    within its own file.
    """
    record = context.record
    findings: list[ValidationFinding] = []
    keys = [(page.file, page.page) for page in record.parse_quality]
    for duplicate in _duplicates(keys):
        file, page = duplicate
        findings.append(
            _finding(
                "parse_quality",
                f"duplicate parse-quality page {page} for {file!r}",
                context,
            )
        )
    for page in record.parse_quality:
        if page.page < 1:
            findings.append(
                _finding(
                    "parse_quality",
                    f"parse-quality page {page.page} for {page.file!r} must be 1-based",
                    context,
                )
            )
        if page.skipped_reason is not None and not page.skipped_reason.strip():
            findings.append(
                _finding(
                    "parse_quality",
                    f"page {page.page} of {page.file!r} has an empty skipped_reason",
                    context,
                )
            )
    stored = context.resolver.get_parse_quality(context.run_id, record.paper_id)
    if stored and record.parse_quality != stored:
        stored_by_key = {(page.file, page.page): page for page in stored}
        recorded_by_key = {(page.file, page.page): page for page in record.parse_quality}
        missing = sorted(stored_by_key.keys() - recorded_by_key.keys())
        extra = sorted(recorded_by_key.keys() - stored_by_key.keys())
        changed = sorted(
            key
            for key in stored_by_key.keys() & recorded_by_key.keys()
            if stored_by_key[key] != recorded_by_key[key]
        )
        details = [
            *(f"missing {file!r} p. {page}" for file, page in missing),
            *(f"unknown {file!r} p. {page}" for file, page in extra),
            *(f"changed {file!r} p. {page}" for file, page in changed),
        ]
        findings.append(
            _finding(
                "parse_quality",
                "record parse_quality does not match the stored parse quality"
                + (": " + ", ".join(details) if details else ""),
                context,
            )
        )
    return findings


def _check_claim_locator(claim: Claim, context: RuleContext) -> list[ValidationFinding]:
    """Resolve one claim's source span and compare its locator."""
    if claim.span_id is None:
        if claim.locator is None:
            return [
                _finding(
                    "locator_resolution",
                    "claim has no source span or locator",
                    context,
                    claim_id=claim.id,
                )
            ]
        return [
            _finding(
                "locator_resolution",
                "claim has a locator but no span_id, so it cannot be resolved",
                context,
                claim_id=claim.id,
            )
        ]
    return _check_span_reference(
        claim.span_id,
        claim.locator,
        f"claim {claim.id}",
        context,
        claim_id=claim.id,
    )


def _check_claim_text(claim: Claim, context: RuleContext) -> list[ValidationFinding]:
    """Require the claim text to be contained in its stored span."""
    if claim.span_id is None:
        return []
    span = context.resolver.get_span(claim.span_id)
    if span is None or _text_supported(claim.text, span.text):
        return []
    return [
        _finding(
            "claim_text_mismatch",
            f"claim {claim.id} text is not contained in span {span.span_id}",
            context,
            claim_id=claim.id,
            span_id=span.span_id,
        )
    ]


def _check_evidence_text(
    reference: EvidenceRef,
    claim_id: str | None,
    context: RuleContext,
) -> list[ValidationFinding]:
    """Require evidence text to be a quote or prefix of its stored span."""
    span = context.resolver.get_span(reference.span_id)
    if span is None or _text_supported(reference.text, span.text):
        return []
    return [
        _finding(
            "evidence_text_mismatch",
            f"evidence text is not contained in span {span.span_id}",
            context,
            claim_id=claim_id,
            span_id=span.span_id,
        )
    ]


def _text_supported(text: str, source: str) -> bool:
    """Whether ``text`` is a normalized quote, prefix, or truncation of ``source``."""
    candidate = " ".join(text.split())
    if not candidate:
        return False
    normalized_source = " ".join(source.split())
    if candidate in normalized_source:
        return True
    if candidate.endswith("…"):
        prefix = candidate[: -len("…")].rstrip()
        return bool(prefix) and prefix in normalized_source
    if candidate.endswith("..."):
        prefix = candidate[: -len("...")].rstrip()
        return bool(prefix) and prefix in normalized_source
    return False


def _check_span_reference(
    span_id: str,
    locator: Locator | None,
    label: str,
    context: RuleContext,
    *,
    claim_id: str | None = None,
) -> list[ValidationFinding]:
    """Resolve a span, verify visibility and text hash, and compare locators."""
    span = context.resolver.get_span(span_id)
    if span is None:
        return [
            _finding(
                "locator_resolution",
                f"{label} references unknown span {span_id}",
                context,
                claim_id=claim_id,
                span_id=span_id,
            )
        ]
    findings: list[ValidationFinding] = []
    if not span.visible:
        findings.append(
            _finding(
                "locator_resolution",
                f"{label} references a span that is not visible",
                context,
                claim_id=claim_id,
                span_id=span_id,
            )
        )
    expected_hash = _sha256(span.text)
    if span.text_hash != expected_hash:
        findings.append(
            _finding(
                "locator_resolution",
                f"{label} span {span_id} text_hash does not match its text",
                context,
                claim_id=claim_id,
                span_id=span_id,
            )
        )
    if locator is None:
        return findings
    try:
        stored_locator = span.to_locator()
    except ValueError as error:
        findings.append(
            _finding(
                "locator_resolution",
                f"{label} span {span_id} cannot build a locator: {error}",
                context,
                claim_id=claim_id,
                span_id=span_id,
            )
        )
        return findings
    stable_match = locator_stable_str(locator) == locator_stable_str(stored_locator)
    if stable_match and locator.text_hash is not None and locator.text_hash != span.text_hash:
        findings.append(
            _finding(
                "locator_resolution",
                f"{label} locator text_hash does not match span {span_id}",
                context,
                claim_id=claim_id,
                span_id=span_id,
            )
        )
    if not _locator_compatible(locator, stored_locator):
        findings.append(
            _finding(
                "locator_resolution",
                f"{label} locator does not match the stored span {span_id}",
                context,
                claim_id=claim_id,
                span_id=span_id,
            )
        )
    return findings


def _locator_compatible(reference: Locator, stored: Locator) -> bool:
    """Whether a citation locator points at or inside the stored span locator."""
    if locator_stable_str(reference) == locator_stable_str(stored):
        return True
    if isinstance(reference, PageSpan) and isinstance(stored, PageSpan):
        return (
            reference.file == stored.file
            and reference.page == stored.page
            and stored.char_start <= reference.char_start
            and reference.char_end <= stored.char_end
        )
    if isinstance(reference, SectionSpan) and isinstance(stored, SectionSpan):
        return (
            reference.file == stored.file
            and reference.section == stored.section
            and stored.char_start <= reference.char_start
            and reference.char_end <= stored.char_end
        )
    if isinstance(reference, FigureCaption) and isinstance(stored, FigureCaption):
        return (
            reference.file == stored.file
            and reference.page == stored.page
            and reference.figure_id == stored.figure_id
            and stored.char_start <= reference.char_start
            and reference.char_end <= stored.char_end
        )
    return False


def _check_derived_mismatches(
    field: _ProseField,
    context: RuleContext,
) -> list[ValidationFinding]:
    """Recompute derived placeholders and compare to the recorded output."""
    findings: list[ValidationFinding] = []
    seen: set[str] = set()
    for match in _PLACEHOLDER_ID_RE.finditer(field.text):
        if match.group("kind") != "derived":
            continue
        identifier = match.group("id")
        if identifier in seen:
            continue
        seen.add(identifier)
        value = context.resolver.get_derived_value(identifier)
        if value is None or value.computed_output is None:
            continue
        try:
            recomputed = compute_derived(value, context.resolver)
        except PlaceholderError as error:
            unknown = ", ".join(error.unknown_ids)
            findings.append(
                _finding(
                    "placeholder_resolution",
                    f"{field.label} derived {identifier} has unknown inputs: {unknown}",
                    context,
                    claim_id=field.claim_id,
                )
            )
        except ValueError as error:
            findings.append(
                _finding(
                    "placeholder_resolution",
                    f"{field.label} derived {identifier} cannot be recomputed: {error}",
                    context,
                    claim_id=field.claim_id,
                )
            )
        else:
            if recomputed != value.computed_output:
                findings.append(
                    _finding(
                        "placeholder_resolution",
                        (
                            f"{field.label} derived {identifier} recomputes to {recomputed}, "
                            f"not {value.computed_output}"
                        ),
                        context,
                        claim_id=field.claim_id,
                    )
                )
    return findings


def _has_data_integrity_gap(
    gaps: list[ReportingGap],
    conflict_span_ids: set[str],
) -> bool:
    """Whether a documented, non-inference gap covers every conflict span."""
    for gap in gaps:
        if gap.gap_type is not GapType.DOCUMENTED_PROBLEM or gap.inference:
            continue
        if conflict_span_ids.issubset(set(gap.basis_refs)):
            return True
    return False


def _ref_resolves(reference: str, record: DossierRecord, context: RuleContext) -> bool:
    """Whether a basis reference names a claim, gap, span, or derived value."""
    if any(claim.id == reference for claim in record.main_claims):
        return True
    if any(gap.id == reference for gap in record.reporting_gaps):
        return True
    if context.resolver.get_span(reference) is not None:
        return True
    return context.resolver.get_derived_value(reference) is not None


def _is_quarantined(
    span_id: str | None,
    locator: Locator | None,
    context: RuleContext,
) -> bool:
    """Whether a span, its file, or its page intersects the quarantine manifest."""
    resolver = context.resolver
    if span_id is not None and resolver.is_quarantined(span_id=span_id):
        return True
    if locator is None:
        return False
    if resolver.is_quarantined(file=locator.file):
        return True
    page: int | None = None
    page_locator = isinstance(
        locator,
        PageSpan | SectionSpan | TableCell | FigureCaption | ImageTranscription,
    )
    if page_locator:
        page = locator.page
    return bool(page is not None and resolver.is_quarantined(file=locator.file, page=page))


def _expected_evidence_confidence(verdict: VerdictRecord) -> Confidence:
    """Return the lowest confidence implied by the verdict's evidence tiers."""
    if not verdict.evidence_refs:
        return policy.evidence_confidence(EvidenceTier.NONE)
    levels = [policy.evidence_confidence(reference.tier) for reference in verdict.evidence_refs]
    return min(levels, key=lambda level: _CONFIDENCE_ORDER[level])


def _strongest_tier(references: list[EvidenceRef]) -> EvidenceTier | None:
    """Return the strongest evidence tier cited by a verdict."""
    for tier in _TIER_ORDER:
        if any(reference.tier is tier for reference in references):
            return tier
    return None


def _prose_fields(record: DossierRecord, resolver: SpanResolver) -> list[_ProseField]:
    """Model-authored prose fields the linter scans with their cited sources."""
    fields: list[_ProseField] = [_ProseField("summary", record.summary)]
    claims = {claim.id: claim for claim in record.main_claims}
    for entry in record.evidence_check:
        verdict = entry.verdict
        sources: list[str] = []
        claim = claims.get(entry.claim_id)
        if claim is not None:
            sources.extend(_claim_source_texts(claim, resolver))
        for reference in verdict.evidence_refs:
            sources.append(reference.text)
            span = resolver.get_span(reference.span_id)
            if span is not None:
                sources.append(span.text)
        sources.extend(_reference_source_texts(verdict.basis_refs, claims, resolver))
        fields.append(
            _ProseField(
                "evidence_confidence_rationale",
                verdict.evidence_confidence_rationale,
                entry.claim_id,
                tuple(sources),
            )
        )
    for gap in record.reporting_gaps:
        fields.append(_ProseField(f"reporting gap {gap.id}", gap.text))
    for index, question in enumerate(record.questions, start=1):
        fields.append(_ProseField(f"question {index}", question.text))
    recommendation = record.recommendation
    if recommendation is not None:
        fields.append(
            _ProseField(
                "recommendation rationale",
                recommendation.rationale,
                None,
                tuple(_reference_source_texts(recommendation.basis_refs, claims, resolver)),
            )
        )
    return fields


def _claim_source_texts(claim: Claim, resolver: SpanResolver) -> list[str]:
    """Return the claim text and its stored source span text."""
    texts = [claim.text]
    if claim.span_id is not None:
        span = resolver.get_span(claim.span_id)
        if span is not None:
            texts.append(span.text)
    return texts


def _reference_source_texts(
    references: list[str],
    claims: dict[str, Claim],
    resolver: SpanResolver,
) -> list[str]:
    """Return the stored text behind claim, span, or derived basis references.

    Gap references are skipped on purpose: a gap is model-authored prose, not a
    source, so it must not launder a number into another field.
    """
    texts: list[str] = []
    for reference in references:
        claim = claims.get(reference)
        if claim is not None:
            texts.extend(_claim_source_texts(claim, resolver))
            continue
        span = resolver.get_span(reference)
        if span is not None:
            texts.append(span.text)
            continue
        derived = resolver.get_derived_value(reference)
        if derived is not None and derived.computed_output is not None:
            texts.append(derived.computed_output)
    return texts


def _numeric_tokens(texts: tuple[str, ...]) -> set[str]:
    """Return the numeric tokens present in the cited source texts."""
    tokens: set[str] = set()
    for text in texts:
        tokens.update(match.group(0) for match in _NUMERIC_LITERAL_RE.finditer(text))
    return tokens


def _expanded_or_raw(text: str, context: RuleContext) -> str:
    """Expand placeholders for counting, falling back to raw text on errors."""
    try:
        return expand_text(text, context.record, context.resolver).text
    except PlaceholderError:
        return text


def _sha256(text: str) -> str:
    """Hash stored span text exactly as the parser does."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _duplicates[T](values: list[T]) -> list[T]:
    """Return repeated values once, preserving first-seen order."""
    seen: set[T] = set()
    duplicates: list[T] = []
    for value in values:
        if value in seen and value not in duplicates:
            duplicates.append(value)
        seen.add(value)
    return duplicates


def _text(value: str | None) -> bool:
    """Whether an optional string has non-whitespace content."""
    return value is not None and bool(value.strip())


def _is_system_record(record: DossierRecord) -> bool:
    """Whether the record is a failed or too-long system record."""
    return record.status is not PaperStatus.OK


def _too_long_policy(record: DossierRecord) -> str:
    """Return the recorded too-long policy, defaulting to ``stop``."""
    value = record.metadata.get("too_long")
    if not isinstance(value, dict):
        return "stop"
    policy = cast(dict[str, object], value).get("policy")
    return policy if isinstance(policy, str) else "stop"


def _finding(
    rule: str,
    message: str,
    context: RuleContext,
    *,
    severity: Literal["error", "warning"] = "error",
    claim_id: str | None = None,
    span_id: str | None = None,
) -> ValidationFinding:
    """Build a finding tied to the record under test."""
    return ValidationFinding(
        rule=rule,
        message=message,
        severity=severity,
        paper_id=context.record.paper_id,
        claim_id=claim_id,
        span_id=span_id,
    )


def validate_collection_summary(
    record: CollectionSummaryRecord,
    resolver: CollectionSummaryResolver,
) -> ValidationReport:
    """Validate every cross-paper assertion before publication.

    An assertion must name at least one known paper and either (a) carry claim
    references plus a resolvable, non-quarantined locator for every referenced
    paper, or (b) be explicitly marked as inference with a reason. Any locator
    that is supplied is always resolved and checked for quarantine, even on an
    inference assertion.
    """
    findings: list[ValidationFinding] = []
    for section, assertions in (
        ("conflicts", record.conflicts),
        ("shared_data", record.shared_data),
        ("further_evidence", record.further_evidence),
    ):
        for index, assertion in enumerate(assertions, start=1):
            findings.extend(
                _check_collection_assertion(assertion, resolver, section=section, index=index)
            )
    return ValidationReport(paper_id="collection", findings=findings)


def _check_collection_assertion(
    assertion: SummaryAssertion,
    resolver: CollectionSummaryResolver,
    *,
    section: str,
    index: int,
) -> list[ValidationFinding]:
    """Validate one summary assertion and its cross-paper references."""
    label = f"{section} assertion {index}"
    findings: list[ValidationFinding] = []
    if not assertion.text.strip():
        findings.append(_collection_finding("collection_summary", f"{label} has no text"))
    if not assertion.paper_refs:
        findings.append(
            _collection_finding(
                "collection_summary",
                f"{label} has no paper references",
            )
        )
    for duplicate in _duplicates(assertion.paper_refs):
        findings.append(
            _collection_finding(
                "collection_summary",
                f"{label} repeats paper reference {duplicate}",
            )
        )
    for paper_id in assertion.paper_refs:
        if not resolver.has_paper(paper_id):
            findings.append(
                _collection_finding(
                    "collection_summary",
                    f"{label} references unknown paper {paper_id}",
                )
            )

    if assertion.inference:
        if not _text(assertion.inference_reason):
            findings.append(
                _collection_finding(
                    "collection_summary",
                    f"{label} is inference without an inference_reason",
                )
            )
    elif not assertion.claim_refs:
        findings.append(
            _collection_finding(
                "collection_summary",
                f"{label} needs a claim reference or an inference flag",
            )
        )

    claim_papers: set[str] = set()
    for reference in assertion.claim_refs:
        paper_id, separator, claim_id = reference.rpartition(":")
        if not separator or not paper_id or not claim_id:
            findings.append(
                _collection_finding(
                    "collection_summary",
                    f"{label} has a malformed claim reference {reference!r}; expected paper:claim",
                )
            )
            continue
        if paper_id not in assertion.paper_refs:
            findings.append(
                _collection_finding(
                    "collection_summary",
                    f"{label} claim reference {reference} names a paper outside paper_refs",
                )
            )
        claim = resolver.get_claim(paper_id, claim_id)
        if claim is None:
            findings.append(
                _collection_finding(
                    "collection_summary",
                    f"{label} references unknown claim {reference}",
                    claim_id=claim_id,
                )
            )
            continue
        claim_papers.add(paper_id)
        if claim.span_id is not None and resolver.is_quarantined(paper_id, span_id=claim.span_id):
            findings.append(
                _collection_finding(
                    "quarantine",
                    f"{label} cites a quarantined claim span",
                    claim_id=claim_id,
                    span_id=claim.span_id,
                )
            )
        if claim.locator is not None and _collection_quarantined(resolver, paper_id, claim.locator):
            findings.append(
                _collection_finding(
                    "quarantine",
                    f"{label} cites a claim locator in quarantine",
                    claim_id=claim_id,
                )
            )

    locator_papers: set[str] = set()
    if not assertion.inference and not assertion.locators:
        findings.append(
            _collection_finding(
                "collection_summary",
                f"{label} has no locator and is not marked as inference",
            )
        )
    for locator in assertion.locators:
        matched = False
        for paper_id in assertion.paper_refs:
            span = resolver.resolve_locator(paper_id, locator)
            if span is None:
                continue
            matched = True
            locator_papers.add(paper_id)
            if not span.visible:
                findings.append(
                    _collection_finding(
                        "locator_resolution",
                        f"{label} locator resolves to a span that is not visible",
                        span_id=span.span_id,
                    )
                )
            if resolver.is_quarantined(paper_id, span_id=span.span_id):
                findings.append(
                    _collection_finding(
                        "quarantine",
                        f"{label} locator resolves to a quarantined span",
                        span_id=span.span_id,
                    )
                )
            if _collection_quarantined(resolver, paper_id, locator):
                findings.append(
                    _collection_finding(
                        "quarantine",
                        f"{label} locator points at quarantine",
                    )
                )
        if not matched:
            findings.append(
                _collection_finding(
                    "locator_resolution",
                    f"{label} locator does not resolve in any referenced paper",
                )
            )

    if not assertion.inference:
        for paper_id in assertion.paper_refs:
            if paper_id not in claim_papers:
                findings.append(
                    _collection_finding(
                        "collection_summary",
                        f"{label} has no claim reference for paper {paper_id}",
                    )
                )
            if paper_id not in locator_papers:
                findings.append(
                    _collection_finding(
                        "collection_summary",
                        f"{label} has no locator for paper {paper_id}",
                    )
                )
    return findings


def _collection_quarantined(
    resolver: CollectionSummaryResolver,
    paper_id: str,
    locator: Locator,
) -> bool:
    """Whether a locator intersects the quarantine manifest of one paper."""
    if resolver.is_quarantined(paper_id, file=locator.file):
        return True
    page: int | None = None
    if isinstance(
        locator,
        PageSpan | SectionSpan | TableCell | FigureCaption | ImageTranscription,
    ):
        page = locator.page
    return bool(
        page is not None and resolver.is_quarantined(paper_id, file=locator.file, page=page)
    )


def _collection_finding(
    rule: str,
    message: str,
    *,
    claim_id: str | None = None,
    span_id: str | None = None,
) -> ValidationFinding:
    """Build a collection-level validation finding."""
    return ValidationFinding(
        rule=rule,
        message=message,
        severity="error",
        paper_id="collection",
        claim_id=claim_id,
        span_id=span_id,
    )


ALL_RULES: tuple[RuleFunction, ...] = (
    check_schema,
    check_required_sections,
    check_too_long,
    check_summary_word_count,
    check_locator_resolution,
    check_placeholder_resolution,
    check_no_raw_numeric_literals,
    check_verdict_vocabulary,
    check_evidence_requirements,
    check_matrix,
    check_type_disputes,
    check_confidence,
    check_recommendation,
    check_basis_refs,
    check_resource_evidence,
    check_quarantine,
    check_check_results,
    check_execution_consistency,
    check_policy_version,
    check_parse_quality,
)
