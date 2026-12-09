"""Tests for the deterministic offline mock and the ``--mock`` selection path."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import NoReturn

import httpx
import pytest

import aivony.llm.gateway as gateway_module
import aivony.llm.providers as providers_module
from aivony.llm import make_client
from aivony.llm.gateway import LLMError, OpenAICompatibleClient, prompt_hash
from aivony.llm.mock import MockLLMClient, load_mock_responses
from aivony.types import (
    AppConfig,
    LLMCall,
    LLMMessage,
    LLMRequest,
    ProviderConfig,
    Role,
    RoleConfig,
)


def _request() -> LLMRequest:
    return LLMRequest(
        messages=[LLMMessage(role="user", content="Extract claims from <<<PAPER_DATA>>>.")],
        response_schema={"type": "object"},
        max_output_tokens=64,
        run_id="run-1",
        paper_id="paper-1",
    )


def _config() -> AppConfig:
    return AppConfig(
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env="TEST_UNUSED_KEY",
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )


def test_mock_hit_returns_recorded_data_without_tokens() -> None:
    request = _request()
    recorded: dict[str, object] = {"summary": "ok", "claims": [{"text": "x"}]}
    responses = {prompt_hash(request, "mock"): recorded}
    calls: list[LLMCall] = []
    client = MockLLMClient(responses, call_sink=calls.append)

    response = client.complete(Role.EXTRACTOR, request)

    assert response.data == recorded
    assert json.loads(response.text) == recorded
    assert response.prompt_tokens == 0
    assert response.cached_tokens == 0
    assert response.output_tokens == 0
    assert response.reasoning_tokens == 0
    assert response.finish_reason == "mock"
    assert response.provider_model_version == "mock"
    assert response.latency_ms == 0
    assert response.call.provider_id == "mock"
    assert response.call.configured_model == "mock"
    assert response.call.prompt_hash == prompt_hash(request, "mock")
    assert response.call.error_class is None
    assert calls == [response.call]


def test_mock_reasoning_map_is_keyed_by_prompt_hash() -> None:
    request = _request()
    recorded: dict[str, object] = {"summary": "ok"}
    hash_value = prompt_hash(request, "mock")
    client = MockLLMClient(
        {hash_value: recorded},
        reasoning={hash_value: "because the fixture says so"},
    )

    response = client.complete(Role.REVIEWER, request)

    assert response.data == recorded
    assert response.reasoning == "because the fixture says so"
    assert response.call.prompt_hash == hash_value
    assert "because the fixture" not in repr(response.call)


def test_mock_without_a_reasoning_map_returns_empty() -> None:
    request = _request()
    hash_value = prompt_hash(request, "mock")
    client = MockLLMClient(
        {hash_value: {"ok": True}},
        reasoning={"a" * 64: "a different prompt"},
    )

    response = client.complete(Role.REVIEWER, request)

    assert response.reasoning == ""


def test_mock_returns_a_defensive_copy_on_each_hit() -> None:
    request = _request()
    recorded: dict[str, object] = {"summary": "ok"}
    client = MockLLMClient({prompt_hash(request, "mock"): recorded})

    first = client.complete(Role.REVIEWER, request)
    assert first.data is not None
    first.data["summary"] = "mutated"

    second = client.complete(Role.REVIEWER, request)

    assert second.data == recorded


def test_strict_miss_fails_with_the_prompt_hash() -> None:
    request = _request()
    expected_hash = prompt_hash(request, "mock")
    calls: list[LLMCall] = []
    client = MockLLMClient({}, call_sink=calls.append)

    with pytest.raises(LLMError) as excinfo:
        client.complete(Role.REVIEWER, request)

    error = excinfo.value
    assert error.failure_class == "unrecorded_prompt"
    assert error.prompt_hash == expected_hash
    assert expected_hash in str(error)
    assert len(calls) == 1
    assert calls[0].error_class == "unrecorded_prompt"


def test_non_strict_miss_returns_an_empty_response() -> None:
    request = _request()
    client = MockLLMClient({}, strict=False)

    response = client.complete(Role.REVIEWER, request)

    assert response.text == ""
    assert response.data is None
    assert response.finish_reason == "mock_miss"


def test_mock_makes_no_network_call(monkeypatch: pytest.MonkeyPatch) -> None:
    request = _request()
    recorded: dict[str, object] = {"ok": True}
    client = MockLLMClient({prompt_hash(request, "mock"): recorded})

    def fail_socket(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("network access attempted")

    def fail_send(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket, "socket", fail_socket)
    monkeypatch.setattr(socket, "create_connection", fail_socket)
    monkeypatch.setattr(httpx.Client, "send", fail_send)

    response = client.complete(Role.REVIEWER, request)

    assert response.data == recorded


def test_load_mock_responses_reads_a_hash_mapping(tmp_path: Path) -> None:
    path = tmp_path / "mock_responses.json"
    recorded: dict[str, object] = {"summary": "ok"}
    path.write_text(json.dumps({"a" * 64: recorded}), encoding="utf-8")

    responses = load_mock_responses(path)

    assert responses["a" * 64] == recorded


def test_load_mock_responses_rejects_non_object_entries(tmp_path: Path) -> None:
    path = tmp_path / "mock_responses.json"
    path.write_text(json.dumps({"a" * 64: ["not", "an", "object"]}), encoding="utf-8")

    with pytest.raises(TypeError, match="must be a JSON object"):
        load_mock_responses(path)


def test_load_mock_responses_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(OSError, match="cannot read mock responses"):
        load_mock_responses(tmp_path / "absent.json")


def test_make_client_mock_does_not_read_a_provider_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request()
    recorded: dict[str, object] = {"ok": True}
    responses_path = tmp_path / "mock_responses.json"
    responses_path.write_text(
        json.dumps({prompt_hash(request, "mock"): recorded}),
        encoding="utf-8",
    )
    monkeypatch.delenv("TEST_UNUSED_KEY", raising=False)

    def fail_resolve(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("provider key resolution must not run in mock mode")

    def fail_openai(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("the real client must not be constructed in mock mode")

    monkeypatch.setattr(gateway_module, "resolve_provider", fail_resolve)
    monkeypatch.setattr(providers_module, "resolve_provider", fail_resolve)
    monkeypatch.setattr(gateway_module, "OpenAI", fail_openai)

    client = make_client(_config(), mock=True, responses_path=responses_path)

    assert isinstance(client, MockLLMClient)
    response = client.complete(Role.REVIEWER, request)
    assert response.data == recorded


def test_make_client_real_returns_the_openai_compatible_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TEST_UNUSED_KEY", raising=False)

    client = make_client(_config(), mock=False)

    assert isinstance(client, OpenAICompatibleClient)


def test_make_client_mock_uses_the_environment_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = _request()
    recorded: dict[str, object] = {"ok": True}
    responses_path = tmp_path / "mock_responses.json"
    responses_path.write_text(
        json.dumps({prompt_hash(request, "mock"): recorded}),
        encoding="utf-8",
    )
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(responses_path))

    client = make_client(_config(), mock=True)

    assert isinstance(client, MockLLMClient)
    assert client.complete(Role.REVIEWER, request).data == recorded
