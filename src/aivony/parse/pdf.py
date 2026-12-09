"""Page-anchored PDF text extraction built on pypdfium2.

Coordinate convention: character bounding boxes are in PDF points with the
origin at the bottom-left corner, as reported by pypdfium2. Text is normalized
to UNIX newlines so stored character offsets stay stable across readers.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]

type BBox = tuple[float, float, float, float]

# Bound memory on pathological pages; citable text does not need per-character
# boxes beyond this cap.
MAX_CHAR_BOXES = 20_000

_PAGE_LABEL_RE = re.compile(
    r"^(?:page\s+)?(?P<label>[ivxlcdm]+|\d{1,4})(?:\s*(?:of|/)\s*\d{1,4})?$",
    re.IGNORECASE,
)


class _PdfTextPageLike(Protocol):
    """The pypdfium2 text-page surface this module relies on."""

    def get_text_bounded(self) -> str: ...

    def count_chars(self) -> int: ...

    def get_charbox(self, index: int) -> tuple[float, float, float, float]: ...


class _PdfPageLike(Protocol):
    """The pypdfium2 page surface this module relies on."""

    def get_textpage(self) -> _PdfTextPageLike: ...


class _PdfDocumentLike(Protocol):
    """The pypdfium2 document surface this module relies on."""

    def __len__(self) -> int: ...

    def __getitem__(self, index: int) -> _PdfPageLike: ...

    def close(self) -> None: ...


class _PdfiumModule(Protocol):
    """The pypdfium2 module surface this module relies on."""

    def PdfDocument(self, input: str) -> _PdfDocumentLike: ...


# pypdfium2 ships no type stubs; the cast confines the untyped boundary here.
_PDFIUM = cast(_PdfiumModule, pdfium)


@dataclass(frozen=True)
class PageText:
    """Extracted text and layout metadata for one PDF page."""

    page: int
    text: str
    printed_page: str | None = None
    unparsable_reason: str | None = None
    char_boxes: list[tuple[int, int, BBox]] = field(default_factory=list[tuple[int, int, BBox]])

    @property
    def is_unparsable(self) -> bool:
        """Whether the page could not be read as text."""
        return self.unparsable_reason is not None


def text_hash(text: str) -> str:
    """Return the contract hash for a stored text value."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_pdf(path: Path) -> list[PageText]:
    """Extract page texts from a PDF, marking pages without a text layer."""
    document = _PDFIUM.PdfDocument(str(path))
    try:
        pages: list[PageText] = []
        for index in range(len(document)):
            pages.append(_read_page(document, index))
        return pages
    finally:
        document.close()


def infer_printed_page(text: str, page: int) -> str | None:
    """Return the printed page label when a footer clearly carries one.

    The heuristic only inspects the last two non-empty lines and accepts a
    bare number, a roman numeral, or a ``Page N`` footer. ``page`` is the PDF
    page number and is kept in the signature for callers that need the
    fallback; no label is invented when the footer is absent.
    """
    _ = page
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines[-2:]):
        cleaned = line.strip("-–— ").strip()
        match = _PAGE_LABEL_RE.match(cleaned)
        if match is None:
            continue
        return match.group("label")
    return None


def _read_page(document: _PdfDocumentLike, index: int) -> PageText:
    """Read one page, converting a broken page into an unparsable record."""
    page_number = index + 1
    try:
        page = document[index]
        text_page = page.get_textpage()
        raw = text_page.get_text_bounded()
    except Exception as error:  # noqa: BLE001 - a broken page must not abort the paper
        return PageText(
            page=page_number,
            text="",
            unparsable_reason=f"text_extraction_failed:{type(error).__name__}",
        )

    text = _normalize(raw)
    if not text.strip():
        return PageText(page=page_number, text=text, unparsable_reason="no_text_layer")
    return PageText(
        page=page_number,
        text=text,
        printed_page=infer_printed_page(text, page_number),
        char_boxes=_char_boxes(text_page, raw, len(text)),
    )


def _normalize(raw: str) -> str:
    """Normalize line endings and trim trailing whitespace."""
    return raw.replace("\r\n", "\n").replace("\r", "\n").rstrip()


def _char_boxes(
    text_page: _PdfTextPageLike, raw: str, text_length: int
) -> list[tuple[int, int, BBox]]:
    """Map every retained character to its PDF-space bounding box."""
    boxes: list[tuple[int, int, BBox]] = []
    count = text_page.count_chars()
    limit = min(count, len(raw))
    normalized_index = 0
    index = 0
    while index < limit and normalized_index < text_length:
        character = raw[index]
        if character == "\r":
            index += 1
            continue
        if len(boxes) >= MAX_CHAR_BOXES:
            break
        box = text_page.get_charbox(index)
        boxes.append(
            (
                normalized_index,
                normalized_index + 1,
                (float(box[0]), float(box[1]), float(box[2]), float(box[3])),
            )
        )
        normalized_index += 1
        index += 1
    return boxes
