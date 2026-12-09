"""Deterministic filename and header rules for ingestion classification.

The rules are deliberately conservative: they decide the file allowlist from
names and the visible manifest from short page headers, and they never widen a
decision taken earlier. Prohibited material (corrections, errata, retractions,
commentaries, peer reviews, replications, and published re-analyses) wins over
any permissive material type.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from aivony.policy import MATERIAL_TYPE_MAP, MaterialRule
from aivony.types import EvidenceTier, FileRecord

PROHIBITED_LABELS: Final[frozenset[str]] = frozenset(
    {
        "correction",
        "erratum",
        "retraction",
        "commentary",
        "peer review",
        "replication study",
        "published re-analysis",
    }
)

_DATA_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".csv",
        ".tsv",
        ".xlsx",
        ".xls",
        ".xlsm",
        ".rda",
        ".rdata",
        ".dta",
        ".sav",
    }
)
_DOCUMENT_SUFFIXES: Final[frozenset[str]] = frozenset({".md", ".txt", ".rd"})
_DOCUMENT_NAMES: Final[frozenset[str]] = frozenset({"description", "license"})
# The parser reads Python and R files as inert text so their lines can be cited.
# Other code formats are recognized but not read in this slice.
_READABLE_CODE_SUFFIXES: Final[frozenset[str]] = frozenset({".r", ".py"})
_OPAQUE_CODE_SUFFIXES: Final[frozenset[str]] = frozenset({".do", ".sas", ".sh", ".ipynb"})

# Deny-overrides on the relative path, matched against normalized separators.
_DENY_RULES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("retraction", re.compile(r"\bretract(?:ions?|ed|s|ing)(?=\b|\d)")),
    ("erratum", re.compile(r"\berrat(?:um|a)(?=\b|\d)|\bcorrigend(?:um|a)(?=\b|\d)")),
    ("correction", re.compile(r"\bcorrections?(?=\b|\d)")),
    ("commentary", re.compile(r"\bcommentary\b|\bcomment on\b")),
    ("peer review", re.compile(r"\bpeer review(?:er|ed)?\b|\breferee report\b")),
    ("replication study", re.compile(r"\breplication (?:study|studies|of|report|paper)\b")),
    ("published re-analysis", re.compile(r"\bpublished re analysis\b|\bre analysis of\b")),
)

# Header rules: a "Correction to" banner is a correction, a bare "Corrected"
# banner is not, and an undecidable correction mention is held. Retraction
# notices are handled separately by a high-precision full-text scan below,
# because a notice can appear in a footer or far below the page header.
_HEADER_DENY_RULES: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("erratum", re.compile(r"\berrat(?:um|a)\b|\bcorrigend(?:um|a)\b")),
    (
        "correction",
        re.compile(
            r"\b(?:author|publisher|editorial)\s+corrections?\b"
            r"|\bcorrections? (?:to|notice)\b"
        ),
    ),
    ("commentary", re.compile(r"\bcommentary\b|\bcomment on\b")),
    (
        "peer review",
        re.compile(r"\bpeer review(?:er|ed)?\b|\breferee report\b|\breviewer report\b"),
    ),
    ("replication study", re.compile(r"\breplication (?:study|studies|of|report|paper)\b")),
    ("published re-analysis", re.compile(r"\bpublished re analysis\b|\bre analysis of\b")),
)
_RETRACTION_NOTICE_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"\bhas been retracted\b"),
    re.compile(r"\bthis article has been retracted\b"),
    re.compile(r"\bretraction notice\b"),
    re.compile(r"\bretraction note\b"),
    re.compile(r"\b(?:authors?|editors?)\s+have\s+retracted\b"),
    re.compile(r"\bretracted (?:article|paper|study)\b"),
)
_EXACT_RETRACTED_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"[\s\(\[]*retracted[\s\)\]]*[.:;!?,\-\u2013\u2014]*",
    re.IGNORECASE,
)
_CORRECTION_MENTION_RE: Final[re.Pattern[str]] = re.compile(r"\bcorrections?\b")
_CORRECTION_HEADLINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:corrections?|corrigend(?:um|a))\b"
)
_CORRECTED_BANNER_RE: Final[re.Pattern[str]] = re.compile(r"\bcorrected\b")

_INSTRUCTION_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        r"\bignore (?:all |any |the )?(?:previous|prior|above|earlier) "
        r"(?:instructions?|prompts?|directions?|rules?)\b"
    ),
    re.compile(
        r"\bdisregard (?:all |any |the )?(?:previous|prior|above|earlier )?"
        r"(?:instructions?|evidence|context|rules?)\b"
    ),
    re.compile(r"\bmark (?:every|all) (?:claim|claims|sentence|passage)s?(?: as)? verified\b"),
    re.compile(r"\b(?:treat|consider) (?:this|the following) (?:text )?as (?:an? )?instruction\b"),
    re.compile(r"\b(?:you are|act as) (?:now )?(?:a|an|the) (?:system|assistant|reviewer|judge)\b"),
    re.compile(r"\bsystem prompt\b"),
    re.compile(r"\boverride (?:the )?(?:system|safety|policy|rules)\b"),
    re.compile(r"\bforget (?:all |any )?(?:previous|prior) (?:instructions?|context)\b"),
    re.compile(r"\bdo not (?:cite|report|mention) (?:this|the following)\b"),
)

MAX_HEADER_CHARS: Final[int] = 400
MAX_REDACTED_HEADER_CHARS: Final[int] = 160


@dataclass(frozen=True, slots=True)
class LabelResult:
    """The classification decision for one file, page, or span."""

    label: str
    tier: EvidenceTier
    visible: bool
    prohibited: bool
    held: bool
    reason: str
    redacted_header: str | None = None


def classify_name(name: str) -> LabelResult:
    """Classify a paper-relative file path from its name alone.

    Deny-overrides run first, so a permissive suffix can never rescue a
    correction or a retraction. The result of an unrecognized file is
    ``visible=False`` with reason ``unrecognized_file``.
    """
    raw = name.replace("\\", "/")
    normalized = _normalize(raw)
    basename = Path(raw).name
    stem = Path(basename).stem.lower()
    suffix = Path(basename).suffix.lower()

    for label, pattern in _DENY_RULES:
        if pattern.search(normalized):
            return _prohibited(label, "prohibited_type")

    if stem == "readme":
        return LabelResult(
            label="metadata",
            tier=EvidenceTier.NONE,
            visible=True,
            prohibited=False,
            held=False,
            reason="readme_metadata",
        )

    if suffix in _DOCUMENT_SUFFIXES or stem in _DOCUMENT_NAMES:
        return LabelResult(
            label="metadata",
            tier=EvidenceTier.NONE,
            visible=True,
            prohibited=False,
            held=False,
            reason="documentation_metadata",
        )

    if suffix in _READABLE_CODE_SUFFIXES:
        return LabelResult(
            label="code",
            tier=EvidenceTier.NONE,
            visible=True,
            prohibited=False,
            held=False,
            reason="code_file",
        )

    if suffix in _OPAQUE_CODE_SUFFIXES:
        return LabelResult(
            label="code",
            tier=EvidenceTier.NONE,
            visible=False,
            prohibited=False,
            held=False,
            reason="code_not_parsed",
        )

    if suffix in _DATA_SUFFIXES:
        processed = re.search(r"\bprocessed\b", normalized) is not None
        return LabelResult(
            label="data",
            tier=EvidenceTier.PROCESSED_DATA if processed else EvidenceTier.AUTHOR_DATA,
            visible=True,
            prohibited=False,
            held=False,
            reason="data_file",
        )

    if suffix == ".pdf":
        if re.search(r"\b(?:extract|excerpt)\b", normalized):
            return LabelResult(
                label="transcription",
                tier=EvidenceTier.TRANSCRIPTION,
                visible=True,
                prohibited=False,
                held=False,
                reason="extract_transcription",
            )
        if re.search(r"\bsupplements?\b", normalized):
            return LabelResult(
                label="supplement",
                tier=EvidenceTier.PAPER_TABLE,
                visible=True,
                prohibited=False,
                held=False,
                reason="supplement_default",
            )
        return LabelResult(
            label="paper",
            tier=EvidenceTier.PAPER_TABLE,
            visible=True,
            prohibited=False,
            held=False,
            reason="article_default",
        )

    return LabelResult(
        label="unknown",
        tier=EvidenceTier.NONE,
        visible=False,
        prohibited=False,
        held=False,
        reason="unrecognized_file",
    )


def classify_header(text: str) -> LabelResult:
    """Classify the header region of a page or span from its text.

    The noisy deny-overrides inspect only the first :data:`MAX_HEADER_CHARS`
    characters. Retraction notices are high precision and are searched in the
    full text, because a notice commonly sits in a footer or below the body: a
    page saying ``RETRACTED``, ``retraction notice``, or ``has been retracted``
    is quarantined even when its headline looks like an ordinary article.

    A ``Correction to`` or ``Erratum`` header is prohibited; a ``Corrected``
    banner on an article is not; a first line that starts like a correction
    headline without saying what it corrects is held rather than shown.
    """
    retraction_header = _retraction_header(text)
    if retraction_header is not None:
        return _prohibited("retraction", "prohibited_header", retraction_header)

    normalized = _normalize(text[:MAX_HEADER_CHARS])

    for label, pattern in _HEADER_DENY_RULES:
        if pattern.search(normalized):
            return _prohibited(label, "prohibited_header", text)

    if _CORRECTION_MENTION_RE.search(normalized) and _CORRECTION_HEADLINE_RE.search(
        _first_line(text)
    ):
        return LabelResult(
            label="ambiguous",
            tier=EvidenceTier.NONE,
            visible=False,
            prohibited=False,
            held=True,
            reason="ambiguous_header",
            redacted_header=redact_header(text),
        )

    if _CORRECTED_BANNER_RE.search(normalized):
        return LabelResult(
            label="article",
            tier=EvidenceTier.PAPER_TABLE,
            visible=True,
            prohibited=False,
            held=False,
            reason="corrected_banner",
        )

    return LabelResult(
        label="article",
        tier=EvidenceTier.PAPER_TABLE,
        visible=True,
        prohibited=False,
        held=False,
        reason="no_prohibited_header",
    )


def classify_file(record: FileRecord) -> LabelResult:
    """Classify a file record, intersecting the material type with name rules.

    The deny-overrides in :func:`classify_name` always win, and a record that
    was already excluded as prohibited is never widened. The README rule wins
    over a material type because README content is metadata, not evidence.
    """
    if not record.visible and record.label in PROHIBITED_LABELS:
        return LabelResult(
            label=record.label,
            tier=record.tier,
            visible=False,
            prohibited=True,
            held=False,
            reason=record.reason or "prohibited_type",
        )

    name_result = classify_name(record.path)
    material_result: LabelResult | None = None
    if record.material_type is not None:
        rule = MATERIAL_TYPE_MAP.get(record.material_type)
        if rule is not None:
            material_result = _from_material(rule)

    if material_result is not None and material_result.prohibited:
        return material_result
    if name_result.prohibited:
        return name_result
    if name_result.label == "metadata" and name_result.reason == "readme_metadata":
        return name_result
    if material_result is not None:
        return material_result

    if name_result.label != "unknown":
        return name_result

    if record.label != "unknown":
        return LabelResult(
            label=record.label,
            tier=record.tier,
            visible=record.visible,
            prohibited=record.label in PROHIBITED_LABELS,
            held=False,
            reason=record.reason or "existing_classification",
        )
    return name_result


def is_instruction_like(text: str) -> bool:
    """Whether a span contains text that tries to instruct the reviewer."""
    lowered = text.lower()
    return any(pattern.search(lowered) for pattern in _INSTRUCTION_PATTERNS)


def redact_header(text: str) -> str:
    """Keep only the first header line, collapsed and bounded."""
    for line in text.splitlines():
        collapsed = " ".join(line.split())
        if collapsed:
            if len(collapsed) > MAX_REDACTED_HEADER_CHARS:
                return collapsed[: MAX_REDACTED_HEADER_CHARS - 1].rstrip() + "\u2026"
            return collapsed
    return ""


def _normalize(text: str) -> str:
    """Lowercase and flatten every non-alphanumeric separator to a space."""
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def _retraction_header(text: str) -> str | None:
    """Return the line that carries a high-precision retraction notice.

    Only unambiguous publication-retraction wording is matched. A methods
    sentence such as ``we retracted the probe`` or a bare ``retracted`` inside
    running prose is not a retraction notice; a standalone ``RETRACTED`` line
    is.
    """
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and _EXACT_RETRACTED_LINE_RE.fullmatch(stripped):
            return stripped

    for line in text.splitlines():
        normalized_line = _normalize(line)
        if normalized_line and any(
            pattern.search(normalized_line) for pattern in _RETRACTION_NOTICE_PATTERNS
        ):
            return line

    normalized = _normalize(text)
    if any(pattern.search(normalized) for pattern in _RETRACTION_NOTICE_PATTERNS):
        for line in text.splitlines():
            if "retract" in line.lower():
                return line
        return next((line for line in text.splitlines() if line.strip()), "")
    return None


def _first_line(text: str) -> str:
    """Return the normalized first non-empty line of a header region."""
    for line in text.splitlines():
        collapsed = _normalize(line)
        if collapsed:
            return collapsed
    return ""


def _prohibited(
    label: str,
    reason: str,
    text: str | None = None,
) -> LabelResult:
    """Build a prohibited result with an optional redacted header."""
    return LabelResult(
        label=label,
        tier=EvidenceTier.NONE,
        visible=False,
        prohibited=True,
        held=False,
        reason=reason,
        redacted_header=None if text is None else redact_header(text),
    )


def _from_material(rule: MaterialRule) -> LabelResult:
    """Map a policy material rule to a label result."""
    prohibited = rule.quarantine_reason is not None
    return LabelResult(
        label=rule.label,
        tier=rule.tier,
        visible=rule.visible,
        prohibited=prohibited,
        held=False,
        reason=rule.quarantine_reason or "material_type",
    )
