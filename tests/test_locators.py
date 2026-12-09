"""Locator round-trip, validation, and rendering tests."""

from __future__ import annotations

from typing import Any, cast

import pytest
from pydantic import BaseModel, ValidationError

from aivony.types import (
    FigureCaption,
    FileLine,
    ImageTranscription,
    Locator,
    PageSpan,
    SectionSpan,
    SheetCell,
    TableCell,
    locator_from_json,
    locator_human,
    locator_stable_str,
    locator_to_json,
    validate_locator,
)

BBOX: tuple[float, float, float, float] = (10.0, 20.0, 30.0, 40.0)

SAMPLE_LOCATORS: list[Locator] = [
    PageSpan(
        file="paper.pdf",
        page=4,
        char_start=10,
        char_end=120,
        bbox=BBOX,
        text_hash="hash-page",
        printed_page="112",
    ),
    SectionSpan(
        file="paper.pdf",
        section="Methods",
        char_start=100,
        char_end=250,
        page=3,
        bbox=BBOX,
        text_hash="hash-section",
    ),
    TableCell(
        file="paper.pdf",
        page=4,
        table_id="T2",
        row=3,
        col=2,
        caption="Baseline characteristics",
        text_hash="hash-cell",
    ),
    SheetCell(file="data/measurements.csv", sheet="Sheet1", row=2, col=3, text_hash="hash-sheet"),
    FigureCaption(
        file="paper.pdf",
        page=2,
        figure_id="F1",
        char_start=0,
        char_end=40,
        bbox=BBOX,
        text_hash="hash-figure",
    ),
    FileLine(file="code.py", line_start=10, line_end=12, text_hash="hash-line"),
    ImageTranscription(
        file="paper.pdf",
        page=3,
        bbox=BBOX,
        image_hash="image-hash",
        model_version="vision-v1",
        text_hash="hash-image",
    ),
]


@pytest.mark.parametrize(
    "locator", SAMPLE_LOCATORS, ids=[str(locator.kind) for locator in SAMPLE_LOCATORS]
)
def test_locator_json_round_trip(locator: Locator) -> None:
    encoded = locator_to_json(locator)
    assert isinstance(encoded, dict)
    assert encoded["kind"] == locator.kind

    decoded = locator_from_json(encoded)
    assert decoded == locator
    validate_locator(decoded)


@pytest.mark.parametrize(
    "locator", SAMPLE_LOCATORS, ids=[str(locator.kind) for locator in SAMPLE_LOCATORS]
)
def test_locator_stable_form_is_deterministic(locator: Locator) -> None:
    first = locator_stable_str(locator)
    second = locator_stable_str(locator_from_json(locator_to_json(locator)))
    assert first == second
    assert "\n" not in first


def test_locator_stable_form_examples() -> None:
    assert locator_stable_str(SAMPLE_LOCATORS[0]) == (
        "page_span|file=paper.pdf|page=4|chars=10-120"
    )
    assert locator_stable_str(SAMPLE_LOCATORS[1]) == (
        "section_span|file=paper.pdf|section=Methods|chars=100-250|page=3"
    )
    assert locator_stable_str(SAMPLE_LOCATORS[2]) == (
        "table_cell|file=paper.pdf|page=4|table=T2|row=3|col=2"
    )
    assert locator_stable_str(SAMPLE_LOCATORS[3]) == (
        "sheet_cell|file=data/measurements.csv|sheet=Sheet1|row=2|col=3"
    )
    assert locator_stable_str(SAMPLE_LOCATORS[4]) == (
        "figure_caption|file=paper.pdf|page=2|figure=F1|chars=0-40"
    )
    assert locator_stable_str(SAMPLE_LOCATORS[5]) == "file_line|file=code.py|lines=10-12"
    assert locator_stable_str(SAMPLE_LOCATORS[6]) == (
        "image_transcription|file=paper.pdf|page=3|bbox=10.0,20.0,30.0,40.0"
        "|image=image-hash|model=vision-v1"
    )


def test_locator_human_examples() -> None:
    assert locator_human(SAMPLE_LOCATORS[0]) == "paper.pdf p. 4"
    assert locator_human(SAMPLE_LOCATORS[1]) == "paper.pdf section Methods, p. 3"
    assert locator_human(SAMPLE_LOCATORS[2]) == ("paper.pdf p. 4, Table 2, row 3, col 2")
    assert locator_human(SAMPLE_LOCATORS[3]) == ("data/measurements.csv sheet Sheet1, row 2, col 3")
    assert locator_human(SAMPLE_LOCATORS[4]) == "paper.pdf p. 2, Figure 1 caption"
    assert locator_human(SAMPLE_LOCATORS[5]) == "code.py lines 10-12"
    assert locator_human(SAMPLE_LOCATORS[6]) == "paper.pdf p. 3 (image transcription)"


def test_file_line_single_line_human_form() -> None:
    locator = FileLine(file="code.py", line_start=7, line_end=7)
    assert locator_human(locator) == "code.py line 7"


def test_section_span_without_page() -> None:
    locator = SectionSpan(file="paper.pdf", section="Discussion", char_start=0, char_end=20)
    assert locator_human(locator) == "paper.pdf section Discussion"


@pytest.mark.parametrize(
    ("model", "payload", "missing"),
    [
        (PageSpan, {"file": "paper.pdf", "page": 1, "char_start": 0, "char_end": 5}, "page"),
        (
            SectionSpan,
            {"file": "paper.pdf", "section": "Methods", "char_start": 0, "char_end": 5},
            "section",
        ),
        (
            TableCell,
            {"file": "paper.pdf", "page": 1, "table_id": "T1", "row": 1, "col": 1},
            "row",
        ),
        (
            SheetCell,
            {"file": "data.csv", "sheet": "Sheet1", "row": 1, "col": 1},
            "col",
        ),
        (
            FigureCaption,
            {
                "file": "paper.pdf",
                "page": 1,
                "figure_id": "F1",
                "char_start": 0,
                "char_end": 5,
            },
            "figure_id",
        ),
        (FileLine, {"file": "code.py", "line_start": 1, "line_end": 2}, "line_end"),
        (
            ImageTranscription,
            {
                "file": "paper.pdf",
                "page": 1,
                "bbox": BBOX,
                "image_hash": "hash",
                "model_version": "v1",
            },
            "bbox",
        ),
    ],
)
def test_validate_locator_rejects_missing_field(
    model: type[BaseModel],
    payload: dict[str, Any],
    missing: str,
) -> None:
    values = dict(payload)
    values.pop(missing)
    locator = cast(Locator, model.model_construct(**values))
    with pytest.raises(ValueError):
        validate_locator(locator)


def test_validate_locator_rejects_inverted_ranges() -> None:
    with pytest.raises(ValueError):
        validate_locator(PageSpan(file="paper.pdf", page=1, char_start=10, char_end=5))
    with pytest.raises(ValueError):
        validate_locator(FileLine(file="code.py", line_start=9, line_end=2))


def test_construction_rejects_missing_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        PageSpan.model_validate({"file": "paper.pdf", "page": 1, "char_start": 0})
    with pytest.raises(ValidationError):
        PageSpan.model_validate(
            {
                "file": "paper.pdf",
                "page": 1,
                "char_start": 0,
                "char_end": 5,
                "bogus": True,
            }
        )
    with pytest.raises(ValidationError):
        PageSpan.model_validate({"file": "paper.pdf", "page": 0, "char_start": 0, "char_end": 5})


def test_locator_from_json_rejects_unknown_kind() -> None:
    with pytest.raises(ValidationError):
        locator_from_json({"kind": "page_span", "file": "paper.pdf"})
    with pytest.raises(ValidationError):
        locator_from_json({"kind": "mystery_span", "file": "paper.pdf"})
