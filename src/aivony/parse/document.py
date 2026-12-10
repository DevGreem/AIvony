"""Assembly of a page-anchored :class:`ParsedDocument` from paper files.

Parsing is read-only: this module never writes to the store. Only visible
files are parsed; README files are read as metadata but produce no spans.
Python and R files are read as inert text so their lines can be cited; they are
never executed. Span IDs are assigned deterministically in contract order:
page spans, section spans, table cells, figure captions, sheet cells, then file
lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import pdfplumber

from aivony.types import Caps, FileRecord, LocatorKind, PageQuality, Span

from .code import is_code_path, read_code_doc
from .pdf import BBox, PageText, parse_pdf, text_hash
from .spreadsheets import (
    PreviewLimits,
    SheetData,
    TextDoc,
    Unsupported,
    is_missing_value,
    read_any,
    read_text_doc,
)
from .tables import Table, parse_tables

_CANONICAL_HEADINGS: dict[str, str] = {
    "abstract": "Abstract",
    "introduction": "Introduction",
    "methods": "Methods",
    "results": "Results",
    "discussion": "Discussion",
    "references": "References",
}
_NUMBERED_HEADING_RE = re.compile(r"^\d+(?:\.\d+)*\.?\s+[A-Z][^\n]{0,78}$")
_CAPTION_BOUNDARY_RE = re.compile(
    r"^[ \t]*(?:Table|Figure|Fig\.)\s+\d+\s*[.:]",
    re.IGNORECASE,
)
_FIGURE_RE = re.compile(
    r"(?m)^[ \t]*(?P<label>(?:Figure|Fig\.)\s+(?P<number>\d+)\s*[.:])\s*"
    r"(?P<caption>[^\n]*)$",
    re.IGNORECASE,
)
_README_STEM = "readme"


@dataclass(frozen=True)
class Figure:
    """A figure discovered from its caption or from an embedded image."""

    figure_id: str
    page: int
    caption: str
    caption_span: Span | None
    has_caption: bool


@dataclass(frozen=True)
class ParsedDocument:
    """Everything the pipeline needs from one paper folder."""

    paper_id: str
    files: list[FileRecord]
    pages: list[PageText]
    tables: list[Table]
    figures: list[Figure]
    spans: list[Span]
    parse_quality: list[PageQuality]
    data_documents: list[SheetData]
    text_docs: list[TextDoc]
    warnings: list[str] = field(default_factory=list[str])


@dataclass
class _SpanIds:
    """Monotonic deterministic span-ID allocator."""

    value: int = 0

    def next(self) -> str:
        """Return the next ``S<n>`` identifier."""
        self.value += 1
        return f"S{self.value}"


@dataclass
class _FigureIds:
    """Monotonic deterministic figure-ID allocator."""

    used: set[str] = field(default_factory=set[str])
    fallback: int = 0

    def next(self, printed_number: int | None) -> str:
        """Return a stable figure ID, preferring the printed number."""
        if printed_number is not None:
            candidate = f"F{printed_number}"
            if candidate not in self.used:
                self.used.add(candidate)
                return candidate
        while True:
            self.fallback += 1
            candidate = f"F{self.fallback}"
            if candidate not in self.used:
                self.used.add(candidate)
                return candidate


@dataclass
class _TableIds:
    """Monotonic deterministic table-ID allocator shared by every PDF."""

    value: int = 0

    def next(self) -> str:
        """Return the next ``T<n>`` identifier."""
        self.value += 1
        return f"T{self.value}"


@dataclass
class _PdfResult:
    """Internal per-PDF parse result before global span numbering."""

    record: FileRecord
    pages: list[PageText]
    tables: list[Table]
    figures: list[Figure]


def parse_folder(
    files: list[FileRecord],
    paper_id: str,
    folder: Path | str | None = None,
    *,
    caps: Caps | None = None,
) -> ParsedDocument:
    """Parse the visible files of one paper into a :class:`ParsedDocument`.

    ``folder`` is the paper directory used to resolve each ``FileRecord.path``.
    The contract signature only carries relative file records, so the base
    directory is an additive optional argument and defaults to the current
    working directory. ``caps`` bounds every data preview; omitting it keeps
    the default five rows and 2000 characters.
    """
    warnings: list[str] = []
    pdf_results: list[_PdfResult] = []
    data_documents: list[SheetData] = []
    text_docs: list[TextDoc] = []
    figure_ids = _FigureIds()
    preview_limits = PreviewLimits.from_caps(caps)

    # A stable file order keeps span and figure IDs reproducible even when the
    # caller hands the file records in a different order.
    for record in sorted(files, key=lambda item: item.path):
        if not record.visible:
            continue
        path = _resolve_path(folder, record.path)
        if not path.is_file():
            warnings.append(f"missing file: {record.path}")
            continue
        if path.suffix.lower() == ".pdf":
            result = _read_pdf(record, path, figure_ids, warnings)
            if result is not None:
                pdf_results.append(result)
            continue
        if is_code_path(record.path):
            _read_code_file(record, path, text_docs, warnings)
            continue
        if _is_readme(record):
            doc = replace(read_text_doc(path), file=record.path)
            text_docs.append(doc)
            if doc.error is not None:
                warnings.append(f"{record.path}: {doc.error}")
            continue
        _read_data_file(record, path, data_documents, text_docs, warnings, preview_limits)

    spans: list[Span] = []
    ids = _SpanIds()
    for result in pdf_results:
        for page in result.pages:
            if page.unparsable_reason is None and page.text:
                spans.append(_page_span(ids.next(), result.record.path, page))
    for result in pdf_results:
        for page in result.pages:
            if page.unparsable_reason is None and page.text:
                spans.extend(_section_spans(ids, result.record.path, page))

    tables: list[Table] = []
    table_ids = _TableIds()
    for result in pdf_results:
        for table in result.tables:
            table_id = table_ids.next()
            cells = [
                cell.model_copy(
                    update={
                        "span_id": ids.next(),
                        "file": result.record.path,
                        "table_id": table_id,
                    }
                )
                for cell in table.cell_spans
            ]
            final_table = replace(table, table_id=table_id, cell_spans=cells)
            tables.append(final_table)
            spans.extend(cells)

    figures: list[Figure] = []
    for result in pdf_results:
        for figure in result.figures:
            caption_span = figure.caption_span
            if caption_span is not None:
                caption_span = caption_span.model_copy(update={"span_id": ids.next()})
                spans.append(caption_span)
            figures.append(replace(figure, caption_span=caption_span))

    for sheet in data_documents:
        if sheet.error is None:
            spans.extend(_sheet_spans(ids, sheet))

    for doc in text_docs:
        if doc.error is None and not _is_readme_name(doc.file):
            spans.extend(_file_line_spans(ids, doc))

    parse_quality: list[PageQuality] = []
    for result in pdf_results:
        for page in result.pages:
            page_tables = sum(1 for table in result.tables if table.page == page.page)
            page_figures = [figure for figure in result.figures if figure.page == page.page]
            parse_quality.append(
                PageQuality(
                    file=result.record.path,
                    page=page.page,
                    chars=len(page.text),
                    tables=page_tables,
                    figures=len(page_figures),
                    figures_with_caption=sum(1 for figure in page_figures if figure.has_caption),
                    skipped_reason=page.unparsable_reason,
                )
            )

    pages = [page for result in pdf_results for page in result.pages]
    return ParsedDocument(
        paper_id=paper_id,
        files=files,
        pages=pages,
        tables=tables,
        figures=figures,
        spans=spans,
        parse_quality=parse_quality,
        data_documents=data_documents,
        text_docs=text_docs,
        warnings=warnings,
    )


def _read_pdf(
    record: FileRecord,
    path: Path,
    figure_ids: _FigureIds,
    warnings: list[str],
) -> _PdfResult | None:
    """Parse one visible PDF, recording warnings instead of raising."""
    try:
        pages = parse_pdf(path)
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        warnings.append(f"{record.path}: pdf_open_failed:{type(error).__name__}")
        return None
    try:
        tables = parse_tables(path, pages)
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        warnings.append(f"{record.path}: table_extraction_failed:{type(error).__name__}")
        tables = []
    figures = _find_figures(record.path, pages, path, figure_ids)
    return _PdfResult(record=record, pages=pages, tables=tables, figures=figures)


def _read_code_file(
    record: FileRecord,
    path: Path,
    text_docs: list[TextDoc],
    warnings: list[str],
) -> None:
    """Read a visible code file as text without executing it."""
    doc = read_code_doc(path)
    text_docs.append(TextDoc(file=record.path, text=doc.text, error=doc.error))
    if doc.error is not None:
        warnings.append(f"{record.path}: {doc.error}")


def _read_data_file(
    record: FileRecord,
    path: Path,
    data_documents: list[SheetData],
    text_docs: list[TextDoc],
    warnings: list[str],
    preview_limits: PreviewLimits,
) -> None:
    """Dispatch a non-PDF file into data or text documents."""
    try:
        result = read_any(path, limits=preview_limits)
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        warnings.append(f"{record.path}: read_failed:{type(error).__name__}")
        return
    if isinstance(result, Unsupported):
        warnings.append(f"{record.path}: {result.reason}")
        return
    if isinstance(result, TextDoc):
        doc = replace(result, file=record.path)
        text_docs.append(doc)
        if doc.error is not None:
            warnings.append(f"{record.path}: {doc.error}")
        return
    for sheet in result:
        data_documents.append(replace(sheet, file=record.path))
        if sheet.error is not None:
            warnings.append(f"{record.path}:{sheet.sheet}: {sheet.error}")


def _resolve_path(folder: Path | str | None, relative: str) -> Path:
    """Resolve a paper-relative file record against its folder."""
    candidate = Path(relative)
    if candidate.is_absolute():
        return candidate
    base = Path(folder) if folder is not None else Path.cwd()
    return base / candidate


def _is_readme(record: FileRecord) -> bool:
    """Whether a file record points at a README metadata file."""
    return Path(record.path).stem.lower() == _README_STEM


def _is_readme_name(path: str) -> bool:
    """Whether a stored relative path is a README metadata file."""
    return Path(path).stem.lower() == _README_STEM


def _page_span(span_id: str, file: str, page: PageText) -> Span:
    """Build the full-page text span for one parsed page."""
    return Span(
        span_id=span_id,
        file=file,
        kind=LocatorKind.PAGE_SPAN,
        page=page.page,
        char_start=0,
        char_end=len(page.text),
        bbox=_page_bbox(page),
        text=page.text,
        text_hash=text_hash(page.text),
        visible=True,
    )


def _page_bbox(page: PageText) -> BBox | None:
    """Union the character boxes into a page-text bounding box."""
    if not page.char_boxes:
        return None
    left = min(box[2][0] for box in page.char_boxes)
    bottom = min(box[2][1] for box in page.char_boxes)
    right = max(box[2][2] for box in page.char_boxes)
    top = max(box[2][3] for box in page.char_boxes)
    return (left, bottom, right, top)


def _section_spans(ids: _SpanIds, file: str, page: PageText) -> list[Span]:
    """Build conservative section spans from the page heading map."""
    spans: list[Span] = []
    for name, start, end in _heading_map(page.text):
        body = page.text[start:end]
        if not any(character.isalnum() for character in body):
            continue
        spans.append(
            Span(
                span_id=ids.next(),
                file=file,
                kind=LocatorKind.SECTION_SPAN,
                page=page.page,
                char_start=start,
                char_end=end,
                text=body,
                text_hash=text_hash(body),
                section=name,
                bbox=None,
                visible=True,
            )
        )
    return spans


@dataclass(frozen=True)
class _Line:
    """One source line with absolute character offsets."""

    start: int
    end: int
    content: str


def _lines(text: str) -> list[_Line]:
    """Split text into lines while tracking offsets."""
    lines: list[_Line] = []
    offset = 0
    for raw_line in text.splitlines(keepends=True):
        content = raw_line.rstrip("\n")
        lines.append(_Line(start=offset, end=offset + len(content), content=content))
        offset += len(raw_line)
    return lines


def _heading_map(text: str) -> list[tuple[str, int, int]]:
    """Return ``(name, body_start, body_end)`` for confident headings only."""
    lines = _lines(text)
    headings: list[tuple[str, _Line]] = []
    boundaries: list[int] = []
    for line in lines:
        stripped = line.content.strip()
        if not stripped:
            continue
        canonical = _canonical_heading(stripped)
        if canonical is not None:
            headings.append((canonical, line))
            boundaries.append(line.start)
            continue
        if _is_numbered_heading(stripped):
            headings.append((stripped, line))
            boundaries.append(line.start)
            continue
        if _CAPTION_BOUNDARY_RE.match(line.content):
            boundaries.append(line.start)
    boundaries.sort()

    result: list[tuple[str, int, int]] = []
    for name, line in headings:
        body_start = line.end
        if body_start < len(text) and text[body_start] == "\n":
            body_start += 1
        following = [boundary for boundary in boundaries if boundary > line.start]
        body_end = following[0] if following else len(text)
        while body_start < body_end and text[body_start].isspace():
            body_start += 1
        while body_end > body_start and text[body_end - 1].isspace():
            body_end -= 1
        if body_end > body_start:
            result.append((name, body_start, body_end))
    return result


def _canonical_heading(line: str) -> str | None:
    """Return the canonical section name for a fixed heading vocabulary."""
    candidate = line.rstrip(":").strip().lower()
    return _CANONICAL_HEADINGS.get(candidate)


def _is_numbered_heading(line: str) -> bool:
    """Whether a line looks like a numbered section heading, not a sentence."""
    if line.endswith(".") or len(line.split()) < 2:
        return False
    return _NUMBERED_HEADING_RE.match(line) is not None


def _find_figures(
    file: str,
    pages: list[PageText],
    path: Path,
    figure_ids: _FigureIds,
) -> list[Figure]:
    """Find captioned figures from page text and uncaptioned image regions."""
    figures: list[Figure] = []
    captioned_pages: set[int] = set()
    for page in pages:
        for match in _FIGURE_RE.finditer(page.text):
            number = int(match.group("number"))
            caption_text = match.group("caption").rstrip()
            figure_id = figure_ids.next(number)
            if not caption_text:
                figures.append(
                    Figure(
                        figure_id=figure_id,
                        page=page.page,
                        caption="",
                        caption_span=None,
                        has_caption=False,
                    )
                )
                captioned_pages.add(page.page)
                continue
            char_start = match.start("label")
            char_end = match.start("caption") + len(caption_text)
            caption = page.text[char_start:char_end]
            span = Span(
                span_id="",
                file=file,
                kind=LocatorKind.FIGURE_CAPTION,
                page=page.page,
                char_start=char_start,
                char_end=char_end,
                text=caption,
                text_hash=text_hash(caption),
                figure_id=figure_id,
                visible=True,
            )
            figures.append(
                Figure(
                    figure_id=figure_id,
                    page=page.page,
                    caption=caption,
                    caption_span=span,
                    has_caption=True,
                )
            )
            captioned_pages.add(page.page)

    for page_number, image_count in _image_counts(path).items():
        if image_count <= 0 or page_number in captioned_pages:
            continue
        figures.append(
            Figure(
                figure_id=figure_ids.next(None),
                page=page_number,
                caption="",
                caption_span=None,
                has_caption=False,
            )
        )
    return figures


def _image_counts(path: Path) -> dict[int, int]:
    """Count embedded raster images per page, tolerating extraction errors."""
    try:
        with pdfplumber.open(str(path)) as document:
            return {index + 1: len(page.images) for index, page in enumerate(document.pages)}
    except Exception:  # noqa: BLE001 - defensive parser boundary
        return {}


def _sheet_spans(ids: _SpanIds, sheet: SheetData) -> list[Span]:
    """Build sheet-cell spans for the header row and the bounded preview."""
    spans: list[Span] = []
    for col, header in enumerate(sheet.headers, start=1):
        if header:
            spans.append(_sheet_cell_span(ids.next(), sheet, 1, col, header))
    for row_index, row in enumerate(sheet.rows, start=2):
        for col, value in enumerate(row, start=1):
            if value and not is_missing_value(value):
                spans.append(_sheet_cell_span(ids.next(), sheet, row_index, col, value))
    return spans


def _sheet_cell_span(span_id: str, sheet: SheetData, row: int, col: int, text: str) -> Span:
    """Build one sheet-cell span with 1-based coordinates."""
    return Span(
        span_id=span_id,
        file=sheet.file,
        kind=LocatorKind.SHEET_CELL,
        sheet=sheet.sheet,
        row=row,
        col=col,
        text=text,
        text_hash=text_hash(text),
        visible=True,
    )


def _file_line_spans(ids: _SpanIds, doc: TextDoc) -> list[Span]:
    """Build one span per non-empty documentation line."""
    spans: list[Span] = []
    for number, line in enumerate(doc.text.splitlines(), start=1):
        text = line.rstrip()
        if not text.strip():
            continue
        spans.append(
            Span(
                span_id=ids.next(),
                file=doc.file,
                kind=LocatorKind.FILE_LINE,
                text=text,
                text_hash=text_hash(text),
                line_start=number,
                line_end=number,
                visible=True,
            )
        )
    return spans
