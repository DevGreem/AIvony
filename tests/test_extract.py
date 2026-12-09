"""Tests for deterministic claim extraction and exact-substring verification."""

from __future__ import annotations

import json
from typing import Any

import pytest

from aivony import policy
from aivony.llm import LLMError, LLMResponse
from aivony.parse import ParsedDocument
from aivony.review import ClaimExtractionError, extract_claims
from aivony.types import Caps, LLMCall, LLMRequest, LocatorKind, Role, Span

FIVE_CLAIMS = (
    "The mean primary score was 12.4 in the intervention group.",
    "The intervention reduced the primary score compared with control.",
    "Biomarker X predicts the primary score.",
    "Scores were recorded for 120 synthetic participants.",
    "The analysis compared the intervention group with the control group.",
)
FIVE_CLAIMS_TEXT = "\n".join(FIVE_CLAIMS)
SIXTH_CLAIM = "The control group had a mean score of 14.9."
SIX_CLAIMS_TEXT = f"{FIVE_CLAIMS_TEXT}\n{SIXTH_CLAIM}"
RESULTS_TEXT = "\n".join(FIVE_CLAIMS[3:])
FOUR_CLAIMS_TEXT = "\n".join(FIVE_CLAIMS[:4])
PARAPHRASE = "The paper proves that biomarker X causes the outcome."
DUPLICATE_VARIANT = "THE MEAN  primary score was 12.4 in the intervention group."


class FakeLLM:
    """Offline client that replays one extractor payload or raises an error."""

    def __init__(
        self,
        payload: dict[str, Any] | None = None,
        error: LLMError | None = None,
    ) -> None:
        self.payload: dict[str, Any] = payload or {"claims": []}
        self.error: LLMError | None = error
        self.requests: list[LLMRequest] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        call = LLMCall(
            call_id="call-1",
            role=role,
            provider_id="fake",
            prompt_hash="hash",
            created_at="2026-01-01T00:00:00+00:00",
        )
        return LLMResponse(
            text=json.dumps(self.payload),
            data=self.payload,
            provider_model_version="fake",
            latency_ms=0,
            call=call,
        )


def _span(
    span_id: str,
    text: str,
    *,
    section: str | None = None,
    kind: LocatorKind = LocatorKind.SECTION_SPAN,
    page: int = 1,
) -> Span:
    return Span(
        span_id=span_id,
        file="paper.pdf",
        kind=kind,
        page=page,
        char_start=0,
        char_end=len(text),
        text=text,
        text_hash="hash",
        section=section,
    )


def _parsed(paper_id: str = "mini_paper") -> ParsedDocument:
    return ParsedDocument(
        paper_id=paper_id,
        files=[],
        pages=[],
        tables=[],
        figures=[],
        spans=[],
        parse_quality=[],
        data_documents=[],
        text_docs=[],
    )


def _item(
    text: str,
    span_id: str,
    *,
    is_main: bool,
    quantitative: bool = False,
    is_central: bool = False,
) -> dict[str, object]:
    return {
        "text": text,
        "span_id": span_id,
        "is_main": is_main,
        "is_central": is_central,
        "quantitative": quantitative,
    }


def _five_main_claims(span_id: str = "S1") -> list[dict[str, object]]:
    return [_item(text, span_id, is_main=True) for text in FIVE_CLAIMS]


def test_extract_accepts_exact_substring_and_rejects_paraphrase() -> None:
    spans = [_span("S1", FIVE_CLAIMS_TEXT, section="Abstract")]
    items = _five_main_claims()
    items.append(_item(PARAPHRASE, "S1", is_main=False, is_central=True))
    payload = {"claims": items}
    llm = FakeLLM(payload)

    claims = extract_claims(_parsed(), spans, llm, policy)

    assert [claim.id for claim in claims] == ["C1", "C2", "C3", "C4", "C5"]
    assert [claim.text for claim in claims] == list(FIVE_CLAIMS)
    assert all(claim.span_id == "S1" for claim in claims)
    assert all(claim.is_main for claim in claims)
    assert all(claim.claim_type is None for claim in claims)
    assert all(claim.locator is not None for claim in claims)
    assert all(claim.text != PARAPHRASE for claim in claims)
    assert "<<<PAPER_DATA" in llm.requests[0].messages[-1].content


def test_extract_accepts_a_single_claim() -> None:
    spans = [_span("S1", FIVE_CLAIMS[0], section="Abstract")]
    payload = {"claims": [_item(FIVE_CLAIMS[0], "S1", is_main=True)]}

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert [claim.id for claim in claims] == ["C1"]
    assert claims[0].text == FIVE_CLAIMS[0]
    assert claims[0].is_main
    assert claims[0].is_central


def test_extract_accepts_four_claims() -> None:
    spans = [_span("S1", FIVE_CLAIMS_TEXT, section="Abstract")]
    payload = {
        "claims": [_item(text, "S1", is_main=True) for text in FIVE_CLAIMS[:4]],
    }

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert [claim.id for claim in claims] == ["C1", "C2", "C3", "C4"]
    assert [claim.text for claim in claims] == list(FIVE_CLAIMS[:4])
    assert all(claim.is_main for claim in claims)


def test_extract_accepts_a_subset_of_main_claims() -> None:
    spans = [_span("S1", SIX_CLAIMS_TEXT, section="Results")]
    payload = {
        "claims": [
            _item(text, "S1", is_main=index < 4)
            for index, text in enumerate((*FIVE_CLAIMS, SIXTH_CLAIM))
        ]
    }

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 6
    assert [claim.id for claim in claims if claim.is_main] == ["C1", "C2", "C3", "C4"]
    assert [claim.id for claim in claims if not claim.is_main] == ["C5", "C6"]


def test_extract_deduplicates_claims_by_normalized_text() -> None:
    text = f"{FIVE_CLAIMS_TEXT}\n{DUPLICATE_VARIANT}"
    spans = [_span("S1", text, section="Abstract")]
    items = _five_main_claims()
    items.append(_item(DUPLICATE_VARIANT, "S1", is_main=True))
    payload = {"claims": items}

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 5
    assert claims[0].text == FIVE_CLAIMS[0]
    assert all(claim.text != DUPLICATE_VARIANT for claim in claims)


def test_extract_drops_a_duplicate_after_four_unique_claims() -> None:
    text = f"{FOUR_CLAIMS_TEXT}\n{DUPLICATE_VARIANT}"
    spans = [_span("S1", text, section="Abstract")]
    items = [_item(claim, "S1", is_main=True) for claim in FIVE_CLAIMS[:4]]
    items.append(_item(DUPLICATE_VARIANT, "S1", is_main=True))
    payload = {"claims": items}

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 4
    assert all(claim.text != DUPLICATE_VARIANT for claim in claims)


def test_extract_caps_claims_at_twelve() -> None:
    text = "\n".join(f"Finding number {index} was observed." for index in range(1, 14))
    spans = [_span("S1", text, section="Results")]
    payload = {
        "claims": [
            _item(f"Finding number {index} was observed.", "S1", is_main=True)
            for index in range(1, 14)
        ]
    }

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 12
    assert claims[-1].id == "C12"
    assert all(claim.text != "Finding number 13 was observed." for claim in claims)


def test_extract_honors_the_claims_per_paper_cap() -> None:
    text = "\n".join(f"Finding number {index} was observed." for index in range(1, 14))
    spans = [_span("S1", text, section="Results")]
    payload = {
        "claims": [
            _item(f"Finding number {index} was observed.", "S1", is_main=True)
            for index in range(1, 14)
        ]
    }

    claims = extract_claims(
        _parsed(),
        spans,
        FakeLLM(payload),
        policy,
        Caps(claims_per_paper=6),
    )

    assert len(claims) == 6
    assert claims[-1].id == "C6"
    assert all(claim.is_main for claim in claims)
    assert all(claim.text != "Finding number 7 was observed." for claim in claims)


def test_extract_honors_a_five_claim_cap() -> None:
    text = "\n".join(f"Finding number {index} was observed." for index in range(1, 8))
    spans = [_span("S1", text, section="Results")]
    payload = {
        "claims": [
            _item(f"Finding number {index} was observed.", "S1", is_main=True)
            for index in range(1, 8)
        ]
    }

    claims = extract_claims(
        _parsed(),
        spans,
        FakeLLM(payload),
        policy,
        Caps(claims_per_paper=5),
    )

    assert len(claims) == 5
    assert sum(claim.is_main for claim in claims) == 5
    assert [claim.id for claim in claims] == ["C1", "C2", "C3", "C4", "C5"]


def test_extract_honors_a_four_claim_cap() -> None:
    text = "\n".join(f"Finding number {index} was observed." for index in range(1, 8))
    spans = [_span("S1", text, section="Results")]
    payload = {
        "claims": [
            _item(f"Finding number {index} was observed.", "S1", is_main=True)
            for index in range(1, 8)
        ]
    }

    claims = extract_claims(
        _parsed(),
        spans,
        FakeLLM(payload),
        policy,
        Caps(claims_per_paper=4),
    )

    assert len(claims) == 4
    assert [claim.id for claim in claims] == ["C1", "C2", "C3", "C4"]
    assert all(claim.is_main for claim in claims)


def test_extract_limits_main_claims_to_eight() -> None:
    text = "\n".join(f"Finding number {index} was observed." for index in range(1, 11))
    spans = [_span("S1", text, section="Results")]
    payload = {
        "claims": [
            _item(f"Finding number {index} was observed.", "S1", is_main=True)
            for index in range(1, 11)
        ]
    }

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 10
    assert sum(claim.is_main for claim in claims) == 8
    assert [claim.id for claim in claims if not claim.is_main] == ["C9", "C10"]


def test_extract_marks_single_central_claim_from_abstract() -> None:
    spans = [
        _span("S1", "\n".join(FIVE_CLAIMS[:3]), section="Abstract"),
        _span("S2", RESULTS_TEXT, section="Results", page=2),
    ]
    payload = {
        "claims": [_item(text, "S2", is_main=True, is_central=True) for text in FIVE_CLAIMS[3:]]
        + [_item(text, "S1", is_main=True, is_central=True) for text in FIVE_CLAIMS[:3]],
    }

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 5
    central = [claim for claim in claims if claim.is_central]
    assert len(central) == 1
    assert central[0].id == "C3"


def test_extract_promotes_the_first_claim_when_no_main_is_marked() -> None:
    spans = [_span("S1", FIVE_CLAIMS_TEXT, section="Results")]
    payload = {
        "claims": [_item(text, "S1", is_main=False) for text in FIVE_CLAIMS],
    }

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert len(claims) == 5
    assert [claim.id for claim in claims if claim.is_main] == ["C1"]
    assert [claim.id for claim in claims if claim.is_central] == ["C1"]
    assert claims[0].text == FIVE_CLAIMS[0]


def test_extract_without_any_claim_fails() -> None:
    spans = [_span("S1", FIVE_CLAIMS_TEXT, section="Abstract")]
    payload: dict[str, Any] = {"claims": []}

    with pytest.raises(ClaimExtractionError) as error:
        extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    assert error.value.failure_class == "no_main_claims"


def test_extract_wraps_gateway_failures() -> None:
    spans = [_span("S1", FIVE_CLAIMS_TEXT, section="Abstract")]
    llm = FakeLLM(error=LLMError("rate_limit", "slow down"))

    with pytest.raises(ClaimExtractionError) as error:
        extract_claims(_parsed(), spans, llm, policy)

    assert error.value.failure_class == "rate_limit"


def test_extract_records_structured_quantitative_values() -> None:
    spans = [_span("S1", FIVE_CLAIMS_TEXT, section="Abstract")]
    items = _five_main_claims()
    items[0] = _item(FIVE_CLAIMS[0], "S1", is_main=True, quantitative=True)
    payload = {"claims": items}

    claims = extract_claims(_parsed(), spans, FakeLLM(payload), policy)

    quantitative = claims[0].quantitative
    assert quantitative is not None
    assert quantitative.value == 12.4
    assert quantitative.reported_text == FIVE_CLAIMS[0]
    assert quantitative.source_span == "S1"
    assert all(claim.quantitative is None for claim in claims[1:])
