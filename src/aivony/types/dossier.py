"""Dossier records, validation reports, and cross-paper summaries."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from .claims import (
    Claim,
    DataCodeCheck,
    Question,
    Recommendation,
    ReportingGap,
    VerdictRecord,
)
from .enums import PaperStatus
from .locators import Locator

SCHEMA_VERSION = "1"


class ClaimVerdict(BaseModel):
    """Pairing of an extracted claim with its final verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: str
    verdict: VerdictRecord


class ExcludedFile(BaseModel):
    """A file, page, or span left out of the visible manifest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str
    reason: str
    label: str
    kind: Literal["file", "page", "span"]
    page: int | None = None
    span_id: str | None = None
    redacted_header: str | None = None


class PageQuality(BaseModel):
    """Parse quality summary for a single page of one PDF file."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file: str
    page: int
    chars: int = 0
    tables: int = 0
    figures: int = 0
    figures_with_caption: int = 0
    skipped_reason: str | None = None


class DossierRecord(BaseModel):
    """The full review dossier for one paper."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = SCHEMA_VERSION
    policy_version: str
    paper_id: str
    title: str | None = None
    status: PaperStatus = PaperStatus.OK
    failure_reason: str | None = None
    sections_not_assessed: list[str] = []
    summary: str = ""
    main_claims: list[Claim] = []
    evidence_check: list[ClaimVerdict] = []
    data_code_check: DataCodeCheck = DataCodeCheck()
    reporting_gaps: list[ReportingGap] = []
    questions: list[Question] = []
    recommendation: Recommendation | None = None
    excluded_files: list[ExcludedFile] = []
    parse_quality: list[PageQuality] = []
    metadata: dict[str, Any] = {}


class ValidationFinding(BaseModel):
    """One linter finding for a dossier or collection summary."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule: str
    message: str
    severity: Literal["error", "warning"]
    paper_id: str
    claim_id: str | None = None
    span_id: str | None = None


class QuarantineRecord(BaseModel):
    """Metadata for a quarantined file, page, or span; never the body text."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    quarantine_id: str
    paper_id: str
    file: str
    page: int | None = None
    span_id: str | None = None
    label: str
    reason: str
    redacted_header: str | None = None
    text_hash: str | None = None


class ValidationReport(BaseModel):
    """The linter result for one paper."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paper_id: str
    findings: list[ValidationFinding] = []
    repaired: bool = False

    @property
    def ok(self) -> bool:
        """Whether the report has no error-level findings."""
        return not any(finding.severity == "error" for finding in self.findings)


class SummaryAssertion(BaseModel):
    """A cross-paper statement with the papers, claims, and locators behind it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    paper_refs: list[str] = []
    claim_refs: list[str] = []
    locators: list[Locator] = []
    inference: bool = False
    inference_reason: str | None = None


class CollectionSummaryRecord(BaseModel):
    """Cross-paper collection summary keyed by section."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    conflicts: list[SummaryAssertion] = []
    shared_data: list[SummaryAssertion] = []
    further_evidence: list[SummaryAssertion] = []
