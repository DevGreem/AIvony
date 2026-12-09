"""Readers for CSV, Excel, R data files, and plain-text documentation.

Every reader returns data descriptions instead of raising: an unreadable file
becomes a record with ``error`` set, and an unknown file type becomes an
``Unsupported`` reason. Previews are bounded by the configured ``Caps``;
omitting the limits keeps the default five rows and 2000 characters.

Readers report ``path.name`` as the file; :func:`aivony.parse.document.parse_folder`
rewrites it to the paper-relative record path.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, cast, runtime_checkable

import openpyxl  # pyright: ignore[reportMissingTypeStubs]
import rdata
import xlrd  # pyright: ignore[reportMissingTypeStubs]

from aivony.types import Caps

_INTEGER_RE = re.compile(r"^[+-]?\d+$")
_MISSING_VALUES: Final[frozenset[str]] = frozenset(
    {"", "na", "n/a", "nan", "null", "none", "missing"}
)
_BOOLEAN_VALUES: Final[frozenset[str]] = frozenset({"true", "false", "yes", "no"})
_RDA_SUFFIXES: Final[frozenset[str]] = frozenset({".rda", ".rdata"})
_TEXT_DOC_NAMES: Final[frozenset[str]] = frozenset({"DESCRIPTION", "LICENSE"})


@dataclass(frozen=True, slots=True)
class PreviewLimits:
    """Row and character bounds applied to a spreadsheet preview."""

    rows: int
    chars: int

    @classmethod
    def from_caps(cls, caps: Caps | None = None) -> PreviewLimits:
        """Build preview bounds from the run caps, defaulting to ``Caps()``."""
        effective = caps or Caps()
        return cls(
            rows=max(0, effective.preview_rows),
            chars=max(0, effective.preview_chars),
        )


_DEFAULT_PREVIEW_LIMITS: Final[PreviewLimits] = PreviewLimits.from_caps()


@dataclass(frozen=True)
class SheetData:
    """Bounded description of one spreadsheet sheet or R object."""

    file: str
    sheet: str
    headers: list[str]
    row_count: int
    dtypes: dict[str, str]
    missing: dict[str, int]
    rows: list[list[str]]
    preview_chars: int
    error: str | None = None


@dataclass(frozen=True)
class TextDoc:
    """Plain-text documentation with an optional read error."""

    file: str
    text: str
    error: str | None = None


@dataclass(frozen=True)
class Unsupported:
    """A file type the parser deliberately does not read."""

    reason: str


@runtime_checkable
class _ArrayLike(Protocol):
    """Objects that can expand themselves to a Python list (numpy arrays)."""

    def tolist(self) -> object: ...


@runtime_checkable
class _Columnar(Protocol):
    """Data-frame-like objects indexable by column name."""

    def keys(self) -> Iterable[object]: ...

    def __getitem__(self, key: object) -> object: ...


class _WorksheetLike(Protocol):
    """The openpyxl worksheet surface this module relies on."""

    @property
    def title(self) -> str: ...

    def iter_rows(self, *, values_only: bool = ...) -> Iterator[Sequence[object]]: ...


class _WorkbookLike(Protocol):
    """The openpyxl workbook surface this module relies on."""

    @property
    def worksheets(self) -> Iterable[_WorksheetLike]: ...

    def close(self) -> None: ...


class _OpenpyxlModule(Protocol):
    """The openpyxl module surface this module relies on."""

    def load_workbook(
        self, filename: str, *, read_only: bool = ..., data_only: bool = ...
    ) -> _WorkbookLike: ...


class _XlrdSheetLike(Protocol):
    """The xlrd sheet surface this module relies on."""

    @property
    def name(self) -> str: ...

    @property
    def nrows(self) -> int: ...

    def row_values(self, rowx: int) -> list[object]: ...


class _XlrdBookLike(Protocol):
    """The xlrd workbook surface this module relies on."""

    def sheets(self) -> list[_XlrdSheetLike]: ...


class _XlrdModule(Protocol):
    """The xlrd module surface this module relies on."""

    def open_workbook(self, filename: str) -> _XlrdBookLike: ...


# openpyxl and xlrd ship no type stubs; these casts confine the untyped boundary.
_OPENPYXL = cast(_OpenpyxlModule, openpyxl)
_XLRD = cast(_XlrdModule, xlrd)


@dataclass
class _ColumnProfile:
    """Incremental type and missingness statistics for one column."""

    header: str
    integer_only: bool = True
    float_only: bool = True
    boolean_only: bool = True
    present: int = 0
    missing: int = 0

    def update(self, text: str) -> None:
        """Fold one cell value into the column statistics."""
        if _is_missing(text):
            self.missing += 1
            return
        self.present += 1
        if _INTEGER_RE.match(text) is None:
            self.integer_only = False
        if not _is_number(text):
            self.float_only = False
        if text.strip().lower() not in _BOOLEAN_VALUES:
            self.boolean_only = False

    def dtype(self) -> str:
        """Return the inferred column type."""
        if self.present == 0:
            return "empty"
        if self.integer_only:
            return "int"
        if self.float_only:
            return "float"
        if self.boolean_only:
            return "bool"
        return "string"


def read_csv(path: Path, *, limits: PreviewLimits | None = None) -> list[SheetData]:
    """Read a CSV as one implicit sheet."""
    text, error = _read_text(path)
    if error is not None:
        return [_sheet_error(path.name, path.stem, error)]
    try:
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        if header is None:
            return [_empty_sheet(path.name, path.stem)]
        return [_profile_sheet(path.name, path.stem, header, reader, _effective(limits))]
    except csv.Error as parse_error:
        return [_sheet_error(path.name, path.stem, f"csv_error:{type(parse_error).__name__}")]


def read_xlsx(path: Path, *, limits: PreviewLimits | None = None) -> list[SheetData]:
    """Read every sheet of an XLSX workbook without holding the whole file."""
    try:
        workbook = _OPENPYXL.load_workbook(str(path), read_only=True, data_only=True)
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        return [_sheet_error(path.name, path.stem, f"xlsx_open_failed:{type(error).__name__}")]
    sheets: list[SheetData] = []
    try:
        for worksheet in workbook.worksheets:
            sheets.extend(_read_worksheet(path, worksheet, _effective(limits)))
    finally:
        workbook.close()
    return sheets or [_sheet_error(path.name, path.stem, "xlsx_no_sheets")]


def read_xls(path: Path, *, limits: PreviewLimits | None = None) -> list[SheetData]:
    """Read every sheet of a legacy XLS workbook."""
    try:
        workbook = _XLRD.open_workbook(str(path))
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        return [_sheet_error(path.name, path.stem, f"xls_open_failed:{type(error).__name__}")]
    sheets: list[SheetData] = []
    try:
        for worksheet in workbook.sheets():
            sheets.extend(_read_xls_sheet(path, worksheet, _effective(limits)))
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        return [_sheet_error(path.name, path.stem, f"xls_read_failed:{type(error).__name__}")]
    return sheets or [_sheet_error(path.name, path.stem, "xls_no_sheets")]


def read_rda(path: Path, *, limits: PreviewLimits | None = None) -> list[SheetData]:
    """Describe the objects stored in an R data file."""
    try:
        tree = rdata.parser.parse_file(path)
        converted: object = cast(object, rdata.conversion.convert(tree))
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        return [_sheet_error(path.name, path.stem, f"rda_open_failed:{type(error).__name__}")]

    objects: dict[str, object]
    if isinstance(converted, dict):
        mapping = cast(dict[object, object], converted)
        objects = {
            _cell_text(key) or f"object_{index}": value
            for index, (key, value) in enumerate(mapping.items())
        }
    else:
        objects = {path.stem: converted}

    sheets: list[SheetData] = []
    for name, value in objects.items():
        try:
            sheets.append(_rda_sheet(path.name, name, value, _effective(limits)))
        except Exception as error:  # noqa: BLE001 - defensive parser boundary
            sheets.append(
                _sheet_error(path.name, name, f"rda_object_failed:{type(error).__name__}")
            )
    return sheets or [_sheet_error(path.name, path.stem, "rda_no_objects")]


def read_text_doc(path: Path) -> TextDoc:
    """Read a plain-text document, returning an error instead of raising."""
    text, error = _read_text(path)
    if error is not None:
        return TextDoc(file=path.name, text="", error=error)
    return TextDoc(file=path.name, text=text)


def read_any(
    path: Path,
    *,
    limits: PreviewLimits | None = None,
) -> list[SheetData] | TextDoc | Unsupported:
    """Dispatch a file by type, returning ``Unsupported`` instead of raising."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return read_csv(path, limits=limits)
    if suffix == ".xlsx":
        return read_xlsx(path, limits=limits)
    if suffix == ".xls":
        return read_xls(path, limits=limits)
    if suffix in _RDA_SUFFIXES:
        return read_rda(path, limits=limits)
    if suffix == ".rd" or path.name.upper() in _TEXT_DOC_NAMES:
        return read_text_doc(path)
    label = path.suffix or path.name
    return Unsupported(reason=f"unsupported file type: {label}")


def _read_worksheet(
    path: Path,
    worksheet: _WorksheetLike,
    limits: PreviewLimits,
) -> list[SheetData]:
    """Read one openpyxl worksheet into a bounded sheet description."""
    try:
        rows = worksheet.iter_rows(values_only=True)
        header = next(iter(rows), None)
        if header is None:
            return [_empty_sheet(path.name, worksheet.title)]
        return [_profile_sheet(path.name, worksheet.title, header, rows, limits)]
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        return [
            _sheet_error(path.name, worksheet.title, f"xlsx_sheet_failed:{type(error).__name__}")
        ]


def _read_xls_sheet(
    path: Path,
    worksheet: _XlrdSheetLike,
    limits: PreviewLimits,
) -> list[SheetData]:
    """Read one xlrd worksheet into a bounded sheet description."""
    try:
        if worksheet.nrows == 0:
            return [_empty_sheet(path.name, worksheet.name)]
        header = worksheet.row_values(0)
        rows: Iterator[Sequence[object]] = (
            worksheet.row_values(index) for index in range(1, worksheet.nrows)
        )
        return [_profile_sheet(path.name, worksheet.name, header, rows, limits)]
    except Exception as error:  # noqa: BLE001 - defensive parser boundary
        return [_sheet_error(path.name, worksheet.name, f"xls_sheet_failed:{type(error).__name__}")]


def _rda_sheet(
    file: str,
    sheet: str,
    value: object,
    limits: PreviewLimits,
) -> SheetData:
    """Describe one converted R object as a bounded sheet."""
    frame = _frame_columns(value)
    if frame is None:
        digest = _truncate(_cell_text(value), 500)
        return _profile_sheet(file, sheet, ["value"], [(digest,)], limits)
    headers, columns = frame
    row_count = max((len(column) for column in columns), default=0)
    rows: Iterator[Sequence[object]] = (
        [column[index] if index < len(column) else None for column in columns]
        for index in range(row_count)
    )
    return _profile_sheet(file, sheet, headers, rows, limits)


def _frame_columns(value: object) -> tuple[list[str], list[list[object]]] | None:
    """Return headers and columns when a value looks like tabular data."""
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        keys = list(mapping.keys())
        values = list(mapping.values())
    elif isinstance(value, _Columnar):
        keys = list(value.keys())
        values = [value[key] for key in keys]
    else:
        return None
    if not keys or not values:
        return None
    columns: list[list[object]] = []
    for item in values:
        if isinstance(item, str | bytes) or not isinstance(item, Iterable):
            return None
        columns.append(list(cast(Iterable[object], item)))
    return [_cell_text(key) or f"column_{index}" for index, key in enumerate(keys)], columns


def _profile_sheet(
    file: str,
    sheet: str,
    header: Sequence[object],
    rows: Iterable[Sequence[object]],
    limits: PreviewLimits,
) -> SheetData:
    """Scan all rows for counts, types, and missingness while bounding the preview."""
    headers = _unique_headers([_cell_text(value) for value in header])
    profiles = [_ColumnProfile(header=name) for name in headers]
    preview: list[list[str]] = []
    preview_chars = 0
    preview_closed = False
    row_count = 0
    for raw_row in rows:
        if len(raw_row) == 0:
            continue
        cells = _fit_row(raw_row, len(headers))
        if all(_is_missing(cell) for cell in cells):
            continue
        row_count += 1
        for index, profile in enumerate(profiles):
            profile.update(cells[index])
        if preview_closed or len(preview) >= limits.rows:
            continue
        line_chars = sum(len(cell) for cell in cells) + max(len(cells) - 1, 0)
        if preview_chars + line_chars > limits.chars:
            preview_closed = True
            continue
        preview.append(cells)
        preview_chars += line_chars
    return SheetData(
        file=file,
        sheet=sheet,
        headers=headers,
        row_count=row_count,
        dtypes={profile.header: profile.dtype() for profile in profiles},
        missing={profile.header: profile.missing for profile in profiles},
        rows=preview,
        preview_chars=preview_chars,
    )


def _fit_row(row: Sequence[object], width: int) -> list[str]:
    """Convert a raw row to strings, padding or trimming to the header width."""
    cells = [_cell_text(value) for value in row[:width]]
    cells.extend("" for _ in range(width - len(cells)))
    return cells


def _unique_headers(raw_headers: list[str]) -> list[str]:
    """Make empty and duplicated header names deterministic and unique."""
    headers: list[str] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_headers, start=1):
        candidate = raw.strip() or f"column_{index}"
        unique = candidate
        suffix = 2
        while unique in seen:
            unique = f"{candidate}_{suffix}"
            suffix += 1
        seen.add(unique)
        headers.append(unique)
    return headers


def _empty_sheet(file: str, sheet: str) -> SheetData:
    """Describe a sheet with no rows."""
    return SheetData(
        file=file,
        sheet=sheet,
        headers=[],
        row_count=0,
        dtypes={},
        missing={},
        rows=[],
        preview_chars=0,
    )


def _sheet_error(file: str, sheet: str, error: str) -> SheetData:
    """Describe a sheet that could not be read."""
    return SheetData(
        file=file,
        sheet=sheet,
        headers=[],
        row_count=0,
        dtypes={},
        missing={},
        rows=[],
        preview_chars=0,
        error=error,
    )


def _effective(limits: PreviewLimits | None) -> PreviewLimits:
    """Return the configured preview bounds or the default ones."""
    return limits if limits is not None else _DEFAULT_PREVIEW_LIMITS


def _read_text(path: Path) -> tuple[str, str | None]:
    """Read a text file or return an error label."""
    try:
        data = path.read_bytes()
    except OSError as error:
        return "", f"read_failed:{type(error).__name__}"
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        return text.replace("\r\n", "\n").replace("\r", "\n"), None
    return "", "unsupported_encoding"


def _cell_text(value: object) -> str:
    """Render a cell value as text without depending on numpy or pandas."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        return value
    if isinstance(value, dt.date | dt.datetime | dt.time):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, _ArrayLike):
        return _cell_text(value.tolist())
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        return "; ".join(f"{_cell_text(key)}={_cell_text(item)}" for key, item in mapping.items())
    if isinstance(value, Iterable):
        return "|".join(_cell_text(item) for item in cast(Iterable[object], value))
    return str(value)


def _truncate(text: str, limit: int) -> str:
    """Bound a free-text digest."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def is_missing_value(text: str) -> bool:
    """Whether a preview value represents a missing observation."""
    return _is_missing(text)


def _is_missing(text: str) -> bool:
    """Whether a cell value counts as missing."""
    return text.strip().lower() in _MISSING_VALUES


def _is_number(text: str) -> bool:
    """Whether a cell value parses as a number."""
    try:
        float(text)
    except ValueError:
        return False
    return True
