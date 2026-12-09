"""Gateway cost accounting per attempt, including failures and routers."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from aivony.llm import (
    LLMError,
    OpenAICompatibleClient,
    PricingTable,
    Tier,
)
from aivony.types import (
    AppConfig,
    LLMCall,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    ProviderConfig,
    Role,
    RoleConfig,
)

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pricing_fixture.json"
_KEY = "TEST_COST_KEY"
_SECRET = "sk-cost-secret"
_PROMPT = "private paper text"


def _table() -> PricingTable:
    """Load the fictional test price table."""
    return PricingTable.load(_FIXTURE)


def _config(*, tier: Tier, model: str) -> AppConfig:
    """One provider and reviewer role for a gateway cost test."""
    return AppConfig(
        providers=[
            ProviderConfig(
                id="fixture",
                base_url="https://stub.example/v1",
                api_key_env=_KEY,
                tier=tier,
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="fixture", model=model)},
    )


def _request(*, response_schema: dict[str, object] | None = None) -> LLMRequest:
    """A request with a private prompt that must not leak into the call."""
    return LLMRequest(
        messages=[LLMMessage(role="user", content=_PROMPT)],
        response_schema=response_schema,
        run_id="run-cost",
        paper_id="paper-cost",
    )


def _payload(
    content: str,
    *,
    model: str = "fixture-model",
) -> dict[str, object]:
    """A completion with all token categories populated."""
    return {
        "id": "chatcmpl-cost",
        "object": "chat.completion",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 11,
            "completion_tokens": 7,
            "total_tokens": 18,
            "prompt_tokens_details": {"cached_tokens": 4, "image_tokens": 2},
            "completion_tokens_details": {"reasoning_tokens": 3},
        },
    }


def _complete(
    config: AppConfig,
    request: LLMRequest,
    *,
    payload: dict[str, object],
    status: int = 200,
) -> tuple[list[LLMCall], LLMError | None, LLMResponse | None]:
    """Run one gateway call and return its call records and failure."""
    calls: list[LLMCall] = []
    error: LLMError | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            config,
            call_sink=calls.append,
            http_client=http_client,
            pricing_table=_table(),
        )
        try:
            response = client.complete(Role.REVIEWER, request)
        except LLMError as raised:
            error = raised
            response = None
    return calls, error, response


def test_paid_attempt_records_separate_free_and_paid_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)
    calls, error, _ = _complete(
        _config(tier="paid", model="fixture-model"),
        _request(),
        payload=_payload("ok"),
    )

    assert error is None
    assert len(calls) == 1
    call = calls[0]
    assert call.cost_free_usd == pytest.approx(0.000064)
    assert call.cost_paid_usd == pytest.approx(0.000064)
    assert call.cache_hit is False
    assert _SECRET not in repr(call)
    assert _PROMPT not in repr(call)


def test_free_tier_attempt_records_zero_free_and_positive_paid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)
    calls, error, _ = _complete(
        _config(tier="free", model="fixture-model"),
        _request(),
        payload=_payload("ok"),
    )

    assert error is None
    assert len(calls) == 1
    assert calls[0].cost_free_usd == 0.0
    assert calls[0].cost_paid_usd == pytest.approx(0.000064)


def test_router_falls_back_to_the_returned_model_price(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)
    calls, error, _ = _complete(
        _config(tier="paid", model="fixture-router/auto"),
        _request(),
        payload=_payload("ok", model="fixture-returned"),
    )

    assert error is None
    assert len(calls) == 1
    assert calls[0].provider_model_version == "fixture-returned"
    assert calls[0].cost_free_usd == pytest.approx(0.0032)
    assert calls[0].cost_paid_usd == pytest.approx(0.0032)


def test_unpriced_model_marks_cost_unavailable_and_keeps_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)
    calls, error, response = _complete(
        _config(tier="paid", model="absent-model"),
        _request(),
        payload=_payload("ok", model="absent-model"),
    )

    assert error is None
    assert response is not None
    assert len(calls) == 1
    assert calls[0].cost_free_usd is None
    assert calls[0].cost_paid_usd is None


def test_failed_attempt_with_usage_records_the_supported_cost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)
    calls, error, _ = _complete(
        _config(tier="paid", model="fixture-model"),
        _request(response_schema={"type": "object"}),
        payload=_payload("not json at all"),
    )

    assert error is not None
    assert error.failure_class == "invalid_response"
    assert len(calls) == 1
    call = calls[0]
    assert call.prompt_tokens == 11
    assert call.cost_free_usd == pytest.approx(0.000064)
    assert call.cost_paid_usd == pytest.approx(0.000064)


def test_failed_attempt_without_a_price_records_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "nope"}})

    calls: list[LLMCall] = []
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tier="paid", model="absent-model"),
            call_sink=calls.append,
            http_client=http_client,
            pricing_table=_table(),
        )
        with pytest.raises(LLMError):
            _ = client.complete(Role.REVIEWER, _request())

    assert len(calls) == 1
    assert calls[0].cost_free_usd is None
    assert calls[0].cost_paid_usd is None


def test_missing_default_table_does_not_block_a_call(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(_KEY, _SECRET)
    monkeypatch.setenv("AIVONY_PRICING", str(tmp_path / "absent.json"))

    calls: list[LLMCall] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_payload("ok"))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tier="paid", model="fixture-model"),
            call_sink=calls.append,
            http_client=http_client,
        )
        response = client.complete(Role.REVIEWER, _request())

    assert response.text == "ok"
    assert len(calls) == 1
    assert calls[0].cost_free_usd is None
    assert calls[0].cost_paid_usd is None
