"""Visible, quarantine, and held manifests for one parsed paper.

The visible manifest is an intersection: it can only shrink the set of files
that ingestion allowlisted and the spans that parsing produced. Nothing in this
module can add a file or a span back. Quarantine records carry identifiers,
labels, reasons, hashes, and a redacted header, never body text.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from aivony.parse.document import ParsedDocument
from aivony.parse.pdf import PageText, text_hash
from aivony.types import (
    ExcludedFile,
    FileRecord,
    LocatorKind,
    QuarantineRecord,
    Span,
)

from .rules import LabelResult, is_instruction_like

if TYPE_CHECKING:
    from .pages import HeldRecord

MAX_SPAN_HEADER_CHARS: Final[int] = 200


@dataclass(frozen=True)
class PageManifests:
    """The classified view of one paper before any store write."""

    visible_spans: list[Span]
    quarantine: list[QuarantineRecord]
    held: list[HeldRecord]
    excluded_files: list[ExcludedFile]
    visible_hash: str
    warnings: list[str] = field(default_factory=list[str])
    visible_pages: list[tuple[str, int]] = field(default_factory=list[tuple[str, int]])


def page_file_map(parsed: ParsedDocument) -> list[str | None]:
    """Map each parsed page to its source file using the page-span text.

    ``ParsedDocument.pages`` is flattened across PDFs and loses the file name,
    so the page span produced by the parser is the authoritative link. Pages
    without text have no span and are not scanned; they fall back to the single
    visible PDF when there is exactly one.
    """
    by_text: dict[tuple[int, str], str] = {}
    for span in parsed.spans:
        if span.kind is LocatorKind.PAGE_SPAN and span.page is not None:
            by_text.setdefault((span.page, span.text), span.file)

    visible_pdfs = sorted(
        record.path
        for record in parsed.files
        if record.visible and record.path.lower().endswith(".pdf")
    )
    fallback = visible_pdfs[0] if len(visible_pdfs) == 1 else None
    return [by_text.get((page.page, page.text), fallback) for page in parsed.pages]


def intersect_visible(
    parsed: ParsedDocument,
    excluded_pages: frozenset[tuple[str, int]],
    excluded_span_ids: frozenset[str],
) -> list[Span]:
    """Return the visible spans, flagging instruction-like text.

    File visibility and both exclusion sets are intersected, so a span that
    parsing produced stays out whenever its file, page, or span was excluded.
    """
    visible_files = {record.path for record in parsed.files if record.visible}
    visible: list[Span] = []
    for span in parsed.spans:
        if not span.visible:
            continue
        if span.file not in visible_files:
            continue
        if span.span_id in excluded_span_ids:
            continue
        if span.page is not None and (span.file, span.page) in excluded_pages:
            continue
        if is_instruction_like(span.text):
            span = span.model_copy(update={"instruction_like": True})
        visible.append(span)
    return visible


def visible_manifest_hash(
    files: list[FileRecord],
    pages: list[tuple[str, int, str]],
    spans: list[Span],
) -> str:
    """Hash the ordered visible files, pages, and span identities."""
    lines: list[str] = []
    for record in sorted(files, key=lambda item: item.path):
        if record.visible:
            lines.append(f"file\t{record.path}\t{record.sha256}")
    for file, page, page_hash in sorted(pages):
        lines.append(f"page\t{file}\t{page}\t{page_hash}")
    for span in sorted(spans, key=lambda item: (item.file, item.page or 0, item.span_id)):
        lines.append(f"span\t{span.span_id}\t{span.text_hash}")
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def span_header_text(span: Span) -> str:
    """Return the header-sized region of a span for a deny-override scan."""
    for line in span.text.splitlines():
        collapsed = " ".join(line.split())
        if collapsed:
            return collapsed[:MAX_SPAN_HEADER_CHARS]
    return ""


def file_quarantine(
    quarantine_id: str,
    paper_id: str,
    record: FileRecord,
    result: LabelResult,
) -> QuarantineRecord:
    """Build a file-level quarantine record without body text."""
    return QuarantineRecord(
        quarantine_id=quarantine_id,
        paper_id=paper_id,
        file=record.path,
        page=None,
        span_id=None,
        label=result.label,
        reason=result.reason,
        redacted_header=result.redacted_header,
        text_hash=record.sha256,
    )


def page_quarantine(
    quarantine_id: str,
    paper_id: str,
    file: str,
    page: PageText,
    result: LabelResult,
) -> QuarantineRecord:
    """Build a page-level quarantine record carrying a text hash only."""
    return QuarantineRecord(
        quarantine_id=quarantine_id,
        paper_id=paper_id,
        file=file,
        page=page.page,
        span_id=None,
        label=result.label,
        reason=result.reason,
        redacted_header=result.redacted_header,
        text_hash=text_hash(page.text),
    )


def span_quarantine(
    quarantine_id: str,
    paper_id: str,
    span: Span,
    label: str,
    reason: str,
    redacted_header: str | None,
) -> QuarantineRecord:
    """Build a span-level quarantine record without body text."""
    return QuarantineRecord(
        quarantine_id=quarantine_id,
        paper_id=paper_id,
        file=span.file,
        page=span.page,
        span_id=span.span_id,
        label=label,
        reason=reason,
        redacted_header=redacted_header,
        text_hash=span.text_hash,
    )


def excluded_page(
    file: str,
    page: int,
    result: LabelResult,
) -> ExcludedFile:
    """Describe an excluded page for the dossier."""
    return ExcludedFile(
        path=file,
        reason=result.reason,
        label=result.label,
        kind="page",
        page=page,
        redacted_header=result.redacted_header,
    )


def excluded_span(
    file: str,
    page: int | None,
    span_id: str,
    result: LabelResult,
) -> ExcludedFile:
    """Describe an excluded span for the dossier."""
    return ExcludedFile(
        path=file,
        reason=result.reason,
        label=result.label,
        kind="span",
        page=page,
        span_id=span_id,
        redacted_header=result.redacted_header,
    )
