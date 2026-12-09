"""Locators: machine-checkable pointers to the exact place evidence lives.

Offsets follow the contract: ``char_start``/``char_end`` are 0-based with an
exclusive end, ``page`` is 1-based, table/sheet ``row``/``col`` are 1-based,
and ``line_start``/``line_end`` are 1-based and inclusive.
"""

from __future__ import annotations

from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class _LocatorBase(BaseModel):
    """Shared configuration and file field for every locator kind."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    file: str = Field(min_length=1)


class PageSpan(_LocatorBase):
    """Character range on a PDF page."""

    kind: Literal["page_span"] = "page_span"
    page: int = Field(ge=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    bbox: tuple[float, float, float, float] | None = None
    text_hash: str | None = None
    printed_page: str | None = None


class SectionSpan(_LocatorBase):
    """Character range inside a named section produced by the heading map."""

    kind: Literal["section_span"] = "section_span"
    section: str = Field(min_length=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    page: int | None = Field(default=None, ge=1)
    bbox: tuple[float, float, float, float] | None = None
    text_hash: str | None = None
    printed_page: str | None = None


class TableCell(_LocatorBase):
    """A single cell of an in-document table."""

    kind: Literal["table_cell"] = "table_cell"
    page: int = Field(ge=1)
    table_id: str = Field(min_length=1)
    row: int = Field(ge=1)
    col: int = Field(ge=1)
    caption: str | None = None
    bbox: tuple[float, float, float, float] | None = None
    text_hash: str | None = None


class SheetCell(_LocatorBase):
    """A single cell of a spreadsheet sheet."""

    kind: Literal["sheet_cell"] = "sheet_cell"
    sheet: str = Field(min_length=1)
    row: int = Field(ge=1)
    col: int = Field(ge=1)
    text_hash: str | None = None


class FigureCaption(_LocatorBase):
    """Character range covering a figure caption."""

    kind: Literal["figure_caption"] = "figure_caption"
    page: int = Field(ge=1)
    figure_id: str = Field(min_length=1)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    bbox: tuple[float, float, float, float] | None = None
    text_hash: str | None = None


class FileLine(_LocatorBase):
    """Inclusive line range in a text file."""

    kind: Literal["file_line"] = "file_line"
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
    text_hash: str | None = None


class ImageTranscription(_LocatorBase):
    """Bounding box of an image transcribed by the vision role."""

    kind: Literal["image_transcription"] = "image_transcription"
    page: int = Field(ge=1)
    bbox: tuple[float, float, float, float]
    image_hash: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    text_hash: str | None = None


type Locator = Annotated[
    PageSpan | SectionSpan | TableCell | SheetCell | FigureCaption | FileLine | ImageTranscription,
    Field(discriminator="kind"),
]

_LOCATOR_ADAPTER: TypeAdapter[Locator] = TypeAdapter(Locator)

_MISSING: Final[object] = object()

_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "page_span": ("file", "page", "char_start", "char_end"),
    "section_span": ("file", "section", "char_start", "char_end"),
    "table_cell": ("file", "page", "table_id", "row", "col"),
    "sheet_cell": ("file", "sheet", "row", "col"),
    "figure_caption": ("file", "page", "figure_id", "char_start", "char_end"),
    "file_line": ("file", "line_start", "line_end"),
    "image_transcription": ("file", "page", "bbox", "image_hash", "model_version"),
}


def locator_to_json(locator: Locator) -> dict[str, Any]:
    """Serialize a locator to a JSON-ready mapping."""
    return locator.model_dump(mode="json")


def locator_from_json(data: dict[str, Any]) -> Locator:
    """Validate a JSON mapping back into the discriminated locator union."""
    return _LOCATOR_ADAPTER.validate_python(data)


def validate_locator(locator: Locator) -> None:
    """Raise ``ValueError`` when a locator misses a field or is inconsistent.

    Pydantic already enforces the shape on construction; this function exists
    for content loaded through ``model_construct`` or hand-built mappings.
    """
    for field_name in _REQUIRED_FIELDS[locator.kind]:
        value = getattr(locator, field_name, _MISSING)
        if value is _MISSING or value is None:
            raise ValueError(f"{locator.kind} locator is missing {field_name!r}")
        if isinstance(value, str) and not value:
            raise ValueError(f"{locator.kind} locator has an empty {field_name!r}")

    bbox = getattr(locator, "bbox", None)
    if bbox is not None and len(bbox) != 4:
        raise ValueError(f"{locator.kind} locator has a malformed bbox")

    if (
        isinstance(locator, PageSpan | SectionSpan | FigureCaption)
        and locator.char_end < locator.char_start
    ):
        raise ValueError("char_end must be greater than or equal to char_start")
    if isinstance(locator, TableCell | SheetCell) and (locator.row < 1 or locator.col < 1):
        raise ValueError("row and col are 1-based and must be positive")
    if isinstance(locator, FileLine) and locator.line_end < locator.line_start:
        raise ValueError("line_end must be greater than or equal to line_start")


def locator_stable_str(locator: Locator) -> str:
    """Return a deterministic single-line form suitable for logs and hashes."""
    if isinstance(locator, PageSpan):
        return (
            f"page_span|file={locator.file}|page={locator.page}"
            f"|chars={locator.char_start}-{locator.char_end}"
        )
    if isinstance(locator, SectionSpan):
        page = f"|page={locator.page}" if locator.page is not None else ""
        return (
            f"section_span|file={locator.file}|section={locator.section}"
            f"|chars={locator.char_start}-{locator.char_end}{page}"
        )
    if isinstance(locator, TableCell):
        return (
            f"table_cell|file={locator.file}|page={locator.page}"
            f"|table={locator.table_id}|row={locator.row}|col={locator.col}"
        )
    if isinstance(locator, SheetCell):
        return (
            f"sheet_cell|file={locator.file}|sheet={locator.sheet}"
            f"|row={locator.row}|col={locator.col}"
        )
    if isinstance(locator, FigureCaption):
        return (
            f"figure_caption|file={locator.file}|page={locator.page}"
            f"|figure={locator.figure_id}|chars={locator.char_start}-{locator.char_end}"
        )
    if isinstance(locator, FileLine):
        return f"file_line|file={locator.file}|lines={locator.line_start}-{locator.line_end}"
    return (
        f"image_transcription|file={locator.file}|page={locator.page}"
        f"|bbox={','.join(str(value) for value in locator.bbox)}"
        f"|image={locator.image_hash}|model={locator.model_version}"
    )


def locator_human(locator: Locator) -> str:
    """Return the short citation form used in rendered dossiers."""
    if isinstance(locator, PageSpan):
        return f"{locator.file} p. {locator.page}"
    if isinstance(locator, SectionSpan):
        base = f"{locator.file} section {locator.section}"
        if locator.page is not None:
            return f"{base}, p. {locator.page}"
        return base
    if isinstance(locator, TableCell):
        return (
            f"{locator.file} p. {locator.page}, {_table_label(locator.table_id)},"
            f" row {locator.row}, col {locator.col}"
        )
    if isinstance(locator, SheetCell):
        return f"{locator.file} sheet {locator.sheet}, row {locator.row}, col {locator.col}"
    if isinstance(locator, FigureCaption):
        return f"{locator.file} p. {locator.page}, {_figure_label(locator.figure_id)} caption"
    if isinstance(locator, FileLine):
        if locator.line_start == locator.line_end:
            return f"{locator.file} line {locator.line_start}"
        return f"{locator.file} lines {locator.line_start}-{locator.line_end}"
    return f"{locator.file} p. {locator.page} (image transcription)"


def _table_label(table_id: str) -> str:
    """Normalize ``T2``/``Table 2``/``2`` into ``Table 2``."""
    stem = _strip_id_prefix(table_id, "table", "t")
    return f"Table {stem}"


def _figure_label(figure_id: str) -> str:
    """Normalize ``F1``/``Figure 1``/``1`` into ``Figure 1``."""
    stem = _strip_id_prefix(figure_id, "figure", "f")
    return f"Figure {stem}"


def _strip_id_prefix(value: str, word: str, letter: str) -> str:
    """Remove a redundant English word or single-letter ID prefix."""
    stem = value.strip()
    lowered = stem.lower()
    if lowered.startswith(word):
        return stem[len(word) :].strip(" _-") or stem
    if len(stem) > len(letter) and lowered.startswith(letter) and stem[len(letter)].isdigit():
        return stem[len(letter) :]
    return stem
