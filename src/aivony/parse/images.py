"""Figure-region rendering for the optional vision stage.

Only the region named by a figure locator is rasterized. A bounding box in PDF
points is used directly; when it is missing, a conservative band is derived from
the caption's character boxes and the page dimensions. The rendered PNG is
written under ``<run-dir>/artifacts/<paper_id>/`` and identified by its SHA-256
hash. Nothing here mutates the parsed document or the store.
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, cast

import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]

from .pdf import BBox, PageText

DEFAULT_DPI: Final[int] = 150
MIN_DPI: Final[int] = 72
MAX_DPI: Final[int] = 300
# A requested figure region may not cover almost an entire page: the contract
# forbids sending a whole page when a figure is requested.
MAX_REGION_AREA_FRACTION: Final[float] = 0.90
_MIN_REGION_POINTS: Final[float] = 8.0

REASON_MISSING_PDF = "missing_pdf"
REASON_PAGE_MISSING = "page_missing"
REASON_REGION_UNAVAILABLE = "region_unavailable"
REASON_REGION_COVERS_PAGE = "region_covers_page"
REASON_RENDER_FAILED = "render_failed"

_UNSAFE_STEM_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_.-]+")


class _BitmapLike(Protocol):
    """The pypdfium2 bitmap surface used to write a PNG."""

    width: int
    height: int

    def to_pil(self) -> object: ...


class _PdfPageLike(Protocol):
    """The pypdfium2 page surface needed for one region render."""

    def get_size(self) -> tuple[float, float]: ...

    def render(self, scale: float, crop: tuple[float, float, float, float]) -> _BitmapLike: ...


class _PdfDocumentLike(Protocol):
    """The pypdfium2 document surface needed for one region render."""

    def __len__(self) -> int: ...

    def __getitem__(self, index: int) -> _PdfPageLike: ...

    def close(self) -> None: ...


class _PdfiumModule(Protocol):
    """The pypdfium2 module surface needed for one region render."""

    def PdfDocument(self, input: str) -> _PdfDocumentLike: ...


# pypdfium2 ships no type stubs; the cast confines the untyped boundary here.
_PDFIUM = cast(_PdfiumModule, pdfium)


@dataclass(frozen=True, slots=True)
class RenderedRegion:
    """One rendered figure region with its provenance."""

    file: str
    page: int
    bbox: BBox
    image_path: str
    image_hash: str
    width: int
    height: int
    dpi: int


@dataclass(frozen=True, slots=True)
class RenderFailure:
    """A region that could not be rendered, with a stable reason."""

    file: str
    page: int | None
    reason: str


def clamp_dpi(value: int = DEFAULT_DPI) -> int:
    """Keep the requested DPI inside the documented bound."""
    return max(MIN_DPI, min(int(value), MAX_DPI))


def derive_figure_bbox(
    page_text: PageText,
    caption_start: int,
    caption_end: int,
    page_width: float,
    page_height: float,
) -> BBox | None:
    """Derive a conservative figure band from the caption's character boxes.

    The caption is assumed to sit below the figure (the usual journal layout);
    a caption in the top quarter of the page is treated as a caption above the
    figure. The horizontal band keeps a small page margin so a wide plot is not
    cut, but never covers the whole page. Returns ``None`` when the caption has
    no character boxes or the page geometry is unusable.
    """
    if page_width <= 0.0 or page_height <= 0.0 or caption_end <= caption_start:
        return None
    boxes = [
        box
        for start, end, box in page_text.char_boxes
        if start < caption_end and end > caption_start
    ]
    if not boxes:
        return None
    left = min(box[0] for box in boxes)
    bottom = min(box[1] for box in boxes)
    right = max(box[2] for box in boxes)
    top = max(box[3] for box in boxes)
    if right <= left or top <= bottom:
        return None

    margin_x = 0.04 * page_width
    band = 0.45 * page_height
    if (bottom + top) / 2.0 > 0.75 * page_height:
        # A caption near the page top usually belongs to a figure below it.
        region_top = max(0.0, bottom - 0.01 * page_height)
        region_bottom = max(0.02 * page_height, bottom - band)
    else:
        # A caption below the figure: extend upward from the caption top.
        region_bottom = min(page_height, top + 0.01 * page_height)
        region_top = min(0.98 * page_height, top + band)

    region = (
        max(0.0, margin_x),
        max(0.0, region_bottom),
        min(page_width, page_width - margin_x),
        min(page_height, region_top),
    )
    return clean_bbox(region, page_width, page_height)


def clean_bbox(
    bbox: BBox,
    page_width: float,
    page_height: float,
) -> BBox | None:
    """Clip a bbox to the page and reject an empty or page-sized region."""
    left = max(0.0, min(bbox[0], bbox[2]))
    bottom = max(0.0, min(bbox[1], bbox[3]))
    right = min(page_width, max(bbox[0], bbox[2]))
    top = min(page_height, max(bbox[1], bbox[3]))
    if right - left < _MIN_REGION_POINTS or top - bottom < _MIN_REGION_POINTS:
        return None
    area = (right - left) * (top - bottom)
    if area > MAX_REGION_AREA_FRACTION * page_width * page_height:
        return None
    return (left, bottom, right, top)


def render_figure_region(
    pdf_path: Path,
    *,
    file: str,
    page: int,
    paper_id: str,
    run_dir: Path,
    bbox: BBox | None = None,
    caption_range: tuple[int, int] | None = None,
    page_text: PageText | None = None,
    figure_id: str | None = None,
    dpi: int = DEFAULT_DPI,
) -> RenderedRegion | RenderFailure:
    """Render one figure region to a run-local PNG.

    ``bbox`` is in PDF points with a bottom-left origin, matching the locators
    and character boxes. When it is absent, ``caption_range`` plus
    ``page_text`` derive the region. The page is never rendered whole: a page-
    sized region is rejected. The returned ``image_path`` is relative to
    ``run_dir``.
    """
    effective_dpi = clamp_dpi(dpi)
    if page < 1:
        return RenderFailure(file=file, page=page, reason=REASON_PAGE_MISSING)
    if not pdf_path.is_file():
        return RenderFailure(file=file, page=page, reason=REASON_MISSING_PDF)

    try:
        document = _PDFIUM.PdfDocument(str(pdf_path))
    except Exception:  # noqa: BLE001 - a broken PDF is a recorded failure
        return RenderFailure(file=file, page=page, reason=REASON_RENDER_FAILED)
    try:
        if page > len(document):
            return RenderFailure(file=file, page=page, reason=REASON_PAGE_MISSING)
        pdf_page = document[page - 1]
        try:
            page_width, page_height = pdf_page.get_size()
        except Exception:  # noqa: BLE001 - a broken page is a recorded failure
            return RenderFailure(file=file, page=page, reason=REASON_RENDER_FAILED)

        region = bbox
        if region is None:
            if page_text is None or caption_range is None:
                return RenderFailure(
                    file=file,
                    page=page,
                    reason=REASON_REGION_UNAVAILABLE,
                )
            region = derive_figure_bbox(
                page_text,
                caption_range[0],
                caption_range[1],
                page_width,
                page_height,
            )
        if region is None:
            return RenderFailure(file=file, page=page, reason=REASON_REGION_UNAVAILABLE)
        cleaned = clean_bbox(region, page_width, page_height)
        if cleaned is None:
            return RenderFailure(file=file, page=page, reason=REASON_REGION_COVERS_PAGE)

        scale = effective_dpi / 72.0
        crop = _crop_for(cleaned, page_width, page_height)
        try:
            bitmap = pdf_page.render(scale=scale, crop=crop)
            png = _bitmap_png(bitmap)
        except Exception:  # noqa: BLE001 - rendering boundary
            return RenderFailure(file=file, page=page, reason=REASON_RENDER_FAILED)
        image_hash = hashlib.sha256(png).hexdigest()
        artifacts = run_dir / "artifacts" / paper_id
        artifacts.mkdir(parents=True, exist_ok=True)
        stem = _UNSAFE_STEM_RE.sub("-", figure_id or "figure").strip("-") or "figure"
        target = artifacts / f"{stem}-p{page}-{image_hash[:12]}.png"
        _ = target.write_bytes(png)
        return RenderedRegion(
            file=file,
            page=page,
            bbox=cleaned,
            image_path=target.relative_to(run_dir).as_posix(),
            image_hash=image_hash,
            width=bitmap.width,
            height=bitmap.height,
            dpi=effective_dpi,
        )
    finally:
        document.close()


def _crop_for(
    bbox: BBox, page_width: float, page_height: float
) -> tuple[float, float, float, float]:
    """Convert a PDF-space bbox into the crop amounts pypdfium2 expects."""
    left, bottom, right, top = bbox
    return (
        max(0.0, left),
        max(0.0, bottom),
        max(0.0, page_width - right),
        max(0.0, page_height - top),
    )


def _bitmap_png(bitmap: _BitmapLike) -> bytes:
    """Encode a pypdfium2 bitmap as PNG bytes through Pillow."""
    image = bitmap.to_pil()
    buffer = io.BytesIO()
    save = getattr(image, "save", None)
    if save is None:
        raise TypeError("pypdfium2 bitmap did not produce a PIL image")
    save(buffer, format="PNG")
    return buffer.getvalue()


__all__ = [
    "DEFAULT_DPI",
    "MAX_DPI",
    "MIN_DPI",
    "REASON_MISSING_PDF",
    "REASON_PAGE_MISSING",
    "REASON_REGION_COVERS_PAGE",
    "REASON_REGION_UNAVAILABLE",
    "REASON_RENDER_FAILED",
    "RenderFailure",
    "RenderedRegion",
    "clamp_dpi",
    "clean_bbox",
    "derive_figure_bbox",
    "render_figure_region",
]
