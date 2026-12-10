"""Offline tests for the content-addressed response cache."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import httpx
import pytest

from aivony.llm import OpenAICompatibleClient, ResponseCache
from aivony.llm.cache import CacheEntry
from aivony.types import (
    AppConfig,
    LLMMessage,
    LLMRequest,
    ProviderConfig,
    Role,
    RoleConfig,
)

TEST_KEY = "sk-cache-secret"
PROMPT = "cache prompt body that must never be stored"


def _config(data_root: Path) -> AppConfig:
    return AppConfig(
        data_root=str(data_root),
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env="TEST_CACHE_KEY",
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )


def _request() -> LLMRequest:
    return LLMRequest(
        messages=[LLMMessage(role="user", content=PROMPT)],
        response_schema={"type": "object"},
        run_id="run-1",
        paper_id="paper-1",
    )


def _completion(reasoning: str | None = None) -> dict[str, object]:
    message: dict[str, object] = {"role": "assistant", "content": '{"summary": "cached"}'}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    return {
        "id": "chatcmpl-cache",
        "object": "chat.completion",
        "created": 0,
        "model": "stub-model-2026-01-01",
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }


def test_cache_key_covers_every_identity_field() -> None:
    base = ResponseCache.key("provider", "model", "hash", "1", 0.0)

    assert base == ResponseCache.key("provider", "model", "hash", "1", 0.0)
    assert base != ResponseCache.key("other", "model", "hash", "1", 0.0)
    assert base != ResponseCache.key("provider", "other", "hash", "1", 0.0)
    assert base != ResponseCache.key("provider", "model", "other", "1", 0.0)
    assert base != ResponseCache.key("provider", "model", "hash", "2", 0.0)
    assert base != ResponseCache.key("provider", "model", "hash", "1", 0.5)


def test_cache_miss_then_hit_makes_one_provider_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    cache = ResponseCache(tmp_path / "cache")
    calls: list[object] = []
    requests = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            call_sink=lambda call: calls.append(call),
            http_client=http_client,
            cache=cache,
        )
        first = client.complete(Role.REVIEWER, _request())
        second = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 1
    assert first.call.cache_hit is False
    assert second.call.cache_hit is True
    assert second.call.cost_free_usd == 0.0
    assert second.call.cost_paid_usd == 0.0
    assert second.text == '{"summary": "cached"}'
    assert second.provider_model_version == "stub-model-2026-01-01"
    assert len(calls) == 2

    entries = list(cache.root.glob("*.json"))
    assert len(entries) == 1
    raw = entries[0].read_text(encoding="utf-8")
    assert PROMPT not in raw
    assert TEST_KEY not in raw
    assert '"messages"' not in raw


def test_cache_write_failure_does_not_fail_the_completion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    cache = ResponseCache(tmp_path / "cache")
    requests = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion())

    def fail_put(key: str, entry: CacheEntry) -> Path:
        # An unencodable string (for example a lone surrogate) raises a
        # ValueError from ``json.dump``; the completion must survive it.
        raise ValueError(f"cannot encode cache entry {key!r}")

    monkeypatch.setattr(cache, "put", fail_put)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            http_client=http_client,
            cache=cache,
        )
        response = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 1
    assert response.text == '{"summary": "cached"}'
    assert response.call.cache_hit is False
    assert list(cache.root.glob("*.json")) == []


def test_reasoning_round_trips_through_the_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    cache = ResponseCache(tmp_path / "cache")
    requests = {"count": 0}
    trace = "step-by-step reasoning"

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion(trace))

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            http_client=http_client,
            cache=cache,
        )
        first = client.complete(Role.REVIEWER, _request())

    assert first.reasoning == trace
    entries = list(cache.root.glob("*.json"))
    assert len(entries) == 1
    raw = entries[0].read_text(encoding="utf-8")
    payload: object = json.loads(raw)
    assert isinstance(payload, dict)
    assert payload["reasoning"] == trace

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            http_client=http_client,
            cache=cache,
        )
        second = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 1
    assert second.call.cache_hit is True
    assert second.reasoning == trace


def test_legacy_cache_entry_without_reasoning_is_a_valid_hit(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path / "cache")
    key = "legacy-entry"
    entry = CacheEntry(
        text='{"summary": "old"}',
        data={"summary": "old"},
        finish_reason="stop",
        provider_model_version="stub-model-2026-01-01",
    )
    path = cache.put(key, entry)
    legacy = entry.to_json()
    _ = legacy.pop("reasoning")
    _ = path.write_text(json.dumps(legacy), encoding="utf-8")

    read = cache.get(key)

    assert read is not None
    assert read.reasoning == ""
    assert read.text == entry.text
    assert path.exists()


def test_no_cache_client_calls_the_provider_every_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    calls: list[object] = []
    requests = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            call_sink=lambda call: calls.append(call),
            http_client=http_client,
            use_cache=False,
        )
        first = client.complete(Role.REVIEWER, _request())
        second = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 2
    assert first.call.cache_hit is False
    assert second.call.cache_hit is False
    assert len(calls) == 2
    # The bypass must not create the cache directory under the data root.
    assert not (tmp_path / "cache").exists()


def test_no_cache_client_ignores_an_injected_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    cache = ResponseCache(tmp_path / "cache")
    requests = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            http_client=http_client,
            cache=cache,
            use_cache=False,
        )
        _ = client.complete(Role.REVIEWER, _request())
        _ = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 2
    assert not cache.root.exists()


def test_default_client_auto_creates_the_cache_under_the_data_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    requests = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(_config(tmp_path), http_client=http_client)
        _ = client.complete(Role.REVIEWER, _request())
        second = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 1
    assert second.call.cache_hit is True
    assert len(list((tmp_path / "cache" / "responses").glob("*.json"))) == 1


def test_corrupt_cache_entry_is_a_miss_and_is_replaced(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_CACHE_KEY", TEST_KEY)
    cache = ResponseCache(tmp_path / "cache")
    requests = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests["count"] += 1
        return httpx.Response(200, json=_completion())

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            http_client=http_client,
            cache=cache,
        )
        _ = client.complete(Role.REVIEWER, _request())

    entries = list(cache.root.glob("*.json"))
    assert len(entries) == 1
    _ = entries[0].write_text("{not valid json", encoding="utf-8")

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenAICompatibleClient(
            _config(tmp_path),
            http_client=http_client,
            cache=cache,
        )
        response = client.complete(Role.REVIEWER, _request())

    assert requests["count"] == 2
    assert response.call.cache_hit is False
    raw = entries[0].read_text(encoding="utf-8")
    payload: object = json.loads(raw)
    assert isinstance(payload, dict)
    assert payload["text"] == '{"summary": "cached"}'


def test_prune_drops_expired_entries_and_enforces_the_cap(tmp_path: Path) -> None:
    cache = ResponseCache(tmp_path / "cache", max_entries=2, max_age_days=1)
    now = time.time()
    for index in range(4):
        path = cache.put(
            f"key{index}",
            CacheEntry(
                text=f"text {index}",
                data={"index": index},
                finish_reason="stop",
                provider_model_version="model",
            ),
        )
        _ = time.sleep(0.01)
        if index == 0:
            old = now - 2 * 86_400
            _ = os.utime(path, (old, old))

    removed = cache.prune(now=now)

    assert removed == 2
    remaining = sorted(path.name for path in cache.root.glob("*.json"))
    assert len(remaining) == 2
