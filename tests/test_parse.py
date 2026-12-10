"""Tests for page-anchored PDF, table, spreadsheet, and document parsing."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, cast

import openpyxl  # pyright: ignore[reportMissingTypeStubs]
import rdata
import reportlab.pdfgen.canvas as reportlab_canvas  # pyright: ignore[reportMissingTypeStubs]
import xlwt  # pyright: ignore[reportMissingTypeStubs]
from PIL import Image

from aivony.parse import (
    TextDoc,
    Unsupported,
    infer_printed_page,
    parse_folder,
    parse_pdf,
    parse_tables,
    read_any,
    read_csv,
    read_rda,
    read_text_doc,
    read_xls,
    read_xlsx,
    text_hash,
)
from aivony.parse.spreadsheets import PreviewLimits
from aivony.types import (
    Caps,
    FigureCaption,
    FileLine,
    FileRecord,
    LocatorKind,
    PageSpan,
    SectionSpan,
    SheetCell,
    TableCell,
    locator_human,
)

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"

# reportlab, openpyxl, and xlwt ship no type stubs; explicit Any confines them.
_CANVAS: Any = cast(Any, reportlab_canvas)
_OPENPYXL: Any = cast(Any, openpyxl)
_XLWT: Any = cast(Any, xlwt)


def _record(relative: str) -> FileRecord:
    """Build one visible file record for the fixture or a temporary folder."""
    return FileRecord(path=relative, name=Path(relative).name, sha256="0" * 64)


def _write_pdf(path: Path, pages: list[str | None]) -> None:
    """Write a deterministic PDF; ``None`` adds a page without a text layer."""
    canvas = _CANVAS.Canvas(str(path))
    for content in pages:
        if content is not None:
            text_object = canvas.beginText(72, 720)
            for line in content.splitlines():
                text_object.textLine(line)
            canvas.drawText(text_object)
        canvas.showPage()
    canvas.save()


def _write_image_pdf(path: Path, image_path: Path) -> None:
    """Write a one-page PDF with an embedded raster image and no caption."""
    canvas = _CANVAS.Canvas(str(path))
    canvas.drawString(72, 760, "A page with a figure and no caption.")
    canvas.drawImage(str(image_path), 72, 500, width=60, height=60)
    canvas.showPage()
    canvas.save()


def test_parse_pdf_extracts_fixture_pages() -> None:
    pages = parse_pdf(FIXTURE / "paper.pdf")

    assert [page.page for page in pages] == [1, 2, 3]
    assert all(page.unparsable_reason is None for page in pages)
    assert "Corrected" in pages[0].text
    assert "Table 1." in pages[0].text
    assert "Figure 1." in pages[1].text
    assert "Correction to:" in pages[2].text
    assert all(page.char_boxes for page in pages)
    assert pages[0].char_boxes[0][0] == 0
    assert pages[0].char_boxes[0][1] == 1


def test_text_hash_matches_contract() -> None:
    assert text_hash("abc") == hashlib.sha256(b"abc").hexdigest()


def test_infer_printed_page_reads_footer_label() -> None:
    assert infer_printed_page("Body text\n- 12 -\n", 4) == "12"
    assert infer_printed_page("Body text\nPage iv\n", 2) == "iv"
    assert infer_printed_page("Body text without a footer", 2) is None


def test_parse_pdf_marks_text_free_page_unparsable(tmp_path: Path) -> None:
    path = tmp_path / "blank.pdf"
    _write_pdf(path, ["A page with a text layer.", None])

    pages = parse_pdf(path)

    assert len(pages) == 2
    assert pages[0].unparsable_reason is None
    assert pages[1].unparsable_reason == "no_text_layer"
    assert pages[1].text.strip() == ""


def test_parse_tables_extracts_fixture_cells() -> None:
    pages = parse_pdf(FIXTURE / "paper.pdf")

    tables = parse_tables(FIXTURE / "paper.pdf", pages)

    assert len(tables) == 1
    table = tables[0]
    assert table.table_id == "T1"
    assert table.page == 1
    assert "Primary score by group" in table.caption
    assert table.quality is None
    cells = {(span.row, span.col): span.text for span in table.cell_spans}
    assert cells[(1, 1)] == "Group"
    assert cells[(2, 1)] == "Intervention"
    assert cells[(2, 3)] == "12.4"

    span = next(span for span in table.cell_spans if span.text == "12.4")
    locator = span.to_locator()
    assert isinstance(locator, TableCell)
    assert locator.table_id == "T1"
    assert (locator.row, locator.col) == (2, 3)


def test_parse_tables_does_not_invent_cells(tmp_path: Path) -> None:
    path = tmp_path / "text_only.pdf"
    _write_pdf(path, ["A paragraph without a table.\nSecond line."])

    tables = parse_tables(path, parse_pdf(path))

    assert all(not table.cell_spans for table in tables)


def test_read_csv_describes_fixture_sheet() -> None:
    sheets = read_csv(FIXTURE / "data" / "measurements.csv")

    assert len(sheets) == 1
    sheet = sheets[0]
    assert sheet.sheet == "measurements"
    assert sheet.headers == ["participant_id", "group", "score"]
    assert sheet.row_count == 8
    assert sheet.dtypes == {"participant_id": "string", "group": "string", "score": "float"}
    assert sheet.missing == {"participant_id": 0, "group": 0, "score": 0}
    assert len(sheet.rows) == 5
    assert sheet.rows[0] == ["P01", "intervention", "11.9"]
    assert sheet.preview_chars > 0
    assert sheet.error is None


def test_read_csv_counts_missing_cells(tmp_path: Path) -> None:
    path = tmp_path / "missing.csv"
    path.write_text("a,b\n1,\n,2\n3,4\n", encoding="utf-8")

    sheet = read_csv(path)[0]

    assert sheet.row_count == 3
    assert sheet.missing == {"a": 1, "b": 1}
    assert sheet.dtypes == {"a": "int", "b": "int"}


def test_read_csv_bounds_the_preview(tmp_path: Path) -> None:
    path = tmp_path / "wide.csv"
    path.write_text("id,text\n1," + "x" * 3000 + "\n2,short\n", encoding="utf-8")

    sheet = read_csv(path)[0]

    assert sheet.row_count == 2
    assert sheet.rows == []
    assert sheet.preview_chars == 0


def test_read_csv_honors_the_preview_row_limit(tmp_path: Path) -> None:
    path = tmp_path / "rows.csv"
    rows = "\n".join(f"{index},value{index}" for index in range(1, 8))
    path.write_text("id,label\n" + rows + "\n", encoding="utf-8")

    sheet = read_csv(path, limits=PreviewLimits(rows=2, chars=2000))[0]

    assert sheet.row_count == 7
    assert sheet.rows == [["1", "value1"], ["2", "value2"]]
    assert sheet.preview_chars > 0


def test_read_csv_honors_the_preview_char_limit(tmp_path: Path) -> None:
    path = tmp_path / "chars.csv"
    path.write_text("id,label\n1,abc\n2,def\n3,ghi\n", encoding="utf-8")

    sheet = read_csv(path, limits=PreviewLimits(rows=5, chars=5))[0]

    assert sheet.row_count == 3
    assert sheet.rows == [["1", "abc"]]
    assert sheet.preview_chars == 5


def test_read_csv_keeps_the_default_preview_limits(tmp_path: Path) -> None:
    path = tmp_path / "default.csv"
    rows = "\n".join(f"{index},value{index}" for index in range(1, 9))
    path.write_text("id,label\n" + rows + "\n", encoding="utf-8")

    sheet = read_csv(path)[0]

    assert sheet.row_count == 8
    assert len(sheet.rows) == 5
    assert sheet.preview_chars <= 2000


def test_parse_folder_applies_the_preview_caps(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    rows = "\n".join(f"{index},value{index}" for index in range(1, 8))
    path.write_text("id,label\n" + rows + "\n", encoding="utf-8")

    doc = parse_folder([_record("data.csv")], "paper", tmp_path, caps=Caps(preview_rows=2))

    sheet = doc.data_documents[0]
    assert sheet.row_count == 7
    assert sheet.rows == [["1", "value1"], ["2", "value2"]]


def test_parse_folder_default_preview_matches_five_rows(tmp_path: Path) -> None:
    path = tmp_path / "data.csv"
    rows = "\n".join(f"{index},value{index}" for index in range(1, 8))
    path.write_text("id,label\n" + rows + "\n", encoding="utf-8")

    doc = parse_folder([_record("data.csv")], "paper", tmp_path)

    assert len(doc.data_documents[0].rows) == 5


def test_read_xlsx_describes_sheets(tmp_path: Path) -> None:
    path = tmp_path / "workbook.xlsx"
    workbook = _OPENPYXL.Workbook()
    worksheet = workbook.active
    worksheet.title = "Measurements"
    worksheet.append(["participant_id", "group", "score"])
    worksheet.append(["P01", "intervention", 12.4])
    worksheet.append(["P02", "control", 14.9])
    workbook.save(str(path))

    sheets = read_xlsx(path)

    assert len(sheets) == 1
    sheet = sheets[0]
    assert sheet.sheet == "Measurements"
    assert sheet.headers == ["participant_id", "group", "score"]
    assert sheet.row_count == 2
    assert sheet.dtypes["score"] == "float"
    assert sheet.rows[0] == ["P01", "intervention", "12.4"]
    assert sheet.error is None


def test_read_xls_describes_sheets(tmp_path: Path) -> None:
    path = tmp_path / "legacy.xls"
    workbook = _XLWT.Workbook()
    worksheet = workbook.add_sheet("Legacy")
    for column, header in enumerate(["participant_id", "score"]):
        worksheet.write(0, column, header)
    worksheet.write(1, 0, "P01")
    worksheet.write(1, 1, 12.4)
    worksheet.write(2, 0, "P02")
    worksheet.write(2, 1, None)
    workbook.save(str(path))

    sheets = read_xls(path)

    assert len(sheets) == 1
    sheet = sheets[0]
    assert sheet.sheet == "Legacy"
    assert sheet.headers == ["participant_id", "score"]
    assert sheet.row_count == 2
    assert sheet.missing == {"participant_id": 0, "score": 1}
    assert sheet.rows[0][0] == "P01"
    assert sheet.error is None


def test_read_rda_describes_objects(tmp_path: Path) -> None:
    path = tmp_path / "toy.rda"
    rdata.write_rda(
        path,
        {
            "toy": {
                "participant_id": ["P01", "P02"],
                "score": [1.5, None],
            },
            "n": 2,
        },
    )

    sheets = read_rda(path)

    by_name = {sheet.sheet: sheet for sheet in sheets}
    assert set(by_name) == {"toy", "n"}
    toy = by_name["toy"]
    assert toy.headers == ["participant_id", "score"]
    assert toy.row_count == 2
    assert toy.missing["score"] == 1
    assert toy.rows[0] == ["P01", "1.5"]
    assert all(sheet.error is None for sheet in sheets)


def test_read_text_docs(tmp_path: Path) -> None:
    description = tmp_path / "DESCRIPTION"
    description.write_text("Package: toy\nVersion: 0.1\n", encoding="utf-8")
    licence = tmp_path / "LICENSE"
    licence.write_text("MIT License\n", encoding="utf-8")
    rd_file = tmp_path / "toy.Rd"
    rd_file.write_text("\\name{toy}\n\\title{Toy dataset}\n", encoding="utf-8")

    assert read_text_doc(description).text == "Package: toy\nVersion: 0.1\n"

    description_result = read_any(description)
    assert isinstance(description_result, TextDoc)
    assert description_result.text.startswith("Package: toy")

    licence_result = read_any(licence)
    assert isinstance(licence_result, TextDoc)
    assert licence_result.text == "MIT License\n"

    rd_result = read_any(rd_file)
    assert isinstance(rd_result, TextDoc)
    assert rd_result.text.startswith("\\name{toy}")


def test_read_text_doc_normalizes_crlf(tmp_path: Path) -> None:
    description = tmp_path / "DESCRIPTION"
    description.write_bytes(b"Package: toy\r\nVersion: 0.1\r\n")

    result = read_text_doc(description)

    assert result.text == "Package: toy\nVersion: 0.1\n"


def test_unsupported_file_returns_a_reason(tmp_path: Path) -> None:
    path = tmp_path / "archive.zip"
    path.write_bytes(b"not really a zip")

    result = read_any(path)

    assert isinstance(result, Unsupported)
    assert ".zip" in result.reason


def test_parse_folder_builds_page_table_figure_and_section_spans() -> None:
    doc = parse_folder(
        [_record("paper.pdf"), _record("data/measurements.csv"), _record("README.md")],
        "mini_paper",
        FIXTURE,
    )

    assert doc.paper_id == "mini_paper"
    assert doc.warnings == []
    assert [page.page for page in doc.pages] == [1, 2, 3]
    assert all(span.span_id == f"S{index}" for index, span in enumerate(doc.spans, start=1))

    page_spans = [span for span in doc.spans if span.kind is LocatorKind.PAGE_SPAN]
    assert len(page_spans) == 3
    assert all(span.char_start == 0 and span.char_end == len(span.text) for span in page_spans)
    assert any("Corrected" in span.text for span in page_spans)

    sections = {span.section: span for span in doc.spans if span.kind is LocatorKind.SECTION_SPAN}
    assert set(sections) == {"Abstract", "Results"}
    abstract = sections["Abstract"]
    assert abstract is not None
    assert abstract.text.startswith("The mean primary score was 12.4")
    assert "Table 1." not in abstract.text
    assert sections["Results"] is not None

    table_cells = [span for span in doc.spans if span.kind is LocatorKind.TABLE_CELL]
    assert any(span.text == "12.4" and (span.row, span.col) == (2, 3) for span in table_cells)
    assert all(span.table_id == "T1" for span in table_cells)

    assert len(doc.tables) == 1
    assert len(doc.figures) == 1
    figure = doc.figures[0]
    assert figure.figure_id == "F1"
    assert figure.has_caption
    assert figure.caption_span is not None
    assert "Distribution of the primary score" in figure.caption_span.text

    sheet_cells = [span for span in doc.spans if span.kind is LocatorKind.SHEET_CELL]
    assert any(
        span.file == "data/measurements.csv"
        and span.sheet == "measurements"
        and span.text == "12.4"
        for span in sheet_cells
    )
    assert not any(span.file == "README.md" for span in doc.spans)

    assert [quality.skipped_reason for quality in doc.parse_quality] == [None, None, None]
    assert {quality.file for quality in doc.parse_quality} == {"paper.pdf"}
    assert doc.parse_quality[0].tables == 1
    assert doc.parse_quality[1].figures == 1
    assert doc.parse_quality[1].figures_with_caption == 1


def test_parse_folder_reports_unparsable_page(tmp_path: Path) -> None:
    path = tmp_path / "scan.pdf"
    _write_pdf(path, ["A page with text.", None])

    doc = parse_folder([_record("scan.pdf")], "scan", tmp_path)

    assert [quality.skipped_reason for quality in doc.parse_quality] == [None, "no_text_layer"]
    assert [quality.file for quality in doc.parse_quality] == ["scan.pdf", "scan.pdf"]
    assert len([span for span in doc.spans if span.kind is LocatorKind.PAGE_SPAN]) == 1


def test_parse_folder_counts_uncaptioned_figure(tmp_path: Path) -> None:
    image_path = tmp_path / "dot.png"
    Image.new("RGB", (20, 20), "white").save(image_path)
    _write_image_pdf(tmp_path / "figure.pdf", image_path)

    doc = parse_folder([_record("figure.pdf")], "figure", tmp_path)

    assert len(doc.figures) == 1
    figure = doc.figures[0]
    assert figure.has_caption is False
    assert figure.caption_span is None
    assert doc.parse_quality[0].figures == 1
    assert doc.parse_quality[0].figures_with_caption == 0
    assert not [span for span in doc.spans if span.kind is LocatorKind.FIGURE_CAPTION]


def test_dubious_headings_produce_no_section_span(tmp_path: Path) -> None:
    path = tmp_path / "prose.pdf"
    _write_pdf(
        path,
        [
            (
                "Results were mixed across groups and sites.\n"
                "12.4 in the intervention group was lower than control.\n"
                "This sentence mentions Discussion but is not a heading."
            ),
        ],
    )

    doc = parse_folder([_record("prose.pdf")], "prose", tmp_path)

    assert not [span for span in doc.spans if span.kind is LocatorKind.SECTION_SPAN]


def test_numbered_headings_produce_section_spans(tmp_path: Path) -> None:
    path = tmp_path / "numbered.pdf"
    _write_pdf(
        path,
        [
            (
                "1. Study design\n"
                "The cohort included 120 synthetic participants.\n"
                "2. Outcomes\n"
                "Scores were recorded for every participant."
            ),
        ],
    )

    doc = parse_folder([_record("numbered.pdf")], "numbered", tmp_path)

    sections = {
        span.section: span.text for span in doc.spans if span.kind is LocatorKind.SECTION_SPAN
    }
    assert sections == {
        "1. Study design": "The cohort included 120 synthetic participants.",
        "2. Outcomes": "Scores were recorded for every participant.",
    }


def test_text_docs_produce_file_line_spans(tmp_path: Path) -> None:
    (tmp_path / "DESCRIPTION").write_text("Package: toy\nVersion: 0.1\n", encoding="utf-8")

    doc = parse_folder([_record("DESCRIPTION")], "toy", tmp_path)

    lines = [span for span in doc.spans if span.kind is LocatorKind.FILE_LINE]
    assert [(span.line_start, span.text) for span in lines] == [
        (1, "Package: toy"),
        (2, "Version: 0.1"),
    ]


def test_every_produced_span_builds_its_locator() -> None:
    doc = parse_folder(
        [_record("paper.pdf"), _record("data/measurements.csv")], "mini_paper", FIXTURE
    )

    kinds = {span.kind for span in doc.spans}
    assert LocatorKind.PAGE_SPAN in kinds
    assert LocatorKind.SECTION_SPAN in kinds
    assert LocatorKind.TABLE_CELL in kinds
    assert LocatorKind.FIGURE_CAPTION in kinds
    assert LocatorKind.SHEET_CELL in kinds

    locators = [span.to_locator() for span in doc.spans]
    assert any(isinstance(locator, PageSpan) for locator in locators)
    assert any(isinstance(locator, SectionSpan) for locator in locators)
    assert any(isinstance(locator, TableCell) for locator in locators)
    assert any(isinstance(locator, FigureCaption) for locator in locators)
    assert any(isinstance(locator, SheetCell) for locator in locators)
    assert all(locator_human(locator) for locator in locators)


def test_file_line_locator_round_trips(tmp_path: Path) -> None:
    (tmp_path / "DESCRIPTION").write_text("Package: toy\n", encoding="utf-8")
    doc = parse_folder([_record("DESCRIPTION")], "toy", tmp_path)

    span = next(span for span in doc.spans if span.kind is LocatorKind.FILE_LINE)
    locator = span.to_locator()

    assert isinstance(locator, FileLine)
    assert locator.line_start == 1
    assert locator.file == "DESCRIPTION"


def test_code_files_produce_file_line_spans_without_running(tmp_path: Path) -> None:
    python_text = "import os\n\ntouched = False\n"
    r_text = "x <- 1\nprint(x)\n"
    (tmp_path / "analysis.py").write_text(python_text, encoding="utf-8")
    (tmp_path / "analysis.R").write_text(r_text, encoding="utf-8")

    doc = parse_folder(
        [_record("analysis.py"), _record("analysis.R")],
        "code-paper",
        tmp_path,
    )

    python_lines = [
        span
        for span in doc.spans
        if span.file == "analysis.py" and span.kind is LocatorKind.FILE_LINE
    ]
    r_lines = [
        span
        for span in doc.spans
        if span.file == "analysis.R" and span.kind is LocatorKind.FILE_LINE
    ]
    assert [(span.line_start, span.line_end, span.text) for span in python_lines] == [
        (1, 1, "import os"),
        (3, 3, "touched = False"),
    ]
    assert [(span.line_start, span.text) for span in r_lines] == [
        (1, "x <- 1"),
        (2, "print(x)"),
    ]
    assert all(
        span.text_hash == hashlib.sha256(span.text.encode("utf-8")).hexdigest()
        for span in [*python_lines, *r_lines]
    )
    assert not (tmp_path / "touched").exists()


def test_undecodable_code_file_records_a_reason(tmp_path: Path) -> None:
    (tmp_path / "broken.py").write_bytes(b"\xff\xfe\x81\x8d")

    doc = parse_folder([_record("broken.py")], "code-paper", tmp_path)

    assert not any(span.file == "broken.py" for span in doc.spans)
    assert any("broken.py: unsupported_encoding" in warning for warning in doc.warnings)
