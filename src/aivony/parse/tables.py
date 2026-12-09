"""In-document table extraction built on pdfplumber.

Table cell bounding boxes are converted from pdfplumber's top-left origin to
the PDF-space bottom-left origin used by :mod:`aivony.parse.pdf`.

Cell spans carry ``path.name`` as the file; :func:`aivony.parse.document.parse_folder`
rewrites it to the paper-relative record path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pdfplumber

from aivony.types import LocatorKind, Span

from .pdf import BBox, PageText, text_hash

_CAPTION_RE = re.compile(
    r"(?m)^[ \t]*(?P<caption>Table\s+(?P<number>\d+)\s*[.:][^\n]*)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Table:
    """One extracted table with its cell spans and extraction quality."""

    table_id: str
    page: int
    caption: str
    cell_spans: list[Span] = field(default_factory=list[Span])
    quality: str | None = None


def table_cell_span(
    span_id: str,
    file: str,
    table_id: str,
    page: int,
    row: int,
    col: int,
    text: str,
    bbox: BBox | None = None,
) -> Span:
    """Build a table-cell span with 1-based row and column coordinates."""
    return Span(
        span_id=span_id,
        file=file,
        kind=LocatorKind.TABLE_CELL,
        page=page,
        bbox=bbox,
        text=text,
        text_hash=text_hash(text),
        table_id=table_id,
        row=row,
        col=col,
        visible=True,
    )


def parse_tables(path: Path, pages: list[PageText]) -> list[Table]:
    """Extract every table from a PDF, never fabricating cells on failure."""
    texts_by_page = {page.page: page.text for page in pages}
    tables: list[Table] = []
    try:
        document = pdfplumber.open(str(path))
    except Exception:  # noqa: BLE001 - defensive parser boundary
        return tables
    try:
        for index, page in enumerate(document.pages):
            page_number = index + 1
            page_text = texts_by_page.get(page_number, "")
            captions = _captions(page_text)
            try:
                found = list(page.find_tables())
            except Exception:  # noqa: BLE001 - defensive parser boundary
                tables.append(_failed_table(len(tables), page_number, "table_detection_failed"))
                continue
            for table_index, found_table in enumerate(found):
                table_id = f"T{len(tables) + 1}"
                caption = captions[table_index] if table_index < len(captions) else ""
                tables.append(
                    _extract_table(
                        found_table, table_id, page_number, caption, page.height, path.name
                    )
                )
    finally:
        document.close()
    return tables


def _extract_table(
    found: object,
    table_id: str,
    page: int,
    caption: str,
    height: float,
    file: str,
) -> Table:
    """Extract one found table into cell spans, reporting partial extraction."""
    extracted = _extract_rows(found)
    if extracted is None:
        return Table(table_id=table_id, page=page, caption=caption, quality="extraction_failed")

    cell_boxes = _cell_boxes(found)
    spans: list[Span] = []
    missing_cells = 0
    for row_index, row in enumerate(extracted):
        bbox_row = cell_boxes[row_index] if row_index < len(cell_boxes) else []
        for col_index, value in enumerate(row):
            cell_bbox = bbox_row[col_index] if col_index < len(bbox_row) else None
            text = _cell_text(value)
            if cell_bbox is None:
                missing_cells += 1
                continue
            if not text:
                continue
            spans.append(
                table_cell_span(
                    span_id=f"{table_id}:{row_index + 1}:{col_index + 1}",
                    file=file,
                    table_id=table_id,
                    page=page,
                    row=row_index + 1,
                    col=col_index + 1,
                    text=text,
                    bbox=_pdf_space_bbox(cell_bbox, height),
                )
            )

    if not spans:
        return Table(table_id=table_id, page=page, caption=caption, quality="empty_extraction")
    quality = f"partial_cells:{missing_cells}" if missing_cells else None
    return Table(table_id=table_id, page=page, caption=caption, cell_spans=spans, quality=quality)


def _failed_table(index: int, page: int, reason: str) -> Table:
    """Return a quality-only table record; no cells are invented."""
    return Table(table_id=f"T{index + 1}", page=page, caption="", quality=reason)


def _extract_rows(found: object) -> list[list[object]] | None:
    """Call pdfplumber's table extractor, returning rows of raw cell values."""
    extract = getattr(found, "extract", None)
    if not callable(extract):
        return None
    try:
        raw: object = extract()
    except Exception:  # noqa: BLE001 - pdfplumber surfaces arbitrary parser errors
        return None
    if not isinstance(raw, list) or not raw:
        return None
    typed_rows: list[list[object]] = []
    for row in cast(list[object], raw):
        if not isinstance(row, list):
            return None
        typed_rows.append(list(cast(list[object], row)))
    return typed_rows


def _cell_boxes(found: object) -> list[list[BBox | None]]:
    """Read pdfplumber's per-cell bounding boxes from a found table."""
    raw_rows: object = getattr(found, "rows", None)
    if not isinstance(raw_rows, list):
        return []
    boxes: list[list[BBox | None]] = []
    for row in cast(list[object], raw_rows):
        raw_cells: object = getattr(row, "cells", None)
        if not isinstance(raw_cells, list):
            boxes.append([])
            continue
        boxes.append([_bbox_tuple(cell) for cell in cast(list[object], raw_cells)])
    return boxes


def _bbox_tuple(cell: object) -> BBox | None:
    """Normalize a pdfplumber cell box, or return ``None`` when absent."""
    if not isinstance(cell, tuple):
        return None
    values = cast(tuple[object, ...], cell)
    if len(values) != 4 or not all(isinstance(value, int | float) for value in values):
        return None
    x0, top, x1, bottom = (float(cast(int | float, value)) for value in values)
    return (x0, top, x1, bottom)


def _pdf_space_bbox(bbox: BBox, page_height: float) -> BBox:
    """Convert a top-left-origin box to the bottom-left PDF-space origin."""
    x0, top, x1, bottom = bbox
    return (x0, page_height - bottom, x1, page_height - top)


def _cell_text(value: object) -> str:
    """Normalize a cell value to single-line text."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def _captions(text: str) -> list[str]:
    """Return the table captions in document order for one page."""
    captions: list[str] = []
    for match in _CAPTION_RE.finditer(text):
        captions.append(match.group("caption").strip())
    return captions
