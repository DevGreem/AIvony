"""Tests for placeholder expansion and dossier rendering."""

from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Mapping
from typing import Any, cast

import markdown2  # pyright: ignore[reportMissingTypeStubs]
import pytest
from markdown_it import MarkdownIt

from aivony.render import (
    PlaceholderError,
    compute_derived,
    dossier_dict,
    dossier_json,
    expand_text,
    render_dossier,
)
from aivony.render.escaping import escape_cell, escape_inline
from aivony.render.markdown import _literal_cell  # pyright: ignore[reportPrivateUsage]
from aivony.types import (
    BasisCode,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    ClaimVerdict,
    Confidence,
    DataCodeCheck,
    DerivedValue,
    DossierRecord,
    EvidenceRef,
    EvidenceTier,
    ExcludedFile,
    GapType,
    IsolationTier,
    LocatorKind,
    PageQuality,
    PageSpan,
    PaperStatus,
    Question,
    Recommendation,
    RecommendationDecision,
    ReportingGap,
    SourceKind,
    Span,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)
from aivony.validate import lint

BBOX: tuple[float, float, float, float] = (11.1, 22.2, 33.3, 44.4)


class FakeResolver:
    """In-memory placeholder lookup for render tests."""

    def __init__(
        self,
        spans: list[Span] | None = None,
        derived: Mapping[str, DerivedValue] | None = None,
    ) -> None:
        self._spans: dict[str, Span] = {span.span_id: span for span in spans or []}
        self._derived: dict[str, DerivedValue] = dict(derived or {})

    def get_span(self, span_id: str) -> Span | None:
        return self._spans.get(span_id)

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        return self._derived.get(derived_id)

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        del span_id, file, page
        return False

    def get_policy_version(self, run_id: str) -> str | None:
        del run_id
        return "1"

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        del run_id, paper_id
        return []


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _span(span_id: str, text: str, *, page: int = 1, file: str = "paper.pdf") -> Span:
    return Span(
        span_id=span_id,
        file=file,
        kind=LocatorKind.PAGE_SPAN,
        page=page,
        char_start=0,
        char_end=len(text),
        bbox=BBOX,
        text=text,
        text_hash=_hash(text),
    )


def _dx(a: str, b: str, operation: str, *, unit: str | None = None) -> DerivedValue:
    return DerivedValue(
        id="D1",
        operation=operation,
        input_span_ids=[a, b],
        unit=unit,
        precision=2,
    )


def _claim(span: Span) -> Claim:
    return Claim(
        id="C1",
        text=span.text,
        claim_type=ClaimType.DESCRIPTIVE,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        locator=span.to_locator(),
        span_id=span.span_id,
    )


def _verdict(span: Span) -> VerdictRecord:
    return VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=[span.span_id],
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="The reported table supports the claim.",
        evidence_refs=[
            EvidenceRef(
                span_id=span.span_id,
                locator=span.to_locator(),
                text=span.text,
                tier=EvidenceTier.PAPER_TABLE,
                source_kind=SourceKind.TEXT,
                matches_claim=True,
            )
        ],
    )


def _record() -> DossierRecord:
    span = _span("S1", "The treatment reduced the outcome by 12 points.")
    return DossierRecord(
        policy_version="1",
        paper_id="mini_paper",
        title="Añejo trial",
        summary="The paper reports {{span:S1}} and {{derived:D1}} in total.",
        main_claims=[_claim(span)],
        evidence_check=[ClaimVerdict(claim_id="C1", verdict=_verdict(span))],
        data_code_check=DataCodeCheck(outcomes=["Execution is disabled by policy."]),
        recommendation=Recommendation(
            decision=RecommendationDecision.ACCEPT,
            confidence=Confidence.MEDIUM,
            rationale="The main claim is verified.",
            basis_refs=["C1"],
        ),
        excluded_files=[
            ExcludedFile(
                path="supplements/correction.pdf",
                reason="prohibited_type",
                label="correction",
                kind="file",
            )
        ],
        parse_quality=[PageQuality(page=1, chars=500)],
    )


def _resolver() -> FakeResolver:
    span = _span("S1", "The treatment reduced the outcome by 12 points.")
    other = _span("S2", "The control group scored 30 points.")
    derived = DerivedValue(
        id="D1",
        operation="sum",
        input_span_ids=["S1", "S2"],
        precision=2,
        computed_output="999.00",
    )
    return FakeResolver(spans=[span, other], derived={"D1": derived})


def test_expand_text_resolves_span_and_derived() -> None:
    resolver = _resolver()
    expanded = expand_text(
        "Quote: {{span:S1}} Total: {{derived:D1}}.",
        _record(),
        resolver,
    )
    span = resolver.get_span("S1")
    assert span is not None
    assert span.text in expanded.text
    assert "42.00" in expanded.text
    assert expanded.unknown_ids == []
    assert expanded.quote_words == [len(span.text.split())]


def test_expand_text_recomputes_instead_of_trusting_record() -> None:
    resolver = _resolver()
    derived = resolver.get_derived_value("D1")
    assert derived is not None
    assert derived.computed_output == "999.00"
    assert compute_derived(derived, resolver) == "42.00"


def test_expand_text_truncates_long_quotes() -> None:
    long_text = " ".join(f"word{index}" for index in range(30))
    resolver = FakeResolver(spans=[_span("S1", long_text)])
    expanded = expand_text("{{span:S1}}", _record(), resolver)
    assert expanded.text.endswith("…")
    assert len(expanded.text.removesuffix("…").split()) == 25
    assert expanded.quote_words == [25]


def test_expand_text_rejects_unknown_ids() -> None:
    with pytest.raises(PlaceholderError) as error:
        expand_text("{{span:S999}}", _record(), _resolver())
    assert error.value.unknown_ids == ["S999"]


def test_compute_derived_operations() -> None:
    resolver = FakeResolver(
        spans=[_span("S1", "10 apples"), _span("S2", "4 apples")],
    )
    assert compute_derived(_dx("S1", "S2", "sum"), resolver) == "14.00"
    assert compute_derived(_dx("S1", "S2", "difference"), resolver) == "6.00"
    assert compute_derived(_dx("S1", "S2", "ratio"), resolver) == "2.50"
    assert compute_derived(_dx("S1", "S2", "percentage", unit="percent"), resolver) == "250.00%"
    assert compute_derived(_dx("S1", "S2", "delta"), resolver) == "-6.00"


def test_dossier_json_is_stable_and_preserves_unicode() -> None:
    record = _record()
    first = dossier_json(record)
    second = dossier_json(record)
    assert first == second
    assert first.endswith("\n")
    assert "Añejo" in first
    payload: dict[str, object] = json.loads(first)
    assert next(iter(payload)) == "schema_version"
    assert payload["paper_id"] == "mini_paper"
    assert dossier_dict(record)["policy_version"] == "1"


def test_markdown_has_required_sections_and_human_citation() -> None:
    rendered = render_dossier(_record(), _resolver())
    for heading in (
        "## Summary",
        "## Main claims",
        "## Evidence check",
        "## Data and code check",
        "## Reporting gaps",
        "## Questions for the authors",
        "## Recommendation",
        "## Excluded files",
        "## Parse quality",
    ):
        assert heading in rendered
    assert "paper.pdf p. 1" in rendered
    assert "11.1" not in rendered
    assert "42.00" in rendered


def test_failed_record_renders_without_verdicts() -> None:
    failed = DossierRecord(
        policy_version="1",
        paper_id="broken_paper",
        status=PaperStatus.FAILED,
        failure_reason="pipeline_error",
        parse_quality=[PageQuality(page=1, chars=0, skipped_reason="no_text_layer")],
    )
    rendered = render_dossier(failed, FakeResolver())
    assert "failed" in rendered
    assert "pipeline_error" in rendered
    assert "## Summary" in rendered
    assert "Verified" not in rendered
    assert "Contradicted" not in rendered
    assert "bbox" not in rendered


def test_safety_flags_section_lists_metadata() -> None:
    record = _record().model_copy(
        update={
            "metadata": {
                "instruction_like_spans": ["S1", "S9"],
                "warnings": ["Figure 2 has no caption."],
            }
        }
    )
    rendered = render_dossier(record, _resolver())
    assert "## Safety flags" in rendered
    assert "S1" in rendered
    assert "S9" in rendered
    assert "Figure 2 has no caption." in rendered
    assert "## Safety flags" not in render_dossier(_record(), _resolver())


def test_public_json_truncates_evidence_quotes_and_remains_lintable() -> None:
    words = ["alpha"] * 30
    span = _span("S1", " ".join(words))
    resolver = FakeResolver(spans=[span])
    claim = Claim(
        id="C1",
        text=" ".join(words[:6]),
        claim_type=ClaimType.DESCRIPTIVE,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        locator=span.to_locator(),
        span_id="S1",
    )
    verdict = VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=["S1"],
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="The paper table supports the claim.",
        evidence_refs=[
            EvidenceRef(
                span_id="S1",
                locator=span.to_locator(),
                text=span.text,
                tier=EvidenceTier.PAPER_TABLE,
                source_kind=SourceKind.TEXT,
                matches_claim=True,
            )
        ],
    )
    record = DossierRecord(
        policy_version="1",
        paper_id="long_quote",
        summary="The paper reports a descriptive claim.",
        main_claims=[claim],
        evidence_check=[ClaimVerdict(claim_id="C1", verdict=verdict)],
        data_code_check=DataCodeCheck(outcomes=["Execution is disabled by policy."]),
        recommendation=Recommendation(
            decision=RecommendationDecision.ACCEPT,
            confidence=Confidence.MEDIUM,
            rationale="All main claims are verified.",
            basis_refs=["C1"],
        ),
        parse_quality=[PageQuality(page=1, chars=500)],
    )

    payload = dossier_dict(record)
    entries = cast(list[dict[str, Any]], payload["evidence_check"])
    verdict_payload = cast(dict[str, Any], entries[0]["verdict"])
    references = cast(list[dict[str, Any]], verdict_payload["evidence_refs"])
    public_text = cast(str, references[0]["text"])
    assert public_text.endswith("…")
    assert len(public_text.removesuffix("…").split()) == 25

    original_text = record.evidence_check[0].verdict.evidence_refs[0].text
    assert len(original_text.split()) == 30
    restored = DossierRecord.model_validate_json(dossier_json(record))
    assert restored.evidence_check[0].verdict.evidence_refs[0].text == public_text

    truncated_reference = (
        record.evidence_check[0].verdict.evidence_refs[0].model_copy(update={"text": public_text})
    )
    truncated_record = record.model_copy(
        update={
            "evidence_check": [
                ClaimVerdict(
                    claim_id="C1",
                    verdict=record.evidence_check[0].verdict.model_copy(
                        update={"evidence_refs": [truncated_reference]}
                    ),
                )
            ]
        }
    )
    report = lint(truncated_record, resolver, "run-1")
    assert report.ok, report.findings


def test_unsafe_free_values_render_as_literal_text() -> None:
    record = _record().model_copy(
        update={
            "reporting_gaps": [
                ReportingGap(
                    id="G1\n# H",
                    gap_type=GapType.MISSING_INFORMATION,
                    text="Missing baseline data.",
                    basis_refs=["S1"],
                )
            ],
            "data_code_check": DataCodeCheck(
                files=["![x](http://t/p)"],
                outcomes=["# Injected\nline"],
                execution_status=CheckStatus.EXECUTION_DISABLED,
            ),
        }
    )
    rendered = render_dossier(record, _resolver())
    assert "`G1 # H`" in rendered
    assert "`![x](http://t/p)`" in rendered
    assert "\\# Injected line" in rendered
    assert "\n# H" not in rendered
    assert "\n# Injected" not in rendered
    without_code_span = rendered.replace("`![x](http://t/p)`", "")
    assert "![x](http://t/p)" not in without_code_span


_HOSTILE_CLAIM_TEXT = "Scores *drop* for _raw_scores_final_ [A] `B` | C."
_HOSTILE_QUOTE = "The *raw* _scores_ [table] `A` | B are in raw_scores_final.csv."

_HTML_TAG = re.compile(r"<[^>]+>")
_TABLE_ROW = re.compile(r"<tr>(.*?)</tr>", re.DOTALL)
_TABLE_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.DOTALL)


def _hostile_record() -> tuple[DossierRecord, FakeResolver]:
    first = _span("S1", _HOSTILE_QUOTE, file="raw_scores_final.csv")
    second = _span("S2", "A second span.", page=2)
    claim_one = Claim(
        id="C1",
        text=_HOSTILE_CLAIM_TEXT,
        claim_type=ClaimType.DESCRIPTIVE,
        claim_type_source=ClaimTypeSource.TRIGGER,
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        locator=first.to_locator(),
        span_id="S1",
    )
    claim_two = claim_one.model_copy(
        update={
            "id": "C2",
            "text": "Biomarker X predicts raw_scores_final.csv.",
            "is_central": False,
        }
    )
    verified = VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        basis_refs=["S1"],
        evidence_confidence=Confidence.MEDIUM,
        evidence_confidence_rationale="The _table_ supports *this* claim.",
        evidence_refs=[
            EvidenceRef(
                span_id="S1",
                locator=first.to_locator(),
                text=_HOSTILE_QUOTE,
                tier=EvidenceTier.PAPER_TABLE,
                source_kind=SourceKind.TEXT,
                matches_claim=True,
            )
        ],
    )
    cannot_assess = VerdictRecord(
        value=VerdictValue.CANNOT_ASSESS,
        reason_code=VerdictReason.INFERENCE_STANDARD_NOT_MET,
        basis_code=BasisCode.NONE,
        evidence_confidence=Confidence.LOW,
        evidence_confidence_rationale="No _randomized_ comparison in [S1].",
    )
    record = DossierRecord(
        policy_version="1",
        paper_id="raw_scores_final",
        title="A *bold* title with _underscores_ and [brackets] `tick` | pipe",
        sections_not_assessed=["inference_standard_not_met", "processed_data, paper_table"],
        summary=(
            "# Heading\n- list item\n1. ordered item\n"
            "Scores *drop* for _processed_data, paper_table_ in [group] `A` | B "
            "and **strong** text."
        ),
        main_claims=[claim_one, claim_two],
        evidence_check=[
            ClaimVerdict(claim_id="C1", verdict=verified),
            ClaimVerdict(claim_id="C2", verdict=cannot_assess),
        ],
        data_code_check=DataCodeCheck(
            files=["raw_scores_final.csv", "results|table.csv"],
            tiers=[EvidenceTier.PROCESSED_DATA, EvidenceTier.PAPER_TABLE],
            checks=[
                CheckResult(
                    check_id="K1",
                    claim_id="C1",
                    template_id="raw_scores_template",
                    inputs={},
                    output="a|b *raw*",
                    locator=PageSpan(
                        file="results|table.csv",
                        page=2,
                        char_start=0,
                        char_end=10,
                    ),
                    status=CheckStatus.OK,
                    basis_code=BasisCode.INTERNAL_CONSISTENCY,
                    tier=EvidenceTier.PAPER_TABLE,
                    source_kind=SourceKind.TABLE,
                )
            ],
            execution_status=CheckStatus.EXECUTION_DISABLED,
            isolation_tier=IsolationTier.NONE,
            outcomes=["processed_data, paper_table"],
        ),
        reporting_gaps=[
            ReportingGap(
                id="G1",
                gap_type=GapType.MISSING_INFORMATION,
                text="Missing *baseline* [data] `A` | B.",
                basis_refs=["S1"],
                inference=True,
                inference_reason="inference_standard_not_met",
            )
        ],
        questions=[
            Question(
                text="Why _no_ baseline [values]?",
                basis_refs=["S1"],
                inference=True,
                inference_reason="processed_data, paper_table",
            )
        ],
        recommendation=Recommendation(
            decision=RecommendationDecision.MAJOR_REVISION,
            confidence=Confidence.MEDIUM,
            rationale="Because *claims* _fail_ [policy] `A` | B.",
            basis_refs=["C1"],
        ),
        excluded_files=[
            ExcludedFile(
                path="supplements/raw_scores_final.csv",
                reason="prohibited_type",
                label="correction",
                kind="file",
            ),
            ExcludedFile(
                path="supplements/raw|notes.pdf",
                reason="prohibited_header",
                label="correction",
                kind="page",
                page=3,
            ),
        ],
        parse_quality=[PageQuality(page=1, chars=10, skipped_reason="no_text_layer | scanned")],
        metadata={
            "instruction_like_spans": ["S1"],
            "warnings": ["Figure 2 _caption_ uses *emphasis* and `code`."],
        },
    )
    return record, FakeResolver(spans=[first, second])


def _ui_html(markdown_text: str) -> str:
    escaped = html.escape(markdown_text, quote=False)
    return cast(str, markdown2.markdown(escaped, extras=["fenced-code-blocks", "tables"]))


def _commonmark_html(markdown_text: str) -> str:
    return MarkdownIt("commonmark").enable("table").render(markdown_text)


def _visible(html_text: str) -> str:
    return " ".join(html.unescape(_HTML_TAG.sub("", html_text)).split())


def _table_rows(html_text: str) -> list[list[str]]:
    return [
        [_visible(cell) for cell in _TABLE_CELL.findall(row)]
        for row in _TABLE_ROW.findall(html_text)
    ]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("\\", "\\\\"),
        ("`", "\\`"),
        ("*", "\\*"),
        ("_", "\\_"),
        ("{", "\\{"),
        ("}", "\\}"),
        ("[", "\\["),
        ("]", "\\]"),
        ("(", "\\("),
        (")", "\\)"),
        ("#", "\\#"),
        ("!", "\\!"),
    ],
)
def test_escape_inline_escapes_each_metacharacter(source: str, expected: str) -> None:
    assert escape_inline(source) == expected


def test_escape_inline_collapses_whitespace_and_newlines() -> None:
    assert escape_inline("  alpha\n\t beta \r\n gamma  ") == "alpha beta gamma"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("- item", "\\- item"),
        ("+ item", "\\+ item"),
        ("-", "\\-"),
        ("1. item", "1\\. item"),
        ("12) item", "12\\) item"),
        ("1.5 is a number", "1\\.5 is a number"),
    ],
)
def test_escape_inline_neutralizes_leading_block_markers(source: str, expected: str) -> None:
    assert escape_inline(source) == expected


def test_escape_inline_leaves_non_portable_characters_alone() -> None:
    source = '< > & ~ $ " % , / : ; = ? @ ^'
    assert escape_inline(source) == source


def test_escape_inline_keeps_pipe_and_escape_cell_escapes_it() -> None:
    assert escape_inline("a|b") == "a|b"
    assert escape_cell("a|b") == "a\\|b"


def test_record_values_are_escaped_exactly_once() -> None:
    record, resolver = _hostile_record()
    rendered = render_dossier(record, resolver)

    assert "inference\\_standard\\_not\\_met" in rendered
    assert "inference\\\\_standard" not in rendered
    assert "processed\\_data, paper\\_table" in rendered
    assert "supplements/raw\\|notes.pdf" in rendered
    assert "\\\\|" not in rendered


def test_literal_cell_keeps_pipe_inside_a_table_column() -> None:
    rendered = _literal_cell("results|table.csv")
    assert rendered == "`results\\|table.csv`"

    document = "\n".join(["| ID | Path |", "| --- | --- |", f"| K1 | {rendered} |"])
    for html_text in (_ui_html(document), _commonmark_html(document)):
        rows = _table_rows(html_text)
        assert len(rows) == 2
        assert rows[1] == ["K1", "results|table.csv"]


def test_excluded_span_identifier_is_a_table_safe_code_span() -> None:
    record = _record().model_copy(
        update={
            "excluded_files": [
                ExcludedFile(
                    path="supplements/correction.pdf",
                    reason="prohibited_type",
                    label="correction",
                    kind="span",
                    span_id="S1|raw_span",
                ),
                ExcludedFile(
                    path="paper.pdf",
                    reason="prohibited_header",
                    label="correction",
                    kind="file",
                ),
                ExcludedFile(
                    path="supplements/empty_span.pdf",
                    reason="prohibited_type",
                    label="correction",
                    kind="file",
                    span_id="",
                ),
            ]
        }
    )
    rendered = render_dossier(record, _resolver())

    assert "`S1\\|raw_span`" in rendered
    assert "\\\\|" not in rendered
    assert "| paper.pdf | prohibited\\_header | correction | file | - | - |" in rendered
    assert "| paper.pdf | prohibited\\_header | correction | file | - | \\- |" not in rendered
    assert (
        "| supplements/empty\\_span.pdf | prohibited\\_type | correction | file | - | - |"
        in rendered
    )

    for html_text in (_ui_html(rendered), _commonmark_html(rendered)):
        rows = _table_rows(html_text)
        span_row = next(row for row in rows if row and row[0] == "supplements/correction.pdf")
        assert len(span_row) == 6
        assert span_row[5] == "S1|raw_span"
        assert "<code>S1|raw_span</code>" in html_text
        missing_row = next(row for row in rows if row and row[0] == "paper.pdf")
        assert len(missing_row) == 6
        assert missing_row[5] == "-"
        empty_row = next(row for row in rows if row and row[0] == "supplements/empty_span.pdf")
        assert len(empty_row) == 6
        assert empty_row[5] == "-"


def test_record_text_is_literal_in_both_markdown_pipelines() -> None:
    record, resolver = _hostile_record()
    rendered = render_dossier(record, resolver)

    ui_html = _ui_html(rendered)
    commonmark_html = _commonmark_html(rendered)

    for html_text in (ui_html, commonmark_html):
        visible = _visible(html_text)
        for value in (
            "inference_standard_not_met",
            "internal_consistency",
            "processed_data, paper_table",
            "raw_scores_final.csv",
        ):
            assert value in visible
        assert "<em>" not in html_text
        assert "<a " not in html_text
        for injected in (
            "<strong>inference",
            "<strong>internal",
            "<strong>processed",
            "<strong>raw_scores",
        ):
            assert injected not in html_text
    assert _visible(ui_html) == _visible(commonmark_html)


def test_metacharacters_do_not_create_structure_or_extra_columns() -> None:
    record, resolver = _hostile_record()
    rendered = render_dossier(record, resolver)

    for html_text in (_ui_html(rendered), _commonmark_html(rendered)):
        visible = _visible(html_text)
        assert _HOSTILE_CLAIM_TEXT in visible
        assert "A *bold* title with _underscores_ and [brackets] `tick` | pipe" in visible
        assert "<em>" not in html_text
        assert "<a " not in html_text
        assert "<strong>bold</strong>" not in html_text
        assert "<h1>Heading" not in html_text
        assert "<li>list item" not in html_text
        assert "<li>ordered item" not in html_text

        rows = _table_rows(html_text)
        claim_row = next(row for row in rows if row and row[0] == "C1")
        assert len(claim_row) == 8
        assert claim_row[1] == _HOSTILE_CLAIM_TEXT
        check_row = next(row for row in rows if row and row[0] == "K1")
        assert len(check_row) == 6
        assert check_row[4] == "a|b *raw*"
        excluded_row = next(row for row in rows if row and row[0] == "supplements/raw|notes.pdf")
        assert len(excluded_row) == 6
        parse_row = next(row for row in rows if row and "no_text_layer | scanned" in row)
        assert len(parse_row) == 6


def test_renderer_structure_survives_both_pipelines() -> None:
    record, resolver = _hostile_record()
    rendered = render_dossier(record, resolver)

    for html_text in (_ui_html(rendered), _commonmark_html(rendered)):
        assert "<h1>Dossier:" in html_text
        for heading in (
            "Summary",
            "Main claims",
            "Evidence check",
            "Data and code check",
            "Reporting gaps",
            "Questions for the authors",
            "Recommendation",
            "Excluded files",
            "Safety flags",
            "Parse quality",
        ):
            assert f"<h2>{heading}</h2>" in html_text
        assert "<strong>Status:</strong>" in html_text
        assert "<ul>" in html_text
        assert "<li>" in html_text
        assert "<table>" in html_text
        assert "<code>raw_scores_final</code>" in html_text


def test_html_characters_stay_unescaped_for_the_ui_pipeline() -> None:
    record = _record().model_copy(
        update={
            "summary": "A <b>bold</b> claim & an entity.",
            "title": "T <i>x</i> & y",
        }
    )
    rendered = render_dossier(record, _resolver())

    assert "<b>bold</b>" in rendered
    assert "& an entity" in rendered
    assert "&lt;" not in rendered
    assert "&amp;" not in rendered
    assert "\\<" not in rendered

    ui_html = _ui_html(rendered)
    assert "<b>" not in ui_html
    assert "A <b>bold</b> claim & an entity." in _visible(ui_html)


def test_multiline_summary_flattens_to_one_paragraph() -> None:
    record = _record().model_copy(update={"summary": "# Heading\n- list item\n1. ordered item"})
    rendered = render_dossier(record, _resolver())

    assert "\n# Heading" not in rendered
    assert "\\# Heading - list item 1. ordered item" in rendered

    for html_text in (_ui_html(rendered), _commonmark_html(rendered)):
        assert "<h1>Heading" not in html_text
        assert "<li>list item" not in html_text
        assert "<li>ordered item" not in html_text
        assert "# Heading - list item 1. ordered item" in _visible(html_text)


@pytest.mark.parametrize(
    ("summary", "escaped"),
    [
        ("- list item", "\\- list item"),
        ("+ list item", "\\+ list item"),
        ("1. ordered item", "1\\. ordered item"),
    ],
)
def test_summary_starting_with_a_block_marker_stays_a_paragraph(summary: str, escaped: str) -> None:
    record = _record().model_copy(update={"summary": summary})
    rendered = render_dossier(record, _resolver())

    assert escaped in rendered
    for html_text in (_ui_html(rendered), _commonmark_html(rendered)):
        assert "<li>list item" not in html_text
        assert "<li>ordered item" not in html_text
        assert summary in _visible(html_text)
