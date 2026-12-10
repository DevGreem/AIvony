"""Contract tests for strict JSON-schema output and its one-shot fallback."""

from __future__ import annotations

import copy
import json
from typing import Any, cast

import httpx
import pytest
from pydantic import ValidationError

from aivony.llm.gateway import (
    FAILURE_HTTP,
    FAILURE_STRICT_SCHEMA,
    LLMError,
    OpenAICompatibleClient,
    prompt_hash,
)
from aivony.review import ReviewError
from aivony.review.reviewer import _decode  # pyright: ignore[reportPrivateUsage]
from aivony.review.schema import ReviewResponse, review_response_schema
from aivony.types import (
    AppConfig,
    LLMCall,
    LLMMessage,
    LLMRequest,
    ProviderConfig,
    Role,
    RoleConfig,
)

TEST_KEY = "sk-strict-secret"
PROMPT_BODY = "strict prompt body"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}


def _config(*, supports_json_schema: bool) -> AppConfig:
    return AppConfig(
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env="TEST_STRICT_KEY",
                supports_json=True,
                supports_json_schema=supports_json_schema,
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )


def _request(*, response_schema: dict[str, Any] | None = None) -> LLMRequest:
    return LLMRequest(
        messages=[
            LLMMessage(role="system", content="Be strict."),
            LLMMessage(role="user", content=PROMPT_BODY),
        ],
        response_schema=response_schema,
        max_output_tokens=128,
        run_id="run-1",
        paper_id="paper-1",
    )


def _completion_payload(content: str) -> dict[str, object]:
    return {
        "id": "chatcmpl-strict",
        "object": "chat.completion",
        "created": 0,
        "model": "stub-model-2026-01-01",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }


def _review_payload(confidence_percent: object) -> dict[str, object]:
    return {
        "summary": "ok",
        "data_code_plan": {},
        "recommendation": {
            "decision": "Major revision",
            "confidence_percent": confidence_percent,
            "rationale": "a main claim is contradicted",
            "basis_refs": ["C1"],
        },
    }


def _request_body(request: httpx.Request) -> dict[str, object]:
    decoded: object = json.loads(request.content.decode("utf-8"))
    assert isinstance(decoded, dict)
    return cast(dict[str, object], decoded)


def _format_type(body: dict[str, object]) -> object:
    response_format = body.get("response_format")
    if not isinstance(response_format, dict):
        return None
    return cast(dict[str, object], response_format).get("type")


def _error_response(
    status: int,
    message: str,
    code: str,
    *,
    param: str | None = "response_format",
) -> httpx.Response:
    return httpx.Response(
        status,
        json={
            "error": {
                "message": message,
                "type": "invalid_request_error",
                "param": param,
                "code": code,
            }
        },
    )


def test_strict_capable_provider_sends_the_generated_schema(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    calls: list[LLMCall] = []
    bodies: list[dict[str, object]] = []
    schema = review_response_schema()
    original = copy.deepcopy(schema)
    request = _request(response_schema=schema)
    hash_before = prompt_hash(request, "stub-model", strict_schema=True)

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(_request_body(request))
        return httpx.Response(200, json=_completion_payload('{"summary": "ok"}'))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=True),
            call_sink=calls.append,
            http_client=http_client,
        )
        response = client.complete(Role.REVIEWER, request)

    assert len(bodies) == 1
    assert bodies[0]["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "aivony_review_response",
            "schema": original,
            "strict": True,
        },
    }
    # The same schema object feeds the prompt hash and the request; neither the
    # strict assembly nor the call may mutate it.
    assert request.response_schema == original
    assert prompt_hash(request, "stub-model", strict_schema=True) == hash_before
    assert hash_before != prompt_hash(request, "stub-model")

    assert response.data == {"summary": "ok"}
    assert len(calls) == 1
    assert calls[0].retry_count == 0
    assert calls[0].prompt_hash == hash_before


def test_json_object_provider_keeps_the_current_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    calls: list[LLMCall] = []
    bodies: list[dict[str, object]] = []
    request = _request(response_schema=SCHEMA)

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(_request_body(request))
        return httpx.Response(200, json=_completion_payload('{"summary": "ok"}'))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=False),
            call_sink=calls.append,
            http_client=http_client,
        )
        response = client.complete(Role.REVIEWER, request)

    assert len(bodies) == 1
    assert bodies[0]["response_format"] == {"type": "json_object"}
    assert "json_schema" not in json.dumps(bodies[0]["response_format"])
    assert response.data == {"summary": "ok"}
    assert calls[0].retry_count == 0
    assert calls[0].prompt_hash == prompt_hash(request, "stub-model")


def test_no_schema_omits_response_format_even_when_strict_capable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    bodies: list[dict[str, object]] = []
    request = _request()

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(_request_body(request))
        return httpx.Response(200, json=_completion_payload("plain answer"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=True),
            http_client=http_client,
        )
        response = client.complete(Role.REVIEWER, request)

    assert len(bodies) == 1
    assert "response_format" not in bodies[0]
    assert response.text == "plain answer"
    assert response.data is None


def test_unsupported_format_400_falls_back_once_and_is_recorded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    calls: list[LLMCall] = []
    bodies: list[dict[str, object]] = []
    request = _request(response_schema=SCHEMA)

    def handler(request: httpx.Request) -> httpx.Response:
        body = _request_body(request)
        bodies.append(body)
        if _format_type(body) == "json_schema":
            return _error_response(
                400,
                "response_format json_schema is not supported for this model",
                "unsupported_parameter",
            )
        return httpx.Response(200, json=_completion_payload('{"summary": "ok"}'))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=True),
            call_sink=calls.append,
            http_client=http_client,
        )
        response = client.complete(Role.REVIEWER, request)

    assert len(bodies) == 2
    assert _format_type(bodies[0]) == "json_schema"
    assert bodies[1]["response_format"] == {"type": "json_object"}
    assert response.data == {"summary": "ok"}

    assert len(calls) == 2
    rejected, retried = calls
    assert rejected.role is Role.REVIEWER
    assert rejected.provider_id == "stub"
    assert rejected.error_class == FAILURE_STRICT_SCHEMA
    assert rejected.http_status == 400
    assert rejected.retry_count == 0
    assert retried.error_class is None
    assert retried.http_status == 200
    assert retried.retry_count == 1
    assert retried.prompt_hash == rejected.prompt_hash

    dumped = json.dumps([call.model_dump(mode="json") for call in calls])
    assert TEST_KEY not in dumped
    assert PROMPT_BODY not in dumped
    assert "response_format json_schema is not supported" not in dumped


def test_unrelated_400_does_not_fall_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    calls: list[LLMCall] = []
    bodies: list[dict[str, object]] = []
    request = _request(response_schema=SCHEMA)

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(_request_body(request))
        return _error_response(
            400,
            "invalid model: no such model",
            "model_not_found",
            param="model",
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=True),
            call_sink=calls.append,
            http_client=http_client,
        )
        with pytest.raises(LLMError) as excinfo:
            client.complete(Role.REVIEWER, request)

    error = excinfo.value
    assert error.failure_class == FAILURE_HTTP
    assert error.http_status == 400
    assert len(bodies) == 1
    assert len(calls) == 1
    assert calls[0].error_class == FAILURE_HTTP
    assert calls[0].retry_count == 0


def test_fallback_failure_is_not_retried_a_third_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    calls: list[LLMCall] = []
    bodies: list[dict[str, object]] = []
    request = _request(response_schema=SCHEMA)

    def handler(request: httpx.Request) -> httpx.Response:
        body = _request_body(request)
        bodies.append(body)
        if _format_type(body) == "json_schema":
            return _error_response(
                400,
                "unsupported response_format json_schema",
                "unsupported_parameter",
            )
        return _error_response(500, "provider exploded", "server_error")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=True),
            call_sink=calls.append,
            http_client=http_client,
        )
        with pytest.raises(LLMError) as excinfo:
            client.complete(Role.REVIEWER, request)

    error = excinfo.value
    assert error.failure_class == FAILURE_HTTP
    assert error.http_status == 500
    assert "fallback" in str(error)
    assert len(bodies) == 2
    assert len(calls) == 2
    assert calls[0].error_class == FAILURE_STRICT_SCHEMA
    assert calls[0].http_status == 400
    assert calls[1].error_class == FAILURE_HTTP
    assert calls[1].http_status == 500
    assert calls[1].retry_count == 1


def test_strict_response_missing_a_field_still_fails_pydantic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_STRICT_KEY", TEST_KEY)
    schema = review_response_schema()
    request = _request(response_schema=schema)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_completion_payload('{"summary": "incomplete"}'))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(supports_json_schema=True),
            http_client=http_client,
        )
        response = client.complete(Role.REVIEWER, request)

    assert response.data == {"summary": "incomplete"}
    with pytest.raises(ValidationError):
        _ = ReviewResponse.model_validate(response.data)
    # The reviewer's existing decode path still normalizes the Pydantic
    # failure; strict mode does not bypass it.
    with pytest.raises(ReviewError) as excinfo:
        _ = _decode(response)
    assert excinfo.value.failure_class == "invalid_response"


def test_strict_review_schema_accepts_a_percentage_from_0_to_100() -> None:
    schema = review_response_schema()
    recommendation = schema["$defs"]["ReviewRecommendation"]
    percent = recommendation["properties"]["confidence_percent"]

    assert percent["type"] == "integer"
    assert percent["minimum"] == 0
    assert percent["maximum"] == 100
    assert "confidence" not in recommendation["properties"]

    for value in (0, 55, 100):
        parsed = ReviewResponse.model_validate(_review_payload(value))
        assert parsed.recommendation is not None
        assert parsed.recommendation.confidence_percent == value

    for invalid in (101, -1, 55.5):
        with pytest.raises(ValidationError):
            _ = ReviewResponse.model_validate(_review_payload(invalid))
