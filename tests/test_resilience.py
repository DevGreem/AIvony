"""Offline tests for too-long handling, resume, budget/deadline, and limits."""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

import aivony.policy as policy_module
from aivony.ingest import ingest_files
from aivony.llm import (
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    OpenAICompatibleClient,
    QuotaExceeded,
    RateLimiter,
    ResponseCache,
)
from aivony.parse import Figure, PageText, ParsedDocument, Table, parse_folder, text_hash
from aivony.review import build_extract
from aivony.review.too_long import _extract_request  # pyright: ignore[reportPrivateUsage]
from aivony.service import PlanReport, PreflightError, ReviewService, doctor, plan
from aivony.types import (
    AppConfig,
    Budget,
    EvidenceTier,
    FileRecord,
    LLMCall,
    LocatorKind,
    ProviderConfig,
    Role,
    RoleConfig,
    Span,
)

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_KEY_VAR = "AIVONY_RESILIENCE_TEST_KEY"


class _FailingLLM:
    """Delegate to a fixture client but fail the selected papers."""

    def __init__(self, delegate: LLMClient, papers: frozenset[str] = frozenset()) -> None:
        self._delegate: LLMClient = delegate
        self._papers: frozenset[str] = papers

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Fail a target paper; an empty target set fails every paper."""
        if not self._papers or (request.paper_id is not None and request.paper_id in self._papers):
            raise LLMError("model_unavailable", "simulated provider failure")
        return self._delegate.complete(role, request)


class _RecordingLLM:
    """Record every completion before delegating to the fixture client."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate
        self.calls: list[tuple[Role, LLMRequest]] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Record the role and request, then delegate."""
        self.calls.append((role, request))
        return self._delegate.complete(role, request)

    def roles(self) -> list[Role]:
        """Return the recorded roles in call order."""
        return [role for role, _ in self.calls]


class _QuotaLLM:
    """Raise a provider quota refusal on the first call."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Refuse the call before any work is sent."""
        del role, request
        raise QuotaExceeded("rpd", "stub", "stub-model")


class _HighConfidenceLLM:
    """Delegate to the fixture client but raise the reviewer confidence."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Return the fixture response with a high recommendation confidence."""
        response = self._delegate.complete(role, request)
        if role is not Role.REVIEWER:
            return response
        payload: dict[str, Any] | None = copy.deepcopy(response.data)
        if payload is None:
            return response
        recommendation = payload.get("recommendation")
        if isinstance(recommendation, dict):
            cast(dict[str, Any], recommendation)["confidence_percent"] = 85
        return response.model_copy(
            update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
        )


def _collection(tmp_path: Path, *names: str) -> Path:
    """Copy the fixture into a multi-paper collection."""
    collection = tmp_path / "collection"
    for name in names:
        _ = shutil.copytree(_FIXTURE, collection / name)
    return collection


def _config(tmp_path: Path, *, max_context: int | None = None) -> AppConfig:
    """A temp-root configuration with an optional reviewer provider."""
    if max_context is None:
        return AppConfig(data_root=str(tmp_path / "data"))
    return AppConfig(
        data_root=str(tmp_path / "data"),
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env=_KEY_VAR,
                max_context=max_context,
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
        too_long_threshold=0.9,
    )


def _dossier(path: Path) -> dict[str, Any]:
    """Load a published dossier JSON object."""
    payload: object = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return cast(dict[str, Any], payload)


def _event_count(db_path: Path, kind: str) -> int:
    """Count events of one kind in a run database."""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT COUNT(*) FROM events WHERE kind = ?",
            (kind,),
        ).fetchone()
        assert row is not None
        return int(row[0])
    finally:
        connection.close()


def test_too_long_stop_publishes_a_valid_system_record(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    recorder = _RecordingLLM(fixture_llm)
    out = tmp_path / "run"

    result = ReviewService(
        _config(tmp_path, max_context=1000),
        out=out,
        llm=recorder,
        too_long_policy="stop",
    ).start(_FIXTURE)

    assert result.exit_code == 3
    assert result.too_long_policy == "stop"
    paper = result.papers[0]
    assert paper.status == "too_long"
    assert paper.validation_status == "ok"
    assert Role.REVIEWER not in recorder.roles()
    dossier = _dossier(out / "mini_paper" / "dossier.json")
    assert dossier["status"] == "too_long"
    assert dossier["failure_reason"] == "too_long"
    assert dossier["sections_not_assessed"]
    assert dossier["main_claims"] == []
    assert dossier["evidence_check"] == []
    assert dossier["recommendation"] is None
    assert dossier["metadata"]["too_long"]["policy"] == "stop"
    assert dossier["metadata"]["too_long"]["estimate"]["threshold"] == pytest.approx(0.9)
    assert not (out / "mini_paper" / "validation.json").exists()
    index = (out / "index.md").read_text(encoding="utf-8")
    assert "too_long" in index
    markdown = (out / "mini_paper" / "dossier.md").read_text(encoding="utf-8")
    assert "Sections not assessed" in markdown


def test_too_long_summarize_caps_confidence_and_omits_missing_sections(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    recorder = _RecordingLLM(_HighConfidenceLLM(fixture_llm))
    out = tmp_path / "run"

    result = ReviewService(
        _config(tmp_path, max_context=1000),
        out=out,
        llm=recorder,
        too_long_policy="summarize",
    ).start(_FIXTURE)

    assert result.exit_code == 3
    assert result.too_long_policy == "summarize"
    dossier = _dossier(out / "mini_paper" / "dossier.json")
    assert dossier["status"] == "too_long"
    assert dossier["sections_not_assessed"]
    assert dossier["main_claims"] == []
    assert dossier["evidence_check"] == []
    recommendation = dossier["recommendation"]
    assert recommendation is not None
    assert recommendation["confidence"] == "medium"
    assert recommendation["confidence_percent"] == 69
    assert "deterministic extract" in recommendation["rationale"]
    assert "deterministic extract" in dossier["summary"]
    assert dossier["metadata"]["too_long"]["policy"] == "summarize"

    reviewer_requests = [request for role, request in recorder.calls if role is Role.REVIEWER]
    assert len(reviewer_requests) == 1
    prompt = "\n".join(message.content for message in reviewer_requests[0].messages)
    parsed = parse_folder(
        _fixture_files(),
        "mini_paper",
        _FIXTURE,
    )
    missing_text = next(
        span.text
        for span in parsed.spans
        if span.section is not None
        and span.section.strip().lower() == "results"
        and span.table_id is None
        and span.figure_id is None
        and span.kind.value in {"page_span", "section_span"}
    )
    assert missing_text not in prompt


def _fixture_files() -> list[Any]:
    """Return the fixture file records through ingestion."""
    return list(ingest_files(_FIXTURE).papers[0].files)


def test_too_long_extract_skips_captions_from_quarantined_pages() -> None:
    file = "paper.pdf"
    visible_caption = "Figure 1: Visible synthetic result."
    hidden_caption = "Figure 2: HIDDEN-CAPTION-ON-QUARANTINED-PAGE"
    hidden_table_caption = "Table 2: HIDDEN-TABLE-CAPTION-ON-QUARANTINED-PAGE"
    abstract_text = "Abstract\nWe measured the visible synthetic result."
    page_one_text = f"{visible_caption}\n{abstract_text}"
    page_two_text = f"{hidden_caption}\n{hidden_table_caption}"

    def span(
        span_id: str,
        kind: LocatorKind,
        page: int,
        text: str,
        **fields: Any,
    ) -> Span:
        return Span(
            span_id=span_id,
            file=file,
            kind=kind,
            page=page,
            char_start=0,
            char_end=len(text),
            text=text,
            text_hash=text_hash(text),
            **fields,
        )

    abstract_span = span("S1", LocatorKind.SECTION_SPAN, 1, abstract_text, section="Abstract")
    visible_figure_span = span("S2", LocatorKind.FIGURE_CAPTION, 1, visible_caption, figure_id="F1")
    hidden_figure_span = span("S3", LocatorKind.FIGURE_CAPTION, 2, hidden_caption, figure_id="F2")
    visible_cell = span(
        "S4", LocatorKind.TABLE_CELL, 1, "visible cell", table_id="T1", row=2, col=1
    )
    hidden_cell = span(
        "S5",
        LocatorKind.TABLE_CELL,
        2,
        "hidden cell",
        table_id="T2",
        row=2,
        col=1,
    )
    parsed = ParsedDocument(
        paper_id="crafted",
        files=[
            FileRecord(
                path=file,
                name=file,
                sha256="0" * 64,
                label="paper",
                tier=EvidenceTier.PAPER_TABLE,
            )
        ],
        pages=[
            PageText(page=1, text=page_one_text),
            PageText(page=2, text=page_two_text),
        ],
        tables=[
            Table(
                table_id="T1",
                page=1,
                caption="Table 1: Visible synthetic table",
                cell_spans=[visible_cell],
            ),
            Table(
                table_id="T2",
                page=2,
                caption=hidden_table_caption,
                cell_spans=[hidden_cell],
            ),
        ],
        figures=[
            Figure(
                figure_id="F1",
                page=1,
                caption=visible_caption,
                caption_span=visible_figure_span,
                has_caption=True,
            ),
            Figure(
                figure_id="F2",
                page=2,
                caption=hidden_caption,
                caption_span=hidden_figure_span,
                has_caption=True,
            ),
        ],
        spans=[abstract_span, visible_figure_span, hidden_figure_span, visible_cell, hidden_cell],
        parse_quality=[],
        data_documents=[],
        text_docs=[],
        warnings=[],
    )
    visible_spans = [abstract_span, visible_figure_span, visible_cell]

    extract = build_extract(parsed, visible_spans)

    assert any("Table 1" in caption for caption in extract.table_captions)
    assert any(visible_caption in caption for caption in extract.figure_captions)
    assert all("HIDDEN" not in caption for caption in extract.table_captions)
    assert all("HIDDEN" not in caption for caption in extract.figure_captions)

    request = _extract_request(parsed, extract, policy_module, visible_spans)
    prompt = "\n".join(message.content for message in request.messages)

    assert hidden_caption not in prompt
    assert hidden_table_caption not in prompt
    assert visible_caption in prompt
    assert "Table 1: Visible synthetic table" in prompt


def test_too_long_continues_with_other_papers(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "one", "two")

    result = ReviewService(
        _config(tmp_path, max_context=1000),
        out=tmp_path / "run",
        llm=fixture_llm,
        too_long_policy="stop",
    ).start(collection)

    assert result.exit_code == 3
    assert [paper.paper_id for paper in result.papers] == ["one", "two"]
    assert all(paper.status == "too_long" for paper in result.papers)


def test_resume_skips_published_and_retries_failed(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "good", "bad")
    config = _config(tmp_path)
    first = ReviewService(
        config,
        out=tmp_path / "run",
        llm=_FailingLLM(fixture_llm, frozenset({"bad"})),
    ).start(collection)
    assert first.exit_code == 3
    assert {paper.paper_id: paper.status for paper in first.papers}["bad"] == "failed"

    second = ReviewService(config, resume=tmp_path / "run", llm=fixture_llm).start(collection)

    assert second.exit_code == 0
    assert {paper.paper_id: paper.status for paper in second.papers} == {
        "good": "ok",
        "bad": "ok",
    }
    db_path = tmp_path / "data" / "runs" / "run" / "run.sqlite"
    assert _event_count(db_path, "run_started") == 1
    assert _event_count(db_path, "run_resumed") == 1
    assert _event_count(db_path, "paper_published") == 2
    run_log = json.loads((tmp_path / "run" / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["totals"]["papers"] == 2
    assert run_log["totals"]["published"] == 2
    index = (tmp_path / "run" / "index.md").read_text(encoding="utf-8")
    assert index.count("| good |") == 1
    assert index.count("| bad |") == 1


def test_resume_keeps_the_recorded_run_name(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "good", "bad")
    config = _config(tmp_path)
    first = ReviewService(
        config,
        name="baseline",
        out=tmp_path / "run",
        llm=_FailingLLM(fixture_llm, frozenset({"bad"})),
    ).start(collection)
    assert first.name == "baseline"
    assert first.exit_code == 3

    second = ReviewService(
        config,
        name="renamed",
        resume=tmp_path / "run",
        llm=fixture_llm,
    ).start(collection)

    assert second.exit_code == 0
    assert second.name == "baseline"
    assert second.elapsed_ms is not None
    run_log = json.loads((tmp_path / "run" / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["name"] == "baseline"
    index = (tmp_path / "run" / "index.md").read_text(encoding="utf-8")
    assert index.startswith("# Paper index: baseline (run)\n")


def test_resume_rejects_a_missing_run_directory(tmp_path: Path) -> None:
    with pytest.raises(PreflightError) as raised:
        ReviewService(
            _config(tmp_path),
            resume=tmp_path / "absent",
            llm=cast(LLMClient, object()),
        ).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert "does not exist" in raised.value.problem
    assert raised.value.fix


def test_resume_rejects_a_directory_without_a_run_database(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "empty-run"
    out.mkdir()

    with pytest.raises(PreflightError) as raised:
        ReviewService(_config(tmp_path), resume=out, llm=fixture_llm).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert "no run database" in raised.value.problem
    assert "AIVONY_DATA_ROOT" in raised.value.fix


def test_resume_rejects_a_concurrent_writer(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    config = _config(tmp_path)
    _ = ReviewService(config, out=tmp_path / "run", llm=fixture_llm).start(_FIXTURE)
    _ = (tmp_path / "run" / ".aivony.lock").write_text("{}", encoding="utf-8")

    with pytest.raises(PreflightError) as raised:
        ReviewService(config, resume=tmp_path / "run", llm=fixture_llm).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert "locked" in raised.value.problem


def test_budget_request_cap_stops_with_a_resume_command(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    result = ReviewService(
        _config(tmp_path),
        out=tmp_path / "run",
        llm=fixture_llm,
        max_requests=1,
    ).start(_FIXTURE)

    assert result.exit_code == 3
    assert result.stop_reason == "stopped_by_budget"
    assert result.resume_command is not None
    assert "--resume" in result.resume_command
    assert result.papers[0].status == "not_reviewed"
    db_path = tmp_path / "data" / "runs" / "run" / "run.sqlite"
    assert _event_count(db_path, "run_stopped") == 1


def test_deadline_stops_before_the_first_paper(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    config = _config(tmp_path).model_copy(update={"budget": Budget(deadline_seconds=0)})

    result = ReviewService(config, out=tmp_path / "run", llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 3
    assert result.stop_reason == "stopped_by_deadline"
    assert result.resume_command is not None
    assert result.papers[0].status == "not_reviewed"


def test_quota_stop_records_a_resume_command(tmp_path: Path) -> None:
    result = ReviewService(
        _config(tmp_path),
        out=tmp_path / "run",
        llm=_QuotaLLM(),
    ).start(_FIXTURE)

    assert result.exit_code == 3
    assert result.stop_reason == "stopped_by_budget"
    assert result.resume_command is not None
    assert result.papers[0].status == "not_reviewed"


def test_unknown_cost_is_not_assumed_to_fit_a_budget(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    recorder = _RecordingLLM(fixture_llm)

    result = ReviewService(
        _config(tmp_path),
        out=tmp_path / "run",
        llm=recorder,
        budget_usd=0.01,
    ).start(_FIXTURE)

    assert result.exit_code == 3
    assert result.stop_reason == "stopped_by_budget"
    # The fixture records no measured cost; the run must not treat it as zero.
    assert len(recorder.calls) <= 1


@pytest.mark.parametrize("budget_usd", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_budget_is_rejected_before_any_call(
    tmp_path: Path,
    budget_usd: float,
) -> None:
    with pytest.raises(PreflightError) as raised:
        ReviewService(
            _config(tmp_path),
            llm=cast(LLMClient, object()),
            budget_usd=budget_usd,
        ).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert "finite" in raised.value.problem


def test_limiter_waits_for_rpm_and_refuses_exhausted_rpd(tmp_path: Path) -> None:
    now = [1000.0]
    sleeps: list[float] = []
    limiter = RateLimiter(
        tmp_path,
        clock=lambda: now[0],
        sleep=sleeps.append,
        today=lambda: date(2026, 12, 9),
        jitter=lambda _: 0.0,
        max_wait_seconds=120.0,
    )
    provider = ProviderConfig(
        id="stub",
        base_url="https://stub.example/v1",
        api_key_env=_KEY_VAR,
        rpm=1,
        rpd=2,
    )

    limiter.acquire(provider, "model", wait=True)
    limiter.acquire(provider, "model", wait=True)
    assert sleeps and sleeps[0] > 0

    with pytest.raises(QuotaExceeded) as raised:
        limiter.acquire(provider, "model", wait=False)
    assert raised.value.scope == "rpd"
    assert raised.value.retry_after == pytest.approx(86_400.0)

    restarted = RateLimiter(
        tmp_path,
        clock=lambda: now[0],
        today=lambda: date(2026, 12, 9),
    )
    assert restarted.remaining(provider, "model").rpd == 0


def test_limiter_honors_retry_after(tmp_path: Path) -> None:
    now = [10.0]
    sleeps: list[float] = []
    limiter = RateLimiter(
        tmp_path,
        clock=lambda: now[0],
        sleep=sleeps.append,
        today=lambda: date(2026, 12, 9),
        jitter=lambda _: 0.0,
    )
    provider = ProviderConfig(
        id="stub",
        base_url="https://stub.example/v1",
        api_key_env=_KEY_VAR,
        rpm=100,
    )

    limiter.note_retry_after(provider, "model", 2.0)
    with pytest.raises(QuotaExceeded) as raised:
        limiter.acquire(provider, "model", wait=False)
    assert raised.value.scope == "retry_after"
    limiter.acquire(provider, "model", wait=True)
    assert sleeps == [pytest.approx(2.0)]


def test_gateway_honors_retry_after_and_retries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "sk-retry-secret")
    limiter = RateLimiter(
        tmp_path,
        sleep=lambda _: None,
        jitter=lambda _: 0.0,
        max_wait_seconds=1.0,
    )
    provider = ProviderConfig(
        id="stub",
        base_url="https://stub.example/v1",
        api_key_env=_KEY_VAR,
        rpm=100,
    )
    config = AppConfig(
        data_root=str(tmp_path),
        providers=[provider],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(
                429,
                headers={"retry-after": "0"},
                json={"error": {"message": "slow down", "type": "rate_limit_error"}},
            )
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-retry",
                "object": "chat.completion",
                "created": 0,
                "model": "stub-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": '{"summary": "ok"}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
            },
        )

    calls: list[LLMCall] = []
    request = LLMRequest(
        messages=[],
        response_schema={"type": "object"},
        max_output_tokens=16,
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            config,
            call_sink=calls.append,
            http_client=http_client,
            limiter=limiter,
            cache=ResponseCache(tmp_path / "cache"),
        )
        response = client.complete(Role.REVIEWER, request)

    assert attempts["count"] == 2
    assert response.call.retry_count == 1
    assert [call.error_class for call in calls] == ["rate_limit", None]


def test_gateway_caps_rate_limit_retries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "sk-retry-secret")

    def no_sleep(seconds: float) -> None:
        """Skip the real backoff in the offline retry test."""
        del seconds

    monkeypatch.setattr("aivony.llm.gateway.time.sleep", no_sleep)
    config = AppConfig(
        data_root=str(tmp_path),
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env=_KEY_VAR,
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        attempts["count"] += 1
        return httpx.Response(
            429,
            headers={"retry-after": "0"},
            json={"error": {"message": "still slow", "type": "rate_limit_error"}},
        )

    calls: list[LLMCall] = []
    request = LLMRequest(
        messages=[],
        response_schema={"type": "object"},
        max_output_tokens=16,
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            config,
            call_sink=calls.append,
            http_client=http_client,
            cache=ResponseCache(tmp_path / "cache"),
        )
        with pytest.raises(LLMError) as raised:
            client.complete(Role.REVIEWER, request)

    assert attempts["count"] == 3
    assert raised.value.failure_class == "rate_limit"
    assert [call.error_class for call in calls] == ["rate_limit", "rate_limit", "rate_limit"]


def test_plan_and_doctor_report_remaining_quota(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(_KEY_VAR, raising=False)
    provider = ProviderConfig(
        id="stub",
        base_url="https://stub.example/v1",
        api_key_env=_KEY_VAR,
        rpd=1,
    )
    config = AppConfig(
        data_root=str(tmp_path / "data"),
        providers=[provider],
        roles={
            role: RoleConfig(provider_id="stub", model="stub-model")
            for role in (Role.EXTRACTOR, Role.CLASSIFIER, Role.REVIEWER)
        },
    )
    limiter = RateLimiter(tmp_path / "data", today=lambda: datetime.now(UTC).date())
    limiter.acquire(provider, "stub-model")

    report: PlanReport = plan(_FIXTURE, None, config)
    assert any("daily requests" in warning for warning in report.warnings)

    doctor_report = doctor(config, tmp_path / "out", no_probe=True)
    quota = next(check for check in doctor_report.checks if check.name == "quota")
    assert quota.ok is False
    assert "exhausted" in quota.detail


def test_doctor_mock_does_not_enforce_quota(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(tmp_path / "missing.json"))

    report = doctor(_config(tmp_path), tmp_path / "out", mock=True, no_probe=True)

    quota = next(check for check in report.checks if check.name == "quota")
    assert quota.ok is True
