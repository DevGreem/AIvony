"""Two-PDF fixture: an article plus a supplement with duplicate page one.

The fixture is generated locally with reportlab so the repository does not
need a second binary paper. It covers the parse-quality key, the global span
and table IDs, the store round trip, and a citation into a supplement table.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import reportlab.pdfgen.canvas as reportlab_canvas  # pyright: ignore[reportMissingTypeStubs]

from aivony.classify import classify_pages
from aivony.ingest import ingest_files, persist_visible
from aivony.parse import parse_folder
from aivony.policy import POLICY_VERSION
from aivony.store import Database, Repository
from aivony.types import Claim, DossierRecord, LocatorKind, PageQuality, TableCell, locator_human
from aivony.validate.rules import RuleContext, check_locator_resolution, check_parse_quality

ARTICLE = "paper.pdf"
SUPPLEMENT = "supplements/supplementary_information.pdf"

# reportlab ships no type stubs; explicit Any confines it.
_CANVAS: Any = cast(Any, reportlab_canvas)

_TABLE_WIDTH = 120.0
_TABLE_ROW_HEIGHT = 22.0


def _draw_table(
    canvas: Any,
    left: float,
    top: float,
    rows: list[tuple[str, ...]],
) -> float:
    """Draw a ruled table that pdfplumber can recover; return its bottom top."""
    width = _TABLE_WIDTH * len(rows[0])
    height = _TABLE_ROW_HEIGHT * len(rows)
    for row_index in range(len(rows) + 1):
        y = 800.0 - top - row_index * _TABLE_ROW_HEIGHT
        canvas.line(left, y, left + width, y)
    for col_index in range(len(rows[0]) + 1):
        x = left + col_index * _TABLE_WIDTH
        canvas.line(x, 800.0 - top, x, 800.0 - top - height)
    canvas.setFont("Helvetica", 10.0)
    for row_index, row in enumerate(rows):
        baseline = 800.0 - top - row_index * _TABLE_ROW_HEIGHT - _TABLE_ROW_HEIGHT + 7.0
        for col_index, cell in enumerate(row):
            canvas.drawString(left + col_index * _TABLE_WIDTH + 4.0, baseline, cell)
    return top + height


def _write_pdf(
    path: Path,
    pages: list[tuple[list[str], list[tuple[str, ...]] | None]],
) -> None:
    """Write a deterministic PDF from text lines and optional ruled tables."""
    path.parent.mkdir(parents=True, exist_ok=True)
    canvas = _CANVAS.Canvas(str(path))
    for lines, rows in pages:
        top = 40.0
        canvas.setFont("Helvetica", 10.5)
        for line in lines:
            canvas.drawString(72.0, 800.0 - top, line)
            top += 15.0
        if rows is not None:
            _ = _draw_table(canvas, 72.0, top + 12.0, rows)
        canvas.showPage()
    canvas.save()


def _two_pdf_paper(directory: Path, *, prohibited_supplement: bool = False) -> Path:
    """Build a paper folder with a two-page article and a supplement.

    With ``prohibited_supplement`` the supplement also gets a correction page
    (quarantined) and an ambiguous corrections headline (held).
    """
    folder = directory / "multi_pdf"
    _write_pdf(
        folder / ARTICLE,
        [
            (
                ["Synthetic article page one.", "Table 1. Article values"],
                [("Group", "N"), ("Control", "60")],
            ),
            (["Synthetic article page two."], None),
        ],
    )
    supplement_pages: list[tuple[list[str], list[tuple[str, ...]] | None]] = [
        (
            ["Synthetic supplement page one.", "Table S1. Supplementary values"],
            [("Marker", "Value"), ("X", "0.42")],
        )
    ]
    if prohibited_supplement:
        supplement_pages.extend(
            [
                (
                    ["Correction to: Synthetic article.", "Synthetic correction body."],
                    None,
                ),
                (["Corrections", "Ambiguous correction headline."], None),
            ]
        )
    _write_pdf(folder / SUPPLEMENT, supplement_pages)
    return folder


def test_two_pdfs_record_parse_quality_per_file_and_page(tmp_path: Path) -> None:
    folder = _two_pdf_paper(tmp_path)
    paper = ingest_files(folder).papers[0]

    parsed = parse_folder(paper.files, paper.paper_id, paper.path)

    assert [(page.file, page.page) for page in parsed.parse_quality] == [
        (ARTICLE, 1),
        (ARTICLE, 2),
        (SUPPLEMENT, 1),
    ]
    assert [page.tables for page in parsed.parse_quality] == [1, 0, 1]
    assert all(page.skipped_reason is None for page in parsed.parse_quality)

    span_ids = [span.span_id for span in parsed.spans]
    assert len(span_ids) == len(set(span_ids))
    page_spans = {
        (span.file, span.page): span.span_id
        for span in parsed.spans
        if span.kind is LocatorKind.PAGE_SPAN
    }
    assert page_spans[(ARTICLE, 1)] != page_spans[(SUPPLEMENT, 1)]

    assert [table.table_id for table in parsed.tables] == ["T1", "T2"]
    supplement_cells = [
        span
        for span in parsed.spans
        if span.file == SUPPLEMENT and span.kind is LocatorKind.TABLE_CELL
    ]
    assert supplement_cells
    assert {span.table_id for span in supplement_cells} == {"T2"}


def test_two_pdfs_persist_duplicate_page_one_without_collision(tmp_path: Path) -> None:
    folder = _two_pdf_paper(tmp_path)
    paper = ingest_files(folder).papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)
    manifests = classify_pages(parsed)
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    try:
        repository = Repository(database)
        persist_visible(parsed, manifests, repository, "run-1")

        stored = repository.get_parse_quality("run-1", paper.paper_id)
        assert [(page.file, page.page) for page in stored] == [
            (ARTICLE, 1),
            (ARTICLE, 2),
            (SUPPLEMENT, 1),
        ]

        # Replacing one file's page 1 must not touch the other file's page 1.
        repository.insert_parse_quality(
            "run-1",
            paper.paper_id,
            PageQuality(file=ARTICLE, page=1, chars=1),
        )
        updated = repository.get_parse_quality("run-1", paper.paper_id)
        assert len(updated) == 3
        by_key = {(page.file, page.page): page for page in updated}
        assert by_key[(ARTICLE, 1)].chars == 1
        assert by_key[(SUPPLEMENT, 1)].chars == stored[2].chars
    finally:
        database.close()


def test_supplement_quarantine_leaves_the_article_visible(tmp_path: Path) -> None:
    folder = _two_pdf_paper(tmp_path, prohibited_supplement=True)
    paper = ingest_files(folder).papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)

    manifests = classify_pages(parsed)

    assert any(
        record.file == SUPPLEMENT and record.page == 2 and record.label == "correction"
        for record in manifests.quarantine
    )
    assert any(record.file == SUPPLEMENT and record.page == 3 for record in manifests.held)
    assert not any(record.file == ARTICLE for record in manifests.quarantine)
    assert {span.file for span in manifests.visible_spans} == {ARTICLE, SUPPLEMENT}
    assert not any(
        span.file == SUPPLEMENT and span.page in {2, 3} for span in manifests.visible_spans
    )
    # Parse quality still covers every page of every file, including skipped ones.
    assert [(page.file, page.page) for page in parsed.parse_quality] == [
        (ARTICLE, 1),
        (ARTICLE, 2),
        (SUPPLEMENT, 1),
        (SUPPLEMENT, 2),
        (SUPPLEMENT, 3),
    ]


def test_supplement_table_citation_resolves(tmp_path: Path) -> None:
    folder = _two_pdf_paper(tmp_path)
    paper = ingest_files(folder).papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)
    manifests = classify_pages(parsed)
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    try:
        repository = Repository(database)
        persist_visible(parsed, manifests, repository, "run-1")
        cell = next(
            span
            for span in parsed.spans
            if span.file == SUPPLEMENT
            and span.kind is LocatorKind.TABLE_CELL
            and span.text == "0.42"
        )
        locator = cell.to_locator()
        assert isinstance(locator, TableCell)
        assert locator.file == SUPPLEMENT
        assert locator.page == 1
        assert locator.table_id == "T2"
        assert SUPPLEMENT in locator_human(locator)

        record = DossierRecord(
            policy_version=POLICY_VERSION,
            paper_id=paper.paper_id,
            main_claims=[
                Claim(
                    id="C1",
                    text=cell.text,
                    is_main=True,
                    locator=locator,
                    span_id=cell.span_id,
                )
            ],
            parse_quality=parsed.parse_quality,
        )
        context = RuleContext(record=record, resolver=repository, run_id="run-1")

        assert check_locator_resolution(context) == []
        assert check_parse_quality(context) == []
    finally:
        database.close()
