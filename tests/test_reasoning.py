"""Reasoning recorder: per-paper artifacts, bounds, resume, and wiring."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import aivony.service.reasoning as reasoning_module
from aivony.llm import MockLLMClient, load_mock_responses
from aivony.service import ReasoningRecorder, ReviewService
from aivony.types import (
    MAX_REASONING_CHARS_PER_ARTIFACT,
    MAX_REASONING_CHARS_PER_CALL,
    AppConfig,
    LLMCall,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    ReasoningArtifact,
    ReasoningProgress,
    Role,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_MOCK_RESPONSES = _REPO_ROOT / "tests" / "fixtures" / "mock_responses.json"
_MINI_PAPER = _REPO_ROOT / "examples" / "mini_paper"
_EXPECTED_DOSSIER = _REPO_ROOT / "examples" / "expected_out" / "mini_paper" / "dossier.json"


class _FakeClient:
    """Return queued responses and keep the requests it received."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses: list[LLMResponse] = list(responses)
        self.requests: list[LLMRequest] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Return the next queued response."""
        self.requests.append(request)
        return self._responses.pop(0)


def _request(*, paper_id: str | None = None) -> LLMRequest:
    return LLMRequest(
        messages=[LLMMessage(role="user", content="prompt")],
        run_id="20261209-120000",
        paper_id=paper_id,
    )


def _response(
    *,
    call_id: str = "call-1",
    reasoning: str = "razonamiento",
    reasoning_tokens: int = 7,
    paper_id: str | None = None,
    configured_model: str | None = "deepseek-v4.1-flash",
    provider_model_version: str = "deepseek-v4.1-flash-20261209",
    created_at: str = "2026-12-09T12:00:01+00:00",
) -> LLMResponse:
    call = LLMCall(
        call_id=call_id,
        run_id="20261209-120000",
        paper_id=paper_id,
        role=Role.REVIEWER,
        provider_id="opencode",
        configured_model=configured_model,
        provider_model_version=provider_model_version,
        prompt_hash=f"hash-{call_id}",
        reasoning_tokens=reasoning_tokens,
        created_at=created_at,
    )
    return LLMResponse(
        text="ok",
        reasoning=reasoning,
        reasoning_tokens=reasoning_tokens,
        provider_model_version=provider_model_version,
        latency_ms=0,
        call=call,
    )


def _load(path: Path) -> ReasoningArtifact:
    return ReasoningArtifact.model_validate_json(path.read_text(encoding="utf-8"))


def test_paper_scope_writes_schema_artifact(tmp_path: Path) -> None:
    out = tmp_path / "run"
    response = _response(
        reasoning="traza del revisor",
        paper_id="01_Meigs_2008_Type_2_Diabetes",
    )
    recorder = ReasoningRecorder(
        _FakeClient([response]),
        out,
        "20261209-120000",
    )

    result = recorder.complete(
        Role.REVIEWER,
        _request(paper_id="01_Meigs_2008_Type_2_Diabetes"),
    )

    assert result is response
    path = out / ".reasoning" / "papers" / "01_Meigs_2008_Type_2_Diabetes.json"
    assert path.is_file()
    raw: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    assert raw["schema_version"] == "1.0"
    assert raw["run_id"] == "20261209-120000"
    assert raw["paper_id"] == "01_Meigs_2008_Type_2_Diabetes"
    assert raw["truncated"] is False
    artifact = _load(path)
    assert artifact.paper_id == "01_Meigs_2008_Type_2_Diabetes"
    assert len(artifact.calls) == 1
    call = artifact.calls[0]
    assert call.call_id == "call-1"
    assert call.role == "reviewer"
    assert call.provider_id == "opencode"
    assert call.model == "deepseek-v4.1-flash-20261209"
    assert call.created_at == "2026-12-09T12:00:01+00:00"
    assert call.reasoning == "traza del revisor"
    assert call.reasoning_tokens == 7
    assert call.truncated is False


def test_recorded_call_is_reported_live(tmp_path: Path) -> None:
    out = tmp_path / "run"
    events: list[ReasoningProgress] = []
    response = _response(reasoning="traza viva", paper_id="paper-1")
    recorder = ReasoningRecorder(
        _FakeClient([response]),
        out,
        "run-1",
        on_reasoning=events.append,
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    assert len(events) == 1
    event = events[0]
    assert event.kind == "reasoning"
    assert event.run_id == "run-1"
    assert event.paper_id == "paper-1"
    assert event.call == _load(out / ".reasoning" / "papers" / "paper-1.json").calls[0]
    assert event.call.reasoning == "traza viva"


def test_run_scope_reports_no_paper(tmp_path: Path) -> None:
    out = tmp_path / "run"
    events: list[ReasoningProgress] = []
    recorder = ReasoningRecorder(
        _FakeClient([_response(reasoning="resumen")]),
        out,
        "run-1",
        on_reasoning=events.append,
    )
    recorder.begin_run_scope()

    _ = recorder.complete(Role.SUMMARIZER, _request())

    assert len(events) == 1
    assert events[0].paper_id is None
    assert events[0].call.call_id == "call-1"


def test_failing_sink_leaves_run_and_artifact_untouched(tmp_path: Path) -> None:
    out = tmp_path / "run"
    response = _response()
    seen: list[ReasoningProgress] = []

    def fail(event: ReasoningProgress) -> None:
        seen.append(event)
        raise RuntimeError("listener down")

    recorder = ReasoningRecorder(
        _FakeClient([response]),
        out,
        "run-1",
        on_reasoning=fail,
    )

    result = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    assert result is response
    assert len(seen) == 1
    artifact = _load(out / ".reasoning" / "papers" / "paper-1.json")
    assert [call.call_id for call in artifact.calls] == ["call-1"]


def test_unrecorded_calls_emit_no_event(tmp_path: Path) -> None:
    out = tmp_path / "run"
    events: list[ReasoningProgress] = []
    recorder = ReasoningRecorder(
        _FakeClient(
            [
                _response(call_id="empty", reasoning="  \n\t "),
                _response(call_id="dup", reasoning="primera"),
                _response(call_id="dup", reasoning="repetida"),
                _response(call_id="unsafe", reasoning="fuera"),
            ]
        ),
        out,
        "run-1",
        on_reasoning=events.append,
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))
    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))
    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))
    _ = recorder.complete(Role.REVIEWER, _request(paper_id="../escape"))

    assert [event.call.call_id for event in events] == ["dup"]
    assert not (tmp_path / "escape.json").exists()


def test_paper_scope_falls_back_to_current_paper(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(_FakeClient([_response()]), out, "20261209-120000")
    recorder.begin_paper("paper-1")

    _ = recorder.complete(Role.REVIEWER, _request())

    path = out / ".reasoning" / "papers" / "paper-1.json"
    assert path.is_file()
    assert _load(path).paper_id == "paper-1"


def test_run_scope_writes_collection_artifact(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(_FakeClient([_response(reasoning="resumen")]), out, "run-1")
    recorder.begin_run_scope()

    _ = recorder.complete(Role.SUMMARIZER, _request())

    path = out / ".reasoning" / "collection.json"
    assert path.is_file()
    artifact = _load(path)
    assert artifact.paper_id is None
    assert len(artifact.calls) == 1
    assert artifact.calls[0].reasoning == "resumen"


def test_empty_reasoning_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(
        _FakeClient([_response(reasoning="  \n\t ")]),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    assert not (out / ".reasoning" / "papers" / "paper-1.json").exists()


def test_oversized_whitespace_reasoning_writes_nothing(tmp_path: Path) -> None:
    out = tmp_path / "run"
    # Checking the bound text would turn this trace into 64k spaces plus a
    # marker; the original text must be rejected before truncation.
    recorder = ReasoningRecorder(
        _FakeClient([_response(reasoning=" " * 100_000)]),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    assert not (out / ".reasoning").exists()
    assert list(tmp_path.rglob("*.json")) == []


def test_existing_reasoning_paper_directory_is_untouched(tmp_path: Path) -> None:
    out = tmp_path / "run"
    # A paper whose identifier is ``reasoning`` owns this directory; the
    # recorder must not write its artifacts next to the paper's own files.
    paper_dir = out / "reasoning"
    paper_dir.mkdir(parents=True)
    dossier = paper_dir / "dossier.json"
    _ = dossier.write_text('{"paper": "reasoning"}', encoding="utf-8")
    recorder = ReasoningRecorder(_FakeClient([_response()]), out, "run-1")

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    assert dossier.read_text(encoding="utf-8") == '{"paper": "reasoning"}'
    assert sorted(path.name for path in paper_dir.iterdir()) == ["dossier.json"]
    assert (out / ".reasoning" / "papers" / "paper-1.json").is_file()


def test_collection_paper_and_run_scope_do_not_collide(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(
        _FakeClient(
            [
                _response(call_id="paper-call", reasoning="traza del paper"),
                _response(call_id="run-call", reasoning="traza del run"),
            ]
        ),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="collection"))
    recorder.begin_run_scope()
    _ = recorder.complete(Role.SUMMARIZER, _request())

    paper_path = out / ".reasoning" / "papers" / "collection.json"
    run_path = out / ".reasoning" / "collection.json"
    assert paper_path.is_file()
    assert run_path.is_file()
    assert [call.call_id for call in _load(paper_path).calls] == ["paper-call"]
    assert [call.call_id for call in _load(run_path).calls] == ["run-call"]


def test_paper_named_reasoning_stays_under_papers_directory(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(_FakeClient([_response()]), out, "run-1")

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="reasoning"))

    assert (out / ".reasoning" / "papers" / "reasoning.json").is_file()
    assert not (out / "reasoning").exists()


@pytest.mark.parametrize("scope", ["", "a/b", "a\\b", ".", "..", ".reasoning", "../escape"])
def test_unsafe_paper_scope_is_skipped(tmp_path: Path, scope: str) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(_FakeClient([_response()]), out, "run-1")

    result = recorder.complete(Role.REVIEWER, _request(paper_id=scope))

    assert result.text == "ok"
    assert not (out.parent / "escape.json").exists()
    assert list(tmp_path.rglob("*.json")) == []
    assert not (out / ".reasoning").exists()


def test_resume_preserves_previous_calls(tmp_path: Path) -> None:
    out = tmp_path / "run"
    first = ReasoningRecorder(
        _FakeClient([_response(call_id="call-1", reasoning="primera")]),
        out,
        "run-1",
    )
    _ = first.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    second = ReasoningRecorder(
        _FakeClient([_response(call_id="call-2", reasoning="segunda")]),
        out,
        "run-1",
    )
    _ = second.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    artifact = _load(out / ".reasoning" / "papers" / "paper-1.json")
    assert [call.call_id for call in artifact.calls] == ["call-1", "call-2"]
    assert [call.reasoning for call in artifact.calls] == ["primera", "segunda"]


def test_pre_truncated_call_is_kept_and_flagged(tmp_path: Path) -> None:
    out = tmp_path / "run"
    # A gateway-bounded trace reaches the service already at the per-call cap;
    # truncating it again must be idempotent and keep the gateway's flag.
    reasoning = "x" * MAX_REASONING_CHARS_PER_CALL + "\n[reasoning truncated]"
    recorder = ReasoningRecorder(
        _FakeClient([_response(reasoning=reasoning)]),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    call = _load(out / ".reasoning" / "papers" / "paper-1.json").calls[0]
    assert call.truncated is True
    assert call.reasoning == reasoning


def test_oversized_injected_reasoning_is_bounded_per_call(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(
        _FakeClient([_response(reasoning="x" * 100_000)]),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    call = _load(out / ".reasoning" / "papers" / "paper-1.json").calls[0]
    assert call.truncated is True
    assert call.reasoning == "x" * MAX_REASONING_CHARS_PER_CALL + "\n[reasoning truncated]"
    assert len(call.reasoning) == MAX_REASONING_CHARS_PER_CALL + len("\n[reasoning truncated]")


def test_artifact_cap_drops_the_over_limit_call(tmp_path: Path) -> None:
    out = tmp_path / "run"
    # Each call fits the per-call cap, so filling the artifact needs several of
    # them: the first call past the full chunks trips the artifact cap.
    chunk = "x" * MAX_REASONING_CHARS_PER_CALL
    fitted = MAX_REASONING_CHARS_PER_ARTIFACT // MAX_REASONING_CHARS_PER_CALL
    responses = [_response(call_id=f"call-{index}", reasoning=chunk) for index in range(fitted + 1)]
    responses.append(_response(call_id="call-late", reasoning="tercera"))
    recorder = ReasoningRecorder(_FakeClient(responses), out, "run-1")

    for _ in range(len(responses)):
        _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    artifact = _load(out / ".reasoning" / "papers" / "paper-1.json")
    assert artifact.truncated is True
    assert len(artifact.calls) == fitted
    assert artifact.calls[-1].call_id == f"call-{fitted - 1}"


def test_write_failure_is_ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "run"
    response = _response()
    recorder = ReasoningRecorder(_FakeClient([response]), out, "run-1")

    def fail_replace(source: str | Path, destination: str | Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(reasoning_module.os, "replace", fail_replace)

    result = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    assert result is response
    assert not (out / ".reasoning" / "papers" / "paper-1.json").exists()
    assert list((out / ".reasoning" / "papers").glob("*.tmp")) == []


def test_corrupt_artifact_is_replaced(tmp_path: Path) -> None:
    out = tmp_path / "run"
    path = out / ".reasoning" / "papers" / "paper-1.json"
    path.parent.mkdir(parents=True)
    _ = path.write_text("{not json", encoding="utf-8")
    recorder = ReasoningRecorder(_FakeClient([_response()]), out, "run-1")

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    artifact = _load(path)
    assert len(artifact.calls) == 1
    assert artifact.paper_id == "paper-1"


def test_service_writes_paper_reasoning_and_dossier(tmp_path: Path) -> None:
    responses = load_mock_responses(_MOCK_RESPONSES)
    client = MockLLMClient(
        responses,
        reasoning={key: "razonamiento sintético" for key in responses},
    )
    out = tmp_path / "run"

    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        mock=True,
        out=out,
        llm=client,
    ).start(_MINI_PAPER)

    assert result.exit_code == 0, result.errors
    assert result.errors == []
    paper = result.papers[0]
    assert paper.paper_id == "mini_paper"
    assert paper.validation_status == "ok"
    assert Path(paper.dossier_paths["json"]).read_bytes() == _EXPECTED_DOSSIER.read_bytes()
    assert Path(paper.dossier_paths["markdown"]).is_file()

    path = out / ".reasoning" / "papers" / "mini_paper.json"
    assert path.is_file()
    artifact = _load(path)
    assert artifact.run_id == result.run_id
    assert artifact.paper_id == "mini_paper"
    assert len(artifact.calls) == 3
    assert {call.role for call in artifact.calls} == {"extractor", "classifier", "reviewer"}
    assert all(call.reasoning == "razonamiento sintético" for call in artifact.calls)


def test_service_streams_reasoning_while_publishing(tmp_path: Path) -> None:
    responses = load_mock_responses(_MOCK_RESPONSES)
    client = MockLLMClient(
        responses,
        reasoning={key: "razonamiento sintético" for key in responses},
    )
    out = tmp_path / "run"
    events: list[ReasoningProgress] = []

    result = ReviewService(
        AppConfig(data_root=str(tmp_path / "data")),
        mock=True,
        out=out,
        llm=client,
    ).start(_MINI_PAPER, progress=events.append)

    assert result.exit_code == 0, result.errors
    assert result.papers[0].validation_status == "ok"
    assert Path(result.papers[0].dossier_paths["json"]).is_file()
    paper_events = [event for event in events if event.paper_id is not None]
    assert paper_events
    assert all(event.run_id == result.run_id for event in events)
    artifact = _load(out / ".reasoning" / "papers" / "mini_paper.json")
    assert [event.call for event in paper_events] == artifact.calls
