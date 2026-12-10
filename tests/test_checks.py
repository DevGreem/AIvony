"""Tests for deterministic data checks, verdict application, and storage.

The templates are exercised over small in-memory sheets and over the committed
CSV fixtures. The end-to-end tests wrap the recorded mock client so the
extractor marks one claim as quantitative without editing the shared mock
responses; every published dossier must still pass the linter.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any, cast

import pytest
from typer.testing import CliRunner

from aivony.cli.main import app
from aivony.inspect import apply_checks, not_run_checks, run_checks
from aivony.llm import LLMClient, LLMRequest, LLMResponse
from aivony.parse import SheetData, parse_folder
from aivony.parse.document import ParsedDocument
from aivony.policy import CONFIDENCE_FALLBACK_PERCENT, POLICY_VERSION
from aivony.service import ReviewService
from aivony.store import SCHEMA_VERSION, TABLES, Database, Repository
from aivony.types import (
    AppConfig,
    BasisCode,
    Caps,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    FileRecord,
    GapType,
    PageQuality,
    QuantitativeClaim,
    Recommendation,
    RecommendationDecision,
    Role,
    SourceKind,
    Span,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_CHECKS = Path(__file__).resolve().parent / "fixtures" / "checks"
_MOCK_RESPONSES = Path(__file__).resolve().parent / "fixtures" / "mock_responses.json"


class _QuantitativeLLM:
    """Wrap the recorded client and mark the first extracted claim quantitative."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Return the recorded response, changing only the extractor payload."""
        response = self._delegate.complete(role, request)
        if role is not Role.EXTRACTOR or response.data is None:
            return response
        payload: dict[str, Any] = copy.deepcopy(response.data)
        claims = payload.get("claims")
        if isinstance(claims, list) and claims:
            first = cast(list[Any], claims)[0]
            if isinstance(first, dict):
                cast(dict[str, Any], first)["quantitative"] = True
        return response.model_copy(update={"data": payload, "text": json.dumps(payload)})


class _UpgradeLLM(_QuantitativeLLM):
    """Mark the first claim quantitative and make the reviewer leave it unassessed."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Override only the reviewer's C1 verdict so the check can upgrade it."""
        response = super().complete(role, request)
        if role is not Role.REVIEWER or response.data is None:
            return response
        payload: dict[str, Any] = copy.deepcopy(response.data)
        verdicts = payload.get("verdicts")
        if isinstance(verdicts, list):
            for entry in cast(list[Any], verdicts):
                if isinstance(entry, dict) and cast(dict[str, Any], entry).get("claim_id") == "C1":
                    cast(dict[str, Any], entry).update(
                        {
                            "value": "Cannot be assessed",
                            "reason_code": "no_evidence",
                            "basis_code": "none",
                            "evidence_span_ids": [],
                            "conflict_span_ids": [],
                            "evidence_confidence": "low",
                            "evidence_confidence_rationale": "No direct evidence was cited.",
                        }
                    )
        return response.model_copy(update={"data": payload, "text": json.dumps(payload)})


def _file(path: str, tier: EvidenceTier) -> FileRecord:
    """Build a visible data file record."""
    return FileRecord(
        path=path,
        name=Path(path).name,
        sha256="0" * 64,
        label="data",
        tier=tier,
        visible=True,
        reason="data_file",
    )


def _sheet(
    *,
    file: str = "data.csv",
    sheet: str = "data",
    headers: list[str],
    rows: list[list[str]],
    dtypes: dict[str, str] | None = None,
    row_count: int | None = None,
) -> SheetData:
    """Build a bounded sheet description for a template test."""
    inferred = dtypes or {
        header: (
            "string"
            if any(not _is_number(row[index]) for row in rows if index < len(row))
            else "float"
        )
        for index, header in enumerate(headers)
    }
    return SheetData(
        file=file,
        sheet=sheet,
        headers=headers,
        row_count=len(rows) if row_count is None else row_count,
        dtypes=inferred,
        missing={header: 0 for header in headers},
        rows=rows,
        preview_chars=sum(len(cell) for row in rows for cell in row),
    )


def _is_number(value: str) -> bool:
    """Whether a cell can parse as a number."""
    try:
        _ = float(value)
    except ValueError:
        return False
    return True


def _parsed(sheets: list[SheetData], files: list[FileRecord] | None = None) -> ParsedDocument:
    """Build a parsed document carrying only data sheets."""
    return ParsedDocument(
        paper_id="paper-1",
        files=files or [_file(sheet.file, EvidenceTier.AUTHOR_DATA) for sheet in sheets],
        pages=[],
        tables=[],
        figures=[],
        spans=[],
        parse_quality=[PageQuality(file="paper.pdf", page=1, chars=100)],
        data_documents=sheets,
        text_docs=[],
    )


def _claim(
    *,
    claim_id: str = "C1",
    text: str,
    value: float | None,
    unit: str | None = None,
    numerator: float | None = None,
    denominator: float | None = None,
    claim_type: ClaimType = ClaimType.DESCRIPTIVE,
    is_main: bool = True,
    is_central: bool = False,
) -> Claim:
    """Build a quantitative claim for the checks."""
    return Claim(
        id=claim_id,
        text=text,
        claim_type=claim_type,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=is_main,
        is_central=is_central,
        quantitative=QuantitativeClaim(
            value=value,
            unit=unit,
            numerator=numerator,
            denominator=denominator,
            reported_text=text,
            source_span="S1",
        ),
    )


def _verdict(
    value: VerdictValue = VerdictValue.CANNOT_ASSESS,
    reason: VerdictReason = VerdictReason.NO_EVIDENCE,
    confidence: Confidence = Confidence.LOW,
    refs: list[EvidenceRef] | None = None,
) -> VerdictRecord:
    """Build a prior verdict for an apply test."""
    return VerdictRecord(
        value=value,
        reason_code=reason,
        basis_code=BasisCode.NONE,
        evidence_confidence=confidence,
        evidence_confidence_rationale="temporary rationale",
        evidence_refs=list(refs or []),
    )


def _record(
    claim: Claim,
    *,
    verdict: VerdictRecord | None = None,
    decision: RecommendationDecision = RecommendationDecision.MAJOR_REVISION,
    confidence: Confidence = Confidence.MEDIUM,
    confidence_percent: int | None = None,
) -> DossierRecord:
    """Build a minimal dossier record around one claim."""
    return DossierRecord(
        policy_version=POLICY_VERSION,
        paper_id="paper-1",
        summary="temporary summary",
        main_claims=[claim],
        evidence_check=[
            ClaimVerdict(claim_id=claim.id, verdict=verdict or _verdict()),
        ],
        data_code_check=DataCodeCheck(
            files=["data.csv"],
            tiers=[EvidenceTier.AUTHOR_DATA],
            execution_status=CheckStatus.EXECUTION_DISABLED,
            outcomes=["review only"],
        ),
        recommendation=Recommendation(
            decision=decision,
            confidence=confidence,
            confidence_percent=(
                CONFIDENCE_FALLBACK_PERCENT[confidence]
                if confidence_percent is None
                else confidence_percent
            ),
            rationale="temporary rationale",
            basis_refs=[claim.id],
        ),
    )


def _fixture_parsed(source: str) -> ParsedDocument:
    """Parse one CSV fixture as a visible author-data file."""
    record = _file(source, EvidenceTier.AUTHOR_DATA)
    return parse_folder([record], "paper-1", _CHECKS)


def _spans_by_id(parsed: ParsedDocument) -> dict[str, Span]:
    """Index the parsed spans by ID."""
    return {span.span_id: span for span in parsed.spans}


def test_row_count_template_matches_and_reports_a_mismatch() -> None:
    sheet = _sheet(headers=["id", "value"], rows=[["a", "1"], ["b", "2"], ["c", "3"]])
    parsed = _parsed([sheet])
    files = [_file("data.csv", EvidenceTier.AUTHOR_DATA)]

    matched = run_checks(
        parsed,
        [_claim(text="The dataset has 3 rows.", value=3)],
        files,
        Caps(),
    )
    assert len(matched) == 1
    assert matched[0].status is CheckStatus.OK
    assert matched[0].template_id == "row_count"
    assert matched[0].output is not None and "3" in matched[0].output
    assert matched[0].inputs["match"] is True
    assert matched[0].locator is not None

    mismatched = run_checks(
        parsed,
        [_claim(text="The dataset has 4 rows.", value=4)],
        files,
        Caps(),
    )
    assert mismatched[0].status is CheckStatus.OK
    assert mismatched[0].inputs["match"] is False
    assert mismatched[0].reported_value == "4"


def test_column_sum_needs_a_full_preview() -> None:
    full = _sheet(headers=["value"], rows=[["1"], ["2"], ["3"]])
    truncated = _sheet(
        headers=["value"],
        rows=[["1"], ["2"], ["3"]],
        row_count=10,
    )
    files = [_file("data.csv", EvidenceTier.AUTHOR_DATA)]

    matched = run_checks(
        _parsed([full]),
        [_claim(text="The total value was 6.", value=6)],
        files,
        Caps(),
    )
    assert matched[0].status is CheckStatus.OK
    assert matched[0].template_id == "column_sum"

    refused = run_checks(
        _parsed([truncated]),
        [_claim(text="The total value was 6.", value=6)],
        files,
        Caps(),
    )
    assert refused[0].status is CheckStatus.NO_TEMPLATE
    assert refused[0].inputs["reason"] == "slice_truncated"


def test_rate_template_matches_a_binary_column() -> None:
    sheet = _sheet(
        headers=["responded"], rows=[["1"], ["1"], ["0"], ["0"]], dtypes={"responded": "int"}
    )
    checks = run_checks(
        _parsed([sheet]),
        [_claim(text="The response rate was 50%.", value=50.0, unit="%")],
        [_file("data.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )

    assert checks[0].status is CheckStatus.OK
    assert checks[0].template_id == "rate_n_over_n"
    assert checks[0].inputs["match"] is True


def test_group_comparison_matches_the_named_group_mean() -> None:
    sheet = _sheet(
        headers=["participant_id", "group", "score"],
        rows=[
            ["P1", "intervention", "11.9"],
            ["P2", "intervention", "12.4"],
            ["P3", "intervention", "13.0"],
            ["P4", "intervention", "12.3"],
            ["P5", "control", "14.3"],
        ],
        dtypes={"participant_id": "string", "group": "string", "score": "float"},
        row_count=8,
    )
    checks = run_checks(
        _parsed([sheet]),
        [_claim(text="The mean score was 12.4 in the intervention group.", value=12.4)],
        [_file("data.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )

    assert checks[0].status is CheckStatus.OK
    assert checks[0].template_id == "group_comparison"
    assert checks[0].inputs["match"] is True
    assert checks[0].inputs["computed"] == "12.4"


def test_reported_delta_matches_two_numeric_columns() -> None:
    sheet = _sheet(
        headers=["before", "after"],
        rows=[["10", "12"], ["11", "13"], ["12", "14"]],
    )
    checks = run_checks(
        _parsed([sheet]),
        [_claim(text="The score increased by 2 points.", value=2.0)],
        [_file("data.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )

    assert checks[0].status is CheckStatus.OK
    assert checks[0].template_id == "reported_delta"
    assert checks[0].inputs["match"] is True


def test_ambiguous_match_records_candidates_instead_of_guessing() -> None:
    sheet = _sheet(headers=["left", "right"], rows=[["1", "1"], ["2", "2"], ["3", "3"]])
    checks = run_checks(
        _parsed([sheet]),
        [_claim(text="The total was 6.", value=6.0)],
        [_file("data.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )

    assert checks[0].status is CheckStatus.NO_TEMPLATE
    assert checks[0].inputs["reason"] == "ambiguous"
    candidates = cast(list[str], checks[0].inputs["candidates"])
    assert len(candidates) == 2


def test_a_named_column_is_not_replaced_by_another_columns_value() -> None:
    sheet = _sheet(
        headers=["score", "age"],
        rows=[["10", "30"], ["10", "33"], ["10", "36"]],
    )
    checks = run_checks(
        _parsed([sheet]),
        [_claim(text="The total score was 99.", value=99.0)],
        [_file("data.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )

    assert checks[0].status is CheckStatus.OK
    assert checks[0].inputs["match"] is False
    assert checks[0].inputs["headers"] == ["score"]


def test_missing_data_returns_no_template() -> None:
    checks = run_checks(
        _parsed([]),
        [_claim(text="The total score was 99.", value=99.0)],
        [],
        Caps(),
    )

    assert checks[0].status is CheckStatus.NO_TEMPLATE
    assert checks[0].inputs["reason"] == "no_matching_data"
    assert checks[0].locator is None


def test_unreadable_workbook_returns_failed(tmp_path: Path) -> None:
    _ = shutil.copyfile(_CHECKS / "unreadable.bin", tmp_path / "unreadable.xlsx")
    records = [_file("unreadable.xlsx", EvidenceTier.AUTHOR_DATA)]
    parsed = parse_folder(records, "paper-1", tmp_path)
    checks = run_checks(
        parsed,
        [_claim(text="The dataset has 3 rows.", value=3)],
        records,
        Caps(),
    )

    assert checks[0].status is CheckStatus.FAILED
    assert str(checks[0].inputs["reason"]).startswith("unreadable_data:")


def test_check_cap_is_two_and_results_are_deterministic() -> None:
    sheet = _sheet(headers=["value"], rows=[["1"], ["2"], ["3"]])
    claims = [
        _claim(claim_id=f"C{index}", text="The dataset has 3 rows.", value=3)
        for index in range(1, 4)
    ]
    parsed = _parsed([sheet])
    files = [_file("data.csv", EvidenceTier.AUTHOR_DATA)]

    first = run_checks(parsed, claims, files, Caps())
    second = run_checks(parsed, claims, files, Caps())

    assert first == second
    assert [check.status for check in first] == [
        CheckStatus.OK,
        CheckStatus.OK,
        CheckStatus.NOT_RUN,
    ]
    assert first[2].inputs["reason"] == "cap_reached"
    assert first[2].locator is None


def test_disabled_checks_record_user_disabled() -> None:
    claims = [
        _claim(claim_id=f"C{index}", text="The dataset has 3 rows.", value=3)
        for index in range(1, 4)
    ]

    checks = not_run_checks(claims, Caps())

    assert len(checks) == 2
    assert all(check.status is CheckStatus.NOT_RUN for check in checks)
    assert all(check.inputs["reason"] == "user_disabled" for check in checks)
    assert all(check.evidence_ref is None for check in checks)


def test_apply_support_materializes_evidence_and_upgrades_a_claim() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    checks = run_checks(parsed, [claim], [_file("groups.csv", EvidenceTier.AUTHOR_DATA)], Caps())
    record = _record(claim)

    applied = apply_checks(record, checks, _spans_by_id(parsed))

    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.VERIFIED
    assert verdict.reason_code is VerdictReason.EVIDENCE_SUPPORTS
    reference = verdict.evidence_refs[0]
    assert reference.tier is EvidenceTier.AUTHOR_DATA
    assert reference.source_kind is SourceKind.FILE
    assert applied.data_code_check.checks[0].evidence_ref == reference
    changes = cast(dict[str, Any], applied.metadata["checks"])["verdict_changes"]
    assert cast(list[dict[str, Any]], changes)[0]["prior_value"] == "Cannot be assessed"
    assert applied.recommendation is not None
    assert applied.recommendation.decision is RecommendationDecision.ACCEPT


def test_apply_strong_mismatch_contradicts_and_records_a_gap() -> None:
    parsed = _fixture_parsed("groups_mismatch.csv")
    claim = _claim(
        text="The mean score was 12.4 in the intervention group.",
        value=12.4,
        is_central=True,
    )
    checks = run_checks(
        parsed,
        [claim],
        [_file("groups_mismatch.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )
    record = _record(
        claim,
        verdict=_verdict(
            value=VerdictValue.VERIFIED,
            reason=VerdictReason.EVIDENCE_SUPPORTS,
            confidence=Confidence.MEDIUM,
        ),
        decision=RecommendationDecision.ACCEPT,
        confidence=Confidence.HIGH,
    )

    applied = apply_checks(record, checks, _spans_by_id(parsed))

    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.CONTRADICTED
    assert verdict.reason_code is VerdictReason.EVIDENCE_CONFLICTS
    assert any(reference.matches_claim is False for reference in verdict.evidence_refs)
    assert applied.recommendation is not None
    assert applied.recommendation.decision is RecommendationDecision.REJECT
    assert applied.reporting_gaps[0].gap_type is GapType.DOCUMENTED_PROBLEM
    assert applied.metadata["checks"]["confidence_stale"] is True


def test_apply_weak_mismatch_stays_a_finding() -> None:
    parsed = _fixture_parsed("groups_mismatch.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    checks = run_checks(
        parsed,
        [claim],
        [_file("groups_mismatch.csv", EvidenceTier.PAPER_TABLE)],
        Caps(),
    )
    prior = _verdict(
        value=VerdictValue.VERIFIED,
        reason=VerdictReason.EVIDENCE_SUPPORTS,
        confidence=Confidence.MEDIUM,
    )
    record = _record(claim, verdict=prior)

    applied = apply_checks(record, checks, _spans_by_id(parsed))

    assert applied.evidence_check[0].verdict.value is VerdictValue.VERIFIED
    assert applied.reporting_gaps[0].gap_type is GapType.DOCUMENTED_PROBLEM
    assert applied.metadata["checks"]["verdict_changes"] == []


def test_apply_non_ok_checks_downgrade_only_unsupported_claims(tmp_path: Path) -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    spans = _spans_by_id(parsed)

    unrun = not_run_checks([claim], Caps())
    applied_unrun = apply_checks(_record(claim), unrun, spans)
    assert applied_unrun.evidence_check[0].verdict.value is VerdictValue.CANNOT_ASSESS
    assert applied_unrun.evidence_check[0].verdict.reason_code is VerdictReason.NO_EVIDENCE
    assert applied_unrun.reporting_gaps[0].gap_type is GapType.MISSING_INFORMATION

    span = parsed.spans[0]
    strong_ref = EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.FILE,
        matches_claim=True,
    )
    prior_strong = _verdict(
        value=VerdictValue.VERIFIED,
        reason=VerdictReason.EVIDENCE_SUPPORTS,
        confidence=Confidence.HIGH,
        refs=[strong_ref],
    )
    strong_record = _record(claim, verdict=prior_strong)
    applied_strong = apply_checks(strong_record, unrun, spans)
    # A valid cited reference survives a check that did not run; the check is
    # recorded as not applied instead of becoming a no_evidence gap.
    assert applied_strong.evidence_check[0].verdict.value is VerdictValue.VERIFIED
    assert applied_strong.evidence_check[0].verdict.evidence_confidence is Confidence.HIGH
    assert applied_strong.reporting_gaps == strong_record.reporting_gaps
    assert applied_strong.recommendation == strong_record.recommendation
    skipped = cast(dict[str, Any], applied_strong.metadata["checks"])[
        "not_applied_due_to_existing_evidence"
    ]
    assert skipped["check_ids"] == [unrun[0].check_id]
    assert skipped["claim_ids"] == [claim.id]

    _ = shutil.copyfile(_CHECKS / "unreadable.bin", tmp_path / "unreadable.xlsx")
    failed_records = [_file("unreadable.xlsx", EvidenceTier.AUTHOR_DATA)]
    failed = run_checks(
        parse_folder(failed_records, "paper-1", tmp_path),
        [claim],
        failed_records,
        Caps(),
    )
    assert failed[0].status is CheckStatus.FAILED
    applied_failed = apply_checks(_record(claim), failed, spans)
    assert applied_failed.evidence_check[0].verdict.reason_code is VerdictReason.EVIDENCE_UNREADABLE

    execution_disabled = failed[0].model_copy(
        update={
            "status": CheckStatus.EXECUTION_DISABLED,
            "inputs": {"reason": "execution_disabled"},
        }
    )
    applied_disabled = apply_checks(_record(claim), [execution_disabled], spans)
    assert (
        applied_disabled.evidence_check[0].verdict.reason_code is VerdictReason.EXECUTION_DISABLED
    )


def test_apply_failed_check_keeps_a_verified_claim_with_valid_evidence() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    span = parsed.spans[0]
    reference = EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.FILE,
        matches_claim=True,
    )
    prior = _verdict(
        value=VerdictValue.VERIFIED,
        reason=VerdictReason.EVIDENCE_SUPPORTS,
        confidence=Confidence.HIGH,
        refs=[reference],
    )
    record = _record(claim, verdict=prior, decision=RecommendationDecision.ACCEPT)
    failed = CheckResult(
        check_id="K1",
        claim_id=claim.id,
        template_id="group_comparison",
        inputs={"reason": "unreadable_data: bad zip"},
        status=CheckStatus.FAILED,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )

    applied = apply_checks(record, [failed], _spans_by_id(parsed))

    assert applied.evidence_check[0].verdict == prior
    assert applied.data_code_check.checks[0].status is CheckStatus.FAILED
    assert applied.reporting_gaps == record.reporting_gaps
    assert applied.recommendation == record.recommendation
    skipped = cast(dict[str, Any], applied.metadata["checks"])[
        "not_applied_due_to_existing_evidence"
    ]
    assert skipped["check_ids"] == ["K1"]
    assert skipped["claim_ids"] == [claim.id]
    assert cast(dict[str, Any], applied.metadata["checks"])["verdict_changes"] == []
    assert cast(dict[str, Any], applied.metadata["checks"])["gap_ids"] == []
    assert apply_checks(applied, [failed], _spans_by_id(parsed)) == applied


def test_apply_failed_check_downgrades_a_verified_claim_without_evidence() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    prior = _verdict(
        value=VerdictValue.VERIFIED,
        reason=VerdictReason.EVIDENCE_SUPPORTS,
        confidence=Confidence.HIGH,
    )
    failed = CheckResult(
        check_id="K1",
        claim_id=claim.id,
        template_id="group_comparison",
        inputs={"reason": "unreadable_data: bad zip"},
        status=CheckStatus.FAILED,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )

    applied = apply_checks(_record(claim, verdict=prior), [failed], _spans_by_id(parsed))

    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.CANNOT_ASSESS
    assert verdict.reason_code is VerdictReason.EVIDENCE_UNREADABLE
    assert applied.reporting_gaps[0].gap_type is GapType.MISSING_INFORMATION
    skipped = cast(dict[str, Any], applied.metadata["checks"])[
        "not_applied_due_to_existing_evidence"
    ]
    assert skipped == {"claim_ids": [], "check_ids": []}


def test_apply_check_degrades_a_main_and_caps_the_reviewer_percent() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    prior = _verdict(
        value=VerdictValue.VERIFIED,
        reason=VerdictReason.EVIDENCE_SUPPORTS,
        confidence=Confidence.HIGH,
    )
    failed = CheckResult(
        check_id="K1",
        claim_id=claim.id,
        template_id="group_comparison",
        inputs={"reason": "unreadable_data: bad zip"},
        status=CheckStatus.FAILED,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )
    record = _record(
        claim,
        verdict=prior,
        decision=RecommendationDecision.MAJOR_REVISION,
        confidence=Confidence.HIGH,
        confidence_percent=90,
    )

    applied = apply_checks(record, [failed], _spans_by_id(parsed))

    recommendation = applied.recommendation
    assert recommendation is not None
    assert recommendation.decision is RecommendationDecision.MAJOR_REVISION
    assert recommendation.confidence is Confidence.MEDIUM
    assert recommendation.confidence_percent == 69
    metadata = cast(dict[str, Any], applied.metadata["checks"])
    assert metadata["recommendation_confidence"] == {
        "prior_percent": 90,
        "new_percent": 69,
        "cap": 69,
    }

    preserved = _record(
        claim,
        verdict=prior,
        decision=RecommendationDecision.MAJOR_REVISION,
        confidence=Confidence.MEDIUM,
        confidence_percent=55,
    )
    applied_preserved = apply_checks(preserved, [failed], _spans_by_id(parsed))
    preserved_recommendation = applied_preserved.recommendation
    assert preserved_recommendation is not None
    assert preserved_recommendation.confidence_percent == 55
    preserved_metadata = cast(dict[str, Any], applied_preserved.metadata["checks"])
    assert "recommendation_confidence" not in preserved_metadata


def test_apply_ok_match_adds_evidence_to_an_already_verified_claim() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    span = parsed.spans[0]
    prior_reference = EvidenceRef(
        span_id=span.span_id,
        locator=span.to_locator(),
        text=span.text,
        tier=EvidenceTier.PAPER_TABLE,
        source_kind=SourceKind.TEXT,
        matches_claim=True,
    )
    prior = _verdict(
        value=VerdictValue.VERIFIED,
        reason=VerdictReason.EVIDENCE_SUPPORTS,
        confidence=Confidence.MEDIUM,
        refs=[prior_reference],
    ).model_copy(update={"basis_code": BasisCode.INTERNAL_CONSISTENCY})
    checks = run_checks(
        parsed,
        [claim],
        [_file("groups.csv", EvidenceTier.AUTHOR_DATA)],
        Caps(),
    )

    applied = apply_checks(_record(claim, verdict=prior), checks, _spans_by_id(parsed))

    verdict = applied.evidence_check[0].verdict
    assert verdict.value is VerdictValue.VERIFIED
    assert len(verdict.evidence_refs) == 2
    assert verdict.evidence_refs[0] == prior_reference
    assert verdict.evidence_refs[1].tier is EvidenceTier.AUTHOR_DATA
    assert verdict.evidence_confidence is Confidence.MEDIUM
    assert cast(list[str], applied.metadata["checks"]["evidence_added"]) == [claim.id]


def test_apply_invalid_locator_does_not_change_a_verdict() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    checks = run_checks(parsed, [claim], [_file("groups.csv", EvidenceTier.AUTHOR_DATA)], Caps())
    check = checks[0]
    assert check.locator is not None
    tampered = check.model_copy(
        update={"locator": check.locator.model_copy(update={"text_hash": "not-the-hash"})}
    )
    prior = _verdict(
        value=VerdictValue.CANNOT_ASSESS,
        reason=VerdictReason.INFERENCE_STANDARD_NOT_MET,
        confidence=Confidence.LOW,
    )

    applied = apply_checks(_record(claim, verdict=prior), [tampered], _spans_by_id(parsed))

    assert applied.evidence_check[0].verdict == prior
    assert applied.data_code_check.checks[0].status is CheckStatus.FAILED
    assert applied.data_code_check.checks[0].inputs["reason"] == "text_hash_mismatch"
    assert applied.data_code_check.checks[0].evidence_ref is None


def test_apply_is_idempotent() -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    checks = run_checks(parsed, [claim], [_file("groups.csv", EvidenceTier.AUTHOR_DATA)], Caps())
    record = _record(claim)

    first = apply_checks(record, checks, _spans_by_id(parsed))
    second = apply_checks(first, checks, _spans_by_id(parsed))

    assert first == second


def test_check_results_round_trip_and_replace_duplicates(tmp_path: Path) -> None:
    parsed = _fixture_parsed("groups.csv")
    claim = _claim(text="The mean score was 12.4 in the intervention group.", value=12.4)
    checks = run_checks(parsed, [claim], [_file("groups.csv", EvidenceTier.AUTHOR_DATA)], Caps())
    applied = apply_checks(_record(claim), checks, _spans_by_id(parsed))
    check = applied.data_code_check.checks[0]

    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    try:
        version = database.connect().execute("PRAGMA user_version").fetchone()
        assert version is not None and int(version[0]) == SCHEMA_VERSION
        assert "check_results" in TABLES
        table = (
            database.connect()
            .execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'check_results'"
            )
            .fetchone()
        )
        assert table is not None
        repository = Repository(database)
        repository.insert_check_result("run-1", "paper-1", check)
        repository.insert_check_result("run-1", "paper-1", check)
        stored = repository.get_check_results("run-1", "paper-1")
        rows = (
            database.connect()
            .execute("SELECT COUNT(*) FROM check_results WHERE run_id = ?", ("run-1",))
            .fetchone()
        )
    finally:
        database.close()

    assert stored == [check]
    assert rows is not None and int(rows[0]) == 1


def test_service_publishes_a_lint_clean_dossier_with_a_check(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    paper = _copy_fixture(tmp_path, "groups.csv")
    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=_QuantitativeLLM(fixture_llm),
    ).start(paper)

    assert result.exit_code == 0
    dossier_path = Path(result.papers[0].dossier_paths["json"])
    payload: dict[str, Any] = json.loads(dossier_path.read_text(encoding="utf-8"))
    checks = cast(dict[str, Any], payload["data_code_check"])["checks"]
    check_list = cast(list[Any], checks)
    assert len(check_list) == 1
    check = cast(dict[str, Any], check_list[0])
    assert check["status"] == "ok"
    assert check["template_id"] == "group_comparison"
    assert check["locator"] is not None
    assert check["evidence_ref"] is not None

    stored = Repository(Database(tmp_path / "data" / "runs" / result.run_id / "run.sqlite"))
    records = stored.get_check_results(result.run_id, "paper")
    assert len(records) == 1


def test_service_check_can_upgrade_an_unassessed_claim(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    paper = _copy_fixture(tmp_path, "groups.csv")
    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=_UpgradeLLM(fixture_llm),
    ).start(paper)

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    verdict = next(
        cast(dict[str, Any], entry)["verdict"]
        for entry in cast(list[Any], payload["evidence_check"])
        if cast(dict[str, Any], entry)["claim_id"] == "C1"
    )
    assert cast(dict[str, Any], verdict)["value"] == "Verified"
    assert cast(dict[str, Any], verdict)["reason_code"] == "evidence_supports"
    assert cast(dict[str, Any], payload["data_code_check"])["checks"]


def test_service_contradiction_dossier_passes_lint(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    paper = _copy_fixture(tmp_path, "groups_mismatch.csv")
    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=_QuantitativeLLM(fixture_llm),
    ).start(paper)

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    verdict = next(
        cast(dict[str, Any], entry)["verdict"]
        for entry in cast(list[Any], payload["evidence_check"])
        if cast(dict[str, Any], entry)["claim_id"] == "C1"
    )
    assert cast(dict[str, Any], verdict)["value"] == "Contradicted"
    assert cast(dict[str, Any], payload["recommendation"])["decision"] == "Reject"


def test_service_no_checks_records_not_run_and_keeps_lint_clean(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    paper = _copy_fixture(tmp_path, "groups.csv")
    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=_QuantitativeLLM(fixture_llm),
    ).start(paper, checks_enabled=False)

    assert result.exit_code == 0
    assert result.checks_enabled is False
    payload: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    section = cast(dict[str, Any], payload["data_code_check"])
    checks = cast(list[Any], section["checks"])
    assert len(checks) == 1
    assert cast(dict[str, Any], checks[0])["status"] == "not_run"
    assert cast(dict[str, Any], checks[0])["inputs"]["reason"] == "user_disabled"
    outcomes = cast(list[str], section["outcomes"])
    assert any("--no-checks" in outcome for outcome in outcomes)
    verdict = next(
        cast(dict[str, Any], entry)["verdict"]
        for entry in cast(list[Any], payload["evidence_check"])
        if cast(dict[str, Any], entry)["claim_id"] == "C1"
    )
    # The reviewer already cited paper-table evidence, so disabling the optional
    # check does not erase a support the matrix accepts.
    assert cast(dict[str, Any], verdict)["value"] == "Verified"
    assert cast(dict[str, Any], verdict)["basis_code"] == "internal_consistency"
    skipped = cast(dict[str, Any], payload["metadata"]["checks"])[
        "not_applied_due_to_existing_evidence"
    ]
    assert skipped["check_ids"] == [cast(dict[str, Any], checks[0])["check_id"]]


def test_service_failed_check_keeps_existing_paper_evidence(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    paper = _copy_fixture(tmp_path, "groups.csv")
    _ = (paper / "data" / "measurements.csv").unlink()
    _ = shutil.copyfile(_CHECKS / "unreadable.bin", paper / "data" / "unreadable.xlsx")
    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        out=tmp_path / "run",
        llm=_QuantitativeLLM(fixture_llm),
    ).start(paper)

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    checks = cast(list[Any], cast(dict[str, Any], payload["data_code_check"])["checks"])
    assert cast(dict[str, Any], checks[0])["status"] == "failed"
    verdict = next(
        cast(dict[str, Any], entry)["verdict"]
        for entry in cast(list[Any], payload["evidence_check"])
        if cast(dict[str, Any], entry)["claim_id"] == "C1"
    )
    assert cast(dict[str, Any], verdict)["value"] == "Verified"
    assert cast(dict[str, Any], verdict)["basis_code"] == "internal_consistency"
    skipped = cast(dict[str, Any], payload["metadata"]["checks"])[
        "not_applied_due_to_existing_evidence"
    ]
    assert skipped["check_ids"] == [cast(dict[str, Any], checks[0])["check_id"]]


def test_cli_no_checks_flag_reaches_the_service_and_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "config.toml"
    _ = config.write_text(
        f'data_root = "{(tmp_path / "data").as_posix()}"\n'
        f'out_root = "{(tmp_path / "out").as_posix()}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("AIVONY_CONFIG", str(config))
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(_MOCK_RESPONSES))

    result = CliRunner().invoke(
        app,
        [
            "review",
            str(_FIXTURE),
            "--mock",
            "--no-checks",
            "--out",
            str(tmp_path / "run"),
            "--json",
        ],
    )

    assert result.exit_code == 0, result.stderr
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["checks_enabled"] is False
    dossier: dict[str, Any] = json.loads(
        Path(payload["papers"][0]["dossier_paths"]["json"]).read_text(encoding="utf-8")
    )
    assert dossier["data_code_check"]["checks"] == []


def _copy_fixture(tmp_path: Path, source: str) -> Path:
    """Copy the mini paper and replace its measurement CSV."""
    target = tmp_path / "paper"
    _ = shutil.copytree(_FIXTURE, target)
    _ = shutil.copyfile(_CHECKS / source, target / "data" / "measurements.csv")
    return target
