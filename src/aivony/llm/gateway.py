"""The single, auditable path from pipeline roles to language models.

Every attempt produces one normalized ``LLMCall``. The gateway never logs a
prompt or key: the call record carries only the prompt hash and metadata.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from typing import Final, NoReturn, Protocol, cast
from uuid import uuid4

import httpx
import openai
from openai import OpenAI
from openai.types.chat import (
    ChatCompletion,
    ChatCompletionAssistantMessageParam,
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
)
from openai.types.completion_usage import CompletionUsage
from openai.types.shared_params.response_format_json_object import ResponseFormatJSONObject

from ..types import AppConfig, LLMCall, LLMMessage, LLMRequest, LLMResponse, Role
from .pricing import PricingError, PricingTable, Tier, TokenUsage, attempt_cost
from .providers import ResolvedProvider, resolve_provider, resolve_provider_config

FAILURE_AUTH = "auth"
FAILURE_RATE_LIMIT = "rate_limit"
FAILURE_TIMEOUT = "timeout"
FAILURE_HTTP = "http_error"
FAILURE_INVALID_RESPONSE = "invalid_response"
FAILURE_QUARANTINED_TEXT = "quarantined_text"

_EMPTY_USAGE: Final[TokenUsage] = TokenUsage()


class LLMError(Exception):
    """A normalized gateway failure without prompt text or key material."""

    failure_class: str
    message: str
    http_status: int | None
    prompt_hash: str | None

    def __init__(
        self,
        failure_class: str,
        message: str = "",
        *,
        http_status: int | None = None,
        prompt_hash: str | None = None,
    ) -> None:
        self.failure_class = failure_class
        self.message = message or failure_class
        self.http_status = http_status
        self.prompt_hash = prompt_hash
        super().__init__(self.message)


class LLMClient(Protocol):
    """One completion path shared by real and mock clients."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Run one completion for a role and return the normalized response."""
        ...


def prompt_hash(request: LLMRequest, model: str) -> str:
    """Hash the model-visible request deterministically.

    The hash covers messages, response schema, temperature, output cap, and
    model. Run and paper identifiers are deliberately excluded so that the same
    prompt replayed in another run keeps the same hash.
    """

    payload: dict[str, object] = {
        "messages": [message.model_dump(mode="json") for message in request.messages],
        "response_schema": request.response_schema,
        "temperature": request.temperature,
        "max_output_tokens": request.max_output_tokens,
        "model": model,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


class OpenAICompatibleClient:
    """OpenAI-compatible completion client with normalized records and failures."""

    def __init__(
        self,
        config: AppConfig,
        call_sink: Callable[[LLMCall], None] | None = None,
        override: str | None = None,
        http_client: httpx.Client | None = None,
        pricing_table: PricingTable | None = None,
    ) -> None:
        self._config: AppConfig = config
        self._call_sink: Callable[[LLMCall], None] | None = call_sink
        self._override: str | None = override
        self._http_client: httpx.Client | None = http_client
        # A missing or broken table must not block a run: every attempt then
        # records cost unavailable, and ``plan``/``doctor`` report the problem.
        if pricing_table is None:
            try:
                self._pricing: PricingTable = PricingTable.load()
            except PricingError:
                self._pricing = PricingTable()
        else:
            self._pricing = pricing_table

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Complete one request, recording exactly one call per attempt."""

        # Resolve the provider and model without reading a key so that a
        # quarantined request is rejected even when no key is configured.
        provider, model = resolve_provider_config(self._config, role, self._override)
        hash_value = prompt_hash(request, model)

        if _contains_quarantined_text(request):
            call = self._build_call(
                role=role,
                request=request,
                provider_id=provider.id,
                tier=provider.tier,
                model=model,
                prompt_hash_value=hash_value,
                latency_ms=0,
                error_class=FAILURE_QUARANTINED_TEXT,
            )
            self._emit(call)
            raise LLMError(
                FAILURE_QUARANTINED_TEXT,
                "request rejected before the network call: message content matches "
                "quarantined text",
                prompt_hash=hash_value,
            )

        resolved = resolve_provider(self._config, role, self._override)
        started = time.perf_counter()
        try:
            completion = self._create_completion(resolved, request)
        except openai.OpenAIError as exc:
            latency_ms = _elapsed_ms(started)
            failure_class, http_status, message = _classify_openai_error(
                role,
                resolved.provider.id,
                exc,
            )
            call = self._build_call(
                role=role,
                request=request,
                provider_id=resolved.provider.id,
                tier=resolved.provider.tier,
                model=model,
                prompt_hash_value=hash_value,
                latency_ms=latency_ms,
                error_class=failure_class,
                http_status=http_status,
            )
            self._emit(call)
            # Suppress the SDK exception: its message may echo response content.
            raise LLMError(
                failure_class,
                message,
                http_status=http_status,
                prompt_hash=hash_value,
            ) from None

        latency_ms = _elapsed_ms(started)
        provider_model_version = completion.model or model

        if not completion.choices:
            self._fail_invalid_response(
                role=role,
                request=request,
                provider_id=resolved.provider.id,
                tier=resolved.provider.tier,
                model=model,
                prompt_hash_value=hash_value,
                latency_ms=latency_ms,
                provider_model_version=provider_model_version,
                message="provider returned no completion choices",
            )

        choice = completion.choices[0]
        content = choice.message.content
        text = content if isinstance(content, str) else ""
        usage = _usage_from_completion(completion.usage)
        finish_reason = choice.finish_reason or "unknown"

        data: dict[str, object] | None = None
        if request.response_schema is not None:
            try:
                parsed: object = json.loads(text)
            except json.JSONDecodeError:
                # Do not chain the decoder error: it holds the invalid text.
                self._fail_invalid_response(
                    role=role,
                    request=request,
                    provider_id=resolved.provider.id,
                    tier=resolved.provider.tier,
                    model=model,
                    prompt_hash_value=hash_value,
                    latency_ms=latency_ms,
                    provider_model_version=provider_model_version,
                    usage=usage,
                    finish_reason=finish_reason,
                    message="provider returned invalid JSON for a structured request",
                )

            if not isinstance(parsed, dict):
                self._fail_invalid_response(
                    role=role,
                    request=request,
                    provider_id=resolved.provider.id,
                    tier=resolved.provider.tier,
                    model=model,
                    prompt_hash_value=hash_value,
                    latency_ms=latency_ms,
                    provider_model_version=provider_model_version,
                    usage=usage,
                    finish_reason=finish_reason,
                    message="provider returned JSON that is not an object",
                )

            data = cast(dict[str, object], parsed)

        call = self._build_call(
            role=role,
            request=request,
            provider_id=resolved.provider.id,
            tier=resolved.provider.tier,
            model=model,
            prompt_hash_value=hash_value,
            latency_ms=latency_ms,
            http_status=200,
            provider_model_version=provider_model_version,
            usage=usage,
            finish_reason=finish_reason,
        )
        self._emit(call)

        return LLMResponse(
            text=text,
            data=data,
            prompt_tokens=usage.prompt_tokens,
            cached_tokens=usage.cached_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            finish_reason=finish_reason,
            provider_model_version=provider_model_version,
            latency_ms=latency_ms,
            call=call,
        )

    def _create_completion(self, resolved: ResolvedProvider, request: LLMRequest) -> ChatCompletion:
        client = OpenAI(
            base_url=resolved.provider.base_url,
            api_key=resolved.api_key,
            # openai 3.x annotates httpx2.Client, but accepts httpx-compatible
            # clients at runtime; the injected client is used by tests.
            http_client=self._http_client,  # pyright: ignore[reportArgumentType]
            max_retries=0,
        )
        messages: list[ChatCompletionMessageParam] = [
            _message_param(message) for message in request.messages
        ]

        try:
            if request.response_schema is not None:
                return client.chat.completions.create(
                    model=resolved.model,
                    messages=messages,
                    temperature=request.temperature,
                    max_tokens=request.max_output_tokens,
                    response_format=ResponseFormatJSONObject(type="json_object"),
                )

            return client.chat.completions.create(
                model=resolved.model,
                messages=messages,
                temperature=request.temperature,
                max_tokens=request.max_output_tokens,
            )
        finally:
            # Do not close a caller-owned transport; tests inject and reuse it.
            if self._http_client is None:
                client.close()

    def _fail_invalid_response(
        self,
        *,
        role: Role,
        request: LLMRequest,
        provider_id: str,
        tier: Tier,
        model: str,
        prompt_hash_value: str,
        latency_ms: int,
        message: str,
        provider_model_version: str | None = None,
        usage: TokenUsage = _EMPTY_USAGE,
        finish_reason: str | None = None,
    ) -> NoReturn:
        call = self._build_call(
            role=role,
            request=request,
            provider_id=provider_id,
            tier=tier,
            model=model,
            prompt_hash_value=prompt_hash_value,
            latency_ms=latency_ms,
            error_class=FAILURE_INVALID_RESPONSE,
            http_status=200,
            provider_model_version=provider_model_version,
            usage=usage,
            finish_reason=finish_reason,
        )
        self._emit(call)
        raise LLMError(
            FAILURE_INVALID_RESPONSE,
            message,
            http_status=200,
            prompt_hash=prompt_hash_value,
        )

    def _build_call(
        self,
        *,
        role: Role,
        request: LLMRequest,
        provider_id: str,
        tier: Tier,
        model: str,
        prompt_hash_value: str,
        latency_ms: int,
        error_class: str | None = None,
        http_status: int | None = None,
        provider_model_version: str | None = None,
        usage: TokenUsage = _EMPTY_USAGE,
        finish_reason: str | None = None,
        cache_hit: bool = False,
    ) -> LLMCall:
        cost_free_usd, cost_paid_usd = attempt_cost(
            self._pricing,
            provider_id=provider_id,
            configured_model=model,
            provider_model=provider_model_version,
            tier=tier,
            usage=usage,
            cache_hit=cache_hit,
        )
        return LLMCall(
            call_id=uuid4().hex,
            run_id=request.run_id,
            paper_id=request.paper_id,
            role=role,
            provider_id=provider_id,
            configured_model=model,
            provider_model_version=provider_model_version,
            prompt_hash=prompt_hash_value,
            prompt_tokens=usage.prompt_tokens,
            cached_tokens=usage.cached_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            image_tokens=usage.image_tokens,
            finish_reason=finish_reason,
            error_class=error_class,
            latency_ms=latency_ms,
            retry_count=0,
            http_status=http_status,
            cost_free_usd=cost_free_usd,
            cost_paid_usd=cost_paid_usd,
            cache_hit=cache_hit,
            created_at=datetime.now(UTC).isoformat(),
        )

    def _emit(self, call: LLMCall) -> None:
        if self._call_sink is not None:
            self._call_sink(call)


def _message_param(message: LLMMessage) -> ChatCompletionMessageParam:
    if message.role == "system":
        return ChatCompletionSystemMessageParam(role="system", content=message.content)
    if message.role == "assistant":
        return ChatCompletionAssistantMessageParam(role="assistant", content=message.content)
    return ChatCompletionUserMessageParam(role="user", content=message.content)


def _usage_from_completion(usage: CompletionUsage | None) -> TokenUsage:
    if usage is None:
        return TokenUsage()

    cached_tokens = 0
    image_tokens = 0
    if usage.prompt_tokens_details is not None:
        cached_tokens = usage.prompt_tokens_details.cached_tokens or 0
        image_tokens = usage.prompt_tokens_details.image_tokens or 0

    reasoning_tokens = 0
    if usage.completion_tokens_details is not None:
        reasoning_tokens = usage.completion_tokens_details.reasoning_tokens or 0

    return TokenUsage(
        prompt_tokens=usage.prompt_tokens or 0,
        cached_tokens=cached_tokens,
        output_tokens=usage.completion_tokens or 0,
        reasoning_tokens=reasoning_tokens,
        image_tokens=image_tokens,
    )


def _contains_quarantined_text(request: LLMRequest) -> bool:
    for quarantined in request.quarantine_texts:
        if not quarantined.strip():
            continue
        if any(quarantined in message.content for message in request.messages):
            return True
    return False


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _classify_openai_error(
    role: Role,
    provider_id: str,
    exc: openai.OpenAIError,
) -> tuple[str, int | None, str]:
    status = _status_code(exc)
    suffix = f" (HTTP {status})" if status is not None else ""

    if isinstance(exc, openai.AuthenticationError):
        return (
            FAILURE_AUTH,
            status,
            (
                f"authentication failed for provider '{provider_id}' on role "
                f"'{role.value}'{suffix}; check the provider key"
            ),
        )
    if isinstance(exc, openai.RateLimitError):
        return (
            FAILURE_RATE_LIMIT,
            status,
            f"provider '{provider_id}' rate-limited role '{role.value}'{suffix}; retry later",
        )
    if isinstance(exc, openai.APITimeoutError):
        return (
            FAILURE_TIMEOUT,
            status,
            f"provider '{provider_id}' timed out for role '{role.value}'",
        )
    if isinstance(exc, openai.APIConnectionError):
        return (
            FAILURE_HTTP,
            status,
            f"could not connect to provider '{provider_id}' for role '{role.value}'",
        )
    if isinstance(exc, openai.APIStatusError):
        return (
            FAILURE_HTTP,
            status,
            f"provider '{provider_id}' returned an HTTP error for role '{role.value}'{suffix}",
        )
    return (
        FAILURE_HTTP,
        status,
        f"provider '{provider_id}' failed for role '{role.value}'",
    )


def _status_code(exc: openai.OpenAIError) -> int | None:
    status = getattr(exc, "status_code", None)
    return status if isinstance(status, int) else None
