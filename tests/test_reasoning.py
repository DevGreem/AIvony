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
    AppConfig,
    LLMCall,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    ReasoningArtifact,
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
    path = out / "reasoning" / "01_Meigs_2008_Type_2_Diabetes.json"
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


def test_paper_scope_falls_back_to_current_paper(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(_FakeClient([_response()]), out, "20261209-120000")
    recorder.begin_paper("paper-1")

    _ = recorder.complete(Role.REVIEWER, _request())

    path = out / "reasoning" / "paper-1.json"
    assert path.is_file()
    assert _load(path).paper_id == "paper-1"


def test_run_scope_writes_collection_artifact(tmp_path: Path) -> None:
    out = tmp_path / "run"
    recorder = ReasoningRecorder(_FakeClient([_response(reasoning="resumen")]), out, "run-1")
    recorder.begin_run_scope()

    _ = recorder.complete(Role.SUMMARIZER, _request())

    path = out / "reasoning" / "collection.json"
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

    assert not (out / "reasoning" / "paper-1.json").exists()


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

    artifact = _load(out / "reasoning" / "paper-1.json")
    assert [call.call_id for call in artifact.calls] == ["call-1", "call-2"]
    assert [call.reasoning for call in artifact.calls] == ["primera", "segunda"]


def test_pre_truncated_call_is_kept_and_flagged(tmp_path: Path) -> None:
    out = tmp_path / "run"
    reasoning = "x" * 100 + "\n[reasoning truncated]"
    recorder = ReasoningRecorder(
        _FakeClient([_response(reasoning=reasoning)]),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    call = _load(out / "reasoning" / "paper-1.json").calls[0]
    assert call.truncated is True
    assert call.reasoning == reasoning


def test_artifact_cap_drops_the_over_limit_call(tmp_path: Path) -> None:
    out = tmp_path / "run"
    chunk = "x" * (MAX_REASONING_CHARS_PER_ARTIFACT // 2 + 1)
    recorder = ReasoningRecorder(
        _FakeClient(
            [
                _response(call_id="call-1", reasoning=chunk),
                _response(call_id="call-2", reasoning=chunk),
                _response(call_id="call-3", reasoning="tercera"),
            ]
        ),
        out,
        "run-1",
    )

    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))
    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))
    _ = recorder.complete(Role.REVIEWER, _request(paper_id="paper-1"))

    artifact = _load(out / "reasoning" / "paper-1.json")
    assert artifact.truncated is True
    assert [call.call_id for call in artifact.calls] == ["call-1"]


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
    assert not (out / "reasoning" / "paper-1.json").exists()
    assert list((out / "reasoning").glob("*.tmp")) == []


def test_corrupt_artifact_is_replaced(tmp_path: Path) -> None:
    out = tmp_path / "run"
    path = out / "reasoning" / "paper-1.json"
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

    path = out / "reasoning" / "mini_paper.json"
    assert path.is_file()
    artifact = _load(path)
    assert artifact.run_id == result.run_id
    assert artifact.paper_id == "mini_paper"
    assert len(artifact.calls) == 3
    assert {call.role for call in artifact.calls} == {"extractor", "classifier", "reviewer"}
    assert all(call.reasoning == "razonamiento sintético" for call in artifact.calls)
