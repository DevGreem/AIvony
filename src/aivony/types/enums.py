"""Closed vocabularies shared by the parser, review, policy, and dossier.

Every enum in this module is a ``StrEnum`` so its values serialize unchanged to
JSON and can be compared with plain strings at the boundaries.
"""

from __future__ import annotations

from enum import StrEnum


class VerdictValue(StrEnum):
    """The three allowed scientific verdicts."""

    VERIFIED = "Verified"
    CONTRADICTED = "Contradicted"
    CANNOT_ASSESS = "Cannot be assessed"


class VerdictReason(StrEnum):
    """Reason codes that explain a verdict."""

    EVIDENCE_SUPPORTS = "evidence_supports"
    EVIDENCE_CONFLICTS = "evidence_conflicts"
    NO_EVIDENCE = "no_evidence"
    EVIDENCE_NOT_LOCATABLE = "evidence_not_locatable"
    EVIDENCE_QUARANTINED = "evidence_quarantined"
    EVIDENCE_ACCESS_CONTROLLED = "evidence_access_controlled"
    EVIDENCE_UNREADABLE = "evidence_unreadable"
    EXECUTION_DISABLED = "execution_disabled"
    VISION_DISABLED = "vision_disabled"
    VISION_TRANSCRIPTION_ONLY = "vision_transcription_only"
    INFERENCE_STANDARD_NOT_MET = "inference_standard_not_met"


class BasisCode(StrEnum):
    """Design or consistency basis behind a verdict."""

    RANDOMIZED = "randomized"
    INTERVENTION = "intervention"
    ADJUSTED_OBSERVATIONAL = "adjusted_observational"
    OUT_OF_SAMPLE = "out_of_sample"
    HELD_OUT_VALIDATION = "held_out_validation"
    DENOMINATOR_AND_FRAME = "denominator_and_frame"
    COMPARATOR_AND_TEST = "comparator_and_test"
    PERTURBATION_OR_ASSAY = "perturbation_or_assay"
    INTERNAL_CONSISTENCY = "internal_consistency"
    NONE = "none"


class ClaimStatus(StrEnum):
    """Processing status of a claim; never a verdict."""

    OK = "ok"
    PIPELINE_ERROR = "pipeline_error"
    MODEL_UNAVAILABLE = "model_unavailable"
    TOO_LONG = "too_long"
    FAILED = "failed"


class EvidenceTier(StrEnum):
    """Evidence strength, ordered from strongest to weakest by declaration."""

    INDEPENDENT_DATA = "independent_data"
    AUTHOR_DATA = "author_data"
    PROCESSED_DATA = "processed_data"
    PAPER_TABLE = "paper_table"
    TRANSCRIPTION = "transcription"
    NONE = "none"


class ClaimType(StrEnum):
    """Claim kinds that select the evidence standard."""

    DESCRIPTIVE = "descriptive"
    PREDICTIVE = "predictive"
    CAUSAL = "causal"
    PREVALENCE = "prevalence"
    COMPARATIVE = "comparative"
    MECHANISTIC = "mechanistic"
    NOVELTY = "novelty"


class CheckStatus(StrEnum):
    """Outcome status of a data or code check."""

    OK = "ok"
    NOT_RUN = "not_run"
    EXECUTION_DISABLED = "execution_disabled"
    FAILED = "failed"
    NO_TEMPLATE = "no_template"


class IsolationTier(StrEnum):
    """Isolation level used to execute untrusted code."""

    DOCKER = "docker"
    PROCESS = "process"
    NONE = "none"


class ResourceType(StrEnum):
    """External resources a paper may reference."""

    DATASET = "dataset"
    CODE = "code"
    RECORD = "record"


class ResourceAccess(StrEnum):
    """Accessibility of an external resource."""

    OPEN = "open"
    CONTROLLED = "controlled"
    UNKNOWN = "unknown"


class IndependenceStatus(StrEnum):
    """Whether an external resource is independent of the paper's authors."""

    INDEPENDENT = "independent"
    AUTHOR = "author"
    UNKNOWN = "unknown"


class Role(StrEnum):
    """Model roles that can be assigned a provider."""

    CLASSIFIER = "classifier"
    EXTRACTOR = "extractor"
    REVIEWER = "reviewer"
    INSPECTOR = "inspector"
    SUMMARIZER = "summarizer"
    VISION = "vision"


class PaperStatus(StrEnum):
    """Terminal status of a paper inside a run."""

    OK = "ok"
    FAILED = "failed"
    TOO_LONG = "too_long"


class RunStatus(StrEnum):
    """Status of a whole review run."""

    RUNNING = "running"
    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class ClaimTypeSource(StrEnum):
    """Where the final claim type came from."""

    TRIGGER = "trigger"
    CLASSIFIER = "classifier"
    REVIEWER_DISPUTE = "reviewer_dispute"
    AUTHOR = "author"


class SourceKind(StrEnum):
    """Kind of source that carries a piece of evidence."""

    TEXT = "text"
    TABLE = "table"
    FIGURE = "figure"
    FILE = "file"
    VISION_TRANSCRIPTION = "vision_transcription"


class GapType(StrEnum):
    """Classification of a reporting gap."""

    DOCUMENTED_PROBLEM = "documented_problem"
    MISSING_INFORMATION = "missing_information"


class Confidence(StrEnum):
    """Confidence level used by both confidence scales."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class RecommendationDecision(StrEnum):
    """Dossier-level recommendation."""

    ACCEPT = "Accept"
    MINOR_REVISION = "Minor revision"
    MAJOR_REVISION = "Major revision"
    REJECT = "Reject"


class LocatorKind(StrEnum):
    """Discriminator for the seven locator shapes."""

    PAGE_SPAN = "page_span"
    SECTION_SPAN = "section_span"
    TABLE_CELL = "table_cell"
    SHEET_CELL = "sheet_cell"
    FIGURE_CAPTION = "figure_caption"
    FILE_LINE = "file_line"
    IMAGE_TRANSCRIPTION = "image_transcription"
