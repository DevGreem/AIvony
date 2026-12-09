"""Page and span classification that assembles the visible manifests.

Every parsed page is scanned for prohibited headers. A prohibited page is
quarantined together with all its spans; a prohibited span is quarantined on
its own; an ambiguous page or span is held and kept out of the visible
manifest. The resulting manifest only narrows the file allowlist and the parsed
span set.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from aivony.parse.document import ParsedDocument
from aivony.parse.pdf import PageText, text_hash
from aivony.types import ExcludedFile, FileRecord, LocatorKind, QuarantineRecord, Span

from .manifests import (
    PageManifests,
    excluded_page,
    excluded_span,
    file_quarantine,
    intersect_visible,
    page_file_map,
    page_quarantine,
    span_header_text,
    span_quarantine,
    visible_manifest_hash,
)
from .rules import LabelResult, classify_file, classify_header


@dataclass(frozen=True)
class HeldRecord:
    """A page or span kept out of the manifest pending an explicit release."""

    held_id: str
    paper_id: str
    file: str
    page: int | None
    reason: str
    redacted_header: str
    span_id: str | None = None


# Only spans that can carry a heading are scanned; a table or sheet cell with
# the word "correction" is a data value, not a correction header.
_HEADER_BEARING_KINDS: Final[frozenset[LocatorKind]] = frozenset(
    {LocatorKind.PAGE_SPAN, LocatorKind.SECTION_SPAN}
)


@dataclass(frozen=True)
class _PageDecision:
    """A prohibited page and the rule that matched it."""

    file: str
    page: PageText
    result: LabelResult


@dataclass(frozen=True)
class _SpanDecision:
    """A prohibited span and the rule that matched it."""

    span: Span
    result: LabelResult


@dataclass
class _QuarantineIds:
    """Deterministic ``Q<n>`` allocator."""

    value: int = 0

    def next(self) -> str:
        """Return the next quarantine identifier."""
        self.value += 1
        return f"Q{self.value}"


def classify_pages(
    parsed: ParsedDocument,
    *,
    released_pages: frozenset[tuple[str, int]] = frozenset(),
    released_spans: frozenset[str] = frozenset(),
) -> PageManifests:
    """Classify every page and span of one parsed paper.

    The rules can only narrow visibility: files already excluded by ingestion
    stay out, and every added exclusion is recorded in the quarantine manifest,
    the held list, or the excluded-file list. A released page or span is the
    one exception: when the rules still hold it, the override adds it to the
    visible manifest. Prohibited labels always win over a release.
    """
    warnings: list[str] = list(parsed.warnings)
    quarantine: list[QuarantineRecord] = []
    held: list[HeldRecord] = []
    excluded: list[ExcludedFile] = []
    visible_files = {record.path for record in parsed.files if record.visible}

    file_denials = _classify_files(parsed.files, excluded, warnings)

    page_files = page_file_map(parsed)
    quarantined_pages: set[tuple[str, int]] = set()
    held_pages: set[tuple[str, int]] = set()
    page_denials: list[_PageDecision] = []

    for index, page in enumerate(parsed.pages):
        file = page_files[index]
        if file is None:
            if page.text.strip():
                warnings.append(f"page {page.page}: no source file mapping; page not visible")
            continue
        if file not in visible_files:
            continue
        if page.unparsable_reason is not None or not page.text.strip():
            continue
        result = classify_header(page.text)
        key = (file, page.page)
        if result.prohibited:
            quarantined_pages.add(key)
            page_denials.append(_PageDecision(file=file, page=page, result=result))
            excluded.append(excluded_page(file, page.page, result))
            warnings.append(f"quarantined page {page.page} of {file}: {result.label}")
        elif result.held:
            if key in released_pages:
                warnings.append(f"released held page {page.page} of {file}: {result.reason}")
                continue
            held_pages.add(key)
            held.append(
                HeldRecord(
                    held_id=f"H{len(held) + 1}",
                    paper_id=parsed.paper_id,
                    file=file,
                    page=page.page,
                    reason=result.reason,
                    redacted_header=result.redacted_header or "",
                )
            )
            excluded.append(excluded_page(file, page.page, result))
            warnings.append(f"held page {page.page} of {file}: {result.reason}")

    quarantined_spans: set[str] = set()
    held_spans: set[str] = set()
    span_denials: list[_SpanDecision] = []
    span_results: dict[str, LabelResult] = {}

    for span in parsed.spans:
        if span.file not in visible_files:
            continue
        key = None if span.page is None else (span.file, span.page)
        if key is not None and key in held_pages:
            continue
        if key is not None and key in quarantined_pages:
            quarantined_spans.add(span.span_id)
            continue
        if not span.visible:
            continue
        if span.kind not in _HEADER_BEARING_KINDS:
            continue
        result = classify_header(span_header_text(span))
        if result.prohibited:
            quarantined_spans.add(span.span_id)
            span_results[span.span_id] = result
            span_denials.append(_SpanDecision(span=span, result=result))
            excluded.append(excluded_span(span.file, span.page, span.span_id, result))
            warnings.append(f"quarantined span {span.span_id} ({span.file}): {result.label}")
        elif result.held:
            # Releasing a page also releases its page-level span: that span is
            # the parsed representation of the page the user just released.
            page_released = (
                key is not None and key in released_pages and span.kind is LocatorKind.PAGE_SPAN
            )
            if span.span_id in released_spans or page_released:
                warnings.append(f"released held span {span.span_id} ({span.file}): {result.reason}")
                continue
            held_spans.add(span.span_id)
            span_results[span.span_id] = result
            held.append(
                HeldRecord(
                    held_id=f"H{len(held) + 1}",
                    paper_id=parsed.paper_id,
                    file=span.file,
                    page=span.page,
                    reason=result.reason,
                    redacted_header=result.redacted_header or "",
                    span_id=span.span_id,
                )
            )
            excluded.append(excluded_span(span.file, span.page, span.span_id, result))
            warnings.append(f"held span {span.span_id} ({span.file}): {result.reason}")

    containing_page_spans = _containing_page_span_ids(
        parsed,
        visible_files=visible_files,
        quarantined_spans=quarantined_spans,
        held_spans=held_spans,
        results=span_results,
        excluded=excluded,
        warnings=warnings,
    )

    ids = _QuarantineIds()
    for record, result in file_denials:
        quarantine.append(file_quarantine(ids.next(), parsed.paper_id, record, result))
    for decision in page_denials:
        quarantine.append(
            page_quarantine(
                ids.next(),
                parsed.paper_id,
                decision.file,
                decision.page,
                decision.result,
            )
        )
        for span in parsed.spans:
            if span.file == decision.file and span.page == decision.page.page:
                quarantine.append(
                    span_quarantine(
                        ids.next(),
                        parsed.paper_id,
                        span,
                        decision.result.label,
                        decision.result.reason,
                        decision.result.redacted_header,
                    )
                )
    for decision in span_denials:
        quarantine.append(
            span_quarantine(
                ids.next(),
                parsed.paper_id,
                decision.span,
                decision.result.label,
                decision.result.reason,
                decision.result.redacted_header,
            )
        )

    visible_pages: list[tuple[str, int, str]] = []
    for index, page in enumerate(parsed.pages):
        file = page_files[index]
        if file is None or file not in visible_files or not page.text.strip():
            continue
        key = (file, page.page)
        if key in quarantined_pages or key in held_pages:
            continue
        visible_pages.append((file, page.page, text_hash(page.text)))

    visible_spans = intersect_visible(
        parsed,
        frozenset(quarantined_pages | held_pages),
        frozenset(quarantined_spans | held_spans | containing_page_spans),
    )
    for span in visible_spans:
        if span.instruction_like:
            warnings.append(f"instruction-like text flagged in span {span.span_id}")

    return PageManifests(
        visible_spans=visible_spans,
        quarantine=quarantine,
        held=held,
        excluded_files=excluded,
        visible_hash=visible_manifest_hash(parsed.files, visible_pages, visible_spans),
        warnings=warnings,
        visible_pages=[(file, page) for file, page, _ in visible_pages],
    )


def _containing_page_span_ids(
    parsed: ParsedDocument,
    *,
    visible_files: set[str],
    quarantined_spans: set[str],
    held_spans: set[str],
    results: dict[str, LabelResult],
    excluded: list[ExcludedFile],
    warnings: list[str],
) -> set[str]:
    """Exclude page spans that still carry a quarantined or held child body.

    A page span is the parent of every section span parsed from the same page,
    so keeping it visible would hand the prohibited or held body to the reviewer
    through the parent text. Only the page span is excluded: the page stays
    visible and so do its other section spans. The decision is made from the
    final span sets, so a child released by ``released_spans`` or
    ``released_pages`` no longer hides its page span.
    """
    page_spans: dict[tuple[str, int], list[Span]] = {}
    for span in parsed.spans:
        if span.kind is LocatorKind.PAGE_SPAN and span.page is not None:
            page_spans.setdefault((span.file, span.page), []).append(span)

    children = [
        span
        for span in parsed.spans
        if span.kind is LocatorKind.SECTION_SPAN
        and span.page is not None
        and (
            (span.span_id in quarantined_spans or span.span_id in held_spans)
            and span.span_id in results
        )
    ]
    # A prohibited child wins over a held one when both sit on the same page.
    children.sort(key=lambda item: item.span_id not in quarantined_spans)

    excluded_ids: set[str] = set()
    for span in children:
        if span.page is None:
            # The comprehension filtered None pages; re-narrow for the lookup.
            continue
        result = results[span.span_id]
        child_text = span.text.strip()
        if not child_text:
            continue
        quarantined = span.span_id in quarantined_spans
        reason = (
            "page_span_contains_quarantined_span" if quarantined else "page_span_contains_held_span"
        )
        for candidate in page_spans.get((span.file, span.page), []):
            if (
                candidate.span_id in excluded_ids
                or candidate.span_id in quarantined_spans
                or candidate.span_id in held_spans
                or not candidate.visible
                or candidate.file not in visible_files
            ):
                continue
            if child_text not in candidate.text:
                continue
            excluded_ids.add(candidate.span_id)
            excluded.append(
                ExcludedFile(
                    path=candidate.file,
                    reason=reason,
                    label=result.label,
                    kind="span",
                    page=candidate.page,
                    span_id=candidate.span_id,
                    redacted_header=result.redacted_header,
                )
            )
            warnings.append(
                f"excluded page span {candidate.span_id} ({candidate.file}): "
                f"{reason} ({span.span_id})"
            )
    return excluded_ids


def _classify_files(
    files: list[FileRecord],
    excluded: list[ExcludedFile],
    warnings: list[str],
) -> list[tuple[FileRecord, LabelResult]]:
    """Record excluded files and return the prohibited ones."""
    prohibited: list[tuple[FileRecord, LabelResult]] = []
    for record in sorted(files, key=lambda item: item.path):
        if record.visible:
            continue
        result = classify_file(record)
        excluded.append(
            ExcludedFile(
                path=record.path,
                reason=result.reason,
                label=result.label,
                kind="file",
                redacted_header=result.redacted_header,
            )
        )
        if result.prohibited:
            prohibited.append((record, result))
            warnings.append(f"quarantined file {record.path}: {result.label}")
        else:
            warnings.append(f"excluded file {record.path}: {result.reason}")
    return prohibited
