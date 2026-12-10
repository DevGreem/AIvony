"""The single, auditable path from pipeline roles to language models.

Every attempt produces one normalized ``LLMCall``. The gateway never logs a
prompt or key: the call record carries only the prompt hash and metadata.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
from random import uniform
from typing import Final, NoReturn, Protocol, cast
from uuid import uuid4

import httpx
import openai
from openai import OpenAI
from openai.types.chat import (
    ChatCompletion,
    ChatCompletionAssistantMessageParam,
    ChatCompletionContentPartImageParam,
    ChatCompletionContentPartParam,
    ChatCompletionContentPartTextParam,
    ChatCompletionMessageFunctionToolCallParam,
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionToolMessageParam,
    ChatCompletionToolParam,
    ChatCompletionUserMessageParam,
)
from openai.types.completion_usage import CompletionUsage
from openai.types.shared_params.response_format_json_object import ResponseFormatJSONObject
from openai.types.shared_params.response_format_json_schema import ResponseFormatJSONSchema

from ..types import (
    SCHEMA_VERSION,
    AppConfig,
    LLMCall,
    LLMMessage,
    LLMRequest,
    LLMResponse,
    LLMToolCall,
    LLMToolSpec,
    ProviderConfig,
    Role,
)
from .anthropic import (
    ANTHROPIC_VERSION,
    REQUEST_TIMEOUT_SECONDS,
    build_messages_body,
    classify_status,
    messages_url,
    parse_messages_response,
)
from .cache import CacheEntry, ResponseCache
from .limiter import QuotaExceeded, RateLimiter
from .pricing import PricingError, PricingTable, Tier, TokenUsage, attempt_cost
from .providers import ResolvedProvider, resolve_provider, resolve_provider_config
from .reasoning import extract_reasoning, truncate_reasoning

FAILURE_AUTH = "auth"
FAILURE_RATE_LIMIT = "rate_limit"
FAILURE_TIMEOUT = "timeout"
FAILURE_HTTP = "http_error"
FAILURE_INVALID_RESPONSE = "invalid_response"
FAILURE_QUARANTINED_TEXT = "quarantined_text"
FAILURE_UNSUPPORTED_VISION = "vision_unsupported"
# Tools have no v1 mapping in the Anthropic Messages transport. The refusal is
# recorded like any other attempt so an operator can see why no call was made.
FAILURE_UNSUPPORTED_TOOLS = "unsupported_tools"
# Audit class for the rejected strict attempt that triggers the one-shot
# ``json_object`` fallback. It only appears on the failed attempt record.
FAILURE_STRICT_SCHEMA = "strict_schema_unsupported"

_MAX_RATE_LIMIT_RETRIES: Final[int] = 2
_MAX_RETRY_AFTER_SECONDS: Final[float] = 60.0
_DEFAULT_BACKOFF_SECONDS: Final[float] = 2.0
# Conservative token reservation per image for the TPM bucket; providers bill
# image tokens from their own usage record, which lands in ``LLMCall``.
_IMAGE_TOKEN_ESTIMATE: Final[int] = 1024

_EMPTY_USAGE: Final[TokenUsage] = TokenUsage()

type _ResponseFormat = ResponseFormatJSONObject | ResponseFormatJSONSchema

# Stable response-format names per artifact. They must stay within 64
# characters and may only use letters, digits, underscores, and dashes.
_SCHEMA_NAMES: Final[dict[Role, str]] = {
    Role.REVIEWER: "aivony_review_response",
    Role.EXTRACTOR: "aivony_claim_extraction",
    Role.CLASSIFIER: "aivony_claim_classification",
}
_DEFAULT_SCHEMA_NAME: Final[str] = "aivony_response"

_FORMAT_TERMS: Final[tuple[str, ...]] = (
    "response_format",
    "json_schema",
    "structured output",
    "structured_output",
    "schema",
)
_UNSUPPORTED_TERMS: Final[tuple[str, ...]] = (
    "unsupported",
    "not supported",
    "not support",
    "unrecognized",
    "unknown",
    "invalid",
)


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


@dataclass(frozen=True, slots=True)
class _Completion:
    """Transport-neutral completion consumed by the shared gateway path."""

    text: str
    tool_calls: list[LLMToolCall]
    reasoning: str
    usage: TokenUsage
    finish_reason: str
    model: str
    choice_count: int = 1


class _TransportError(Exception):
    """A safe, transport-neutral failure ready for one call record."""

    failure_class: str
    message: str
    http_status: int | None
    retryable: bool
    retry_after: float | None
    unsupported_response_format: bool

    def __init__(
        self,
        failure_class: str,
        message: str,
        *,
        http_status: int | None = None,
        retryable: bool = False,
        retry_after: float | None = None,
        unsupported_response_format: bool = False,
    ) -> None:
        self.failure_class = failure_class
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.retry_after = retry_after
        self.unsupported_response_format = unsupported_response_format
        super().__init__(message)


def prompt_hash(request: LLMRequest, model: str, *, strict_schema: bool = False) -> str:
    """Hash the model-visible request deterministically.

    The hash covers messages, response schema, temperature, output cap, and
    model. Run and paper identifiers are deliberately excluded so that the same
    prompt replayed in another run keeps the same hash.

    The effective response mode is included only for a strict ``json_schema``
    request. Default ``json_object`` hashes therefore stay identical to the
    recorded mock responses. Tool fields are hashed only when the request
    actually uses them: ``model_dump(exclude_defaults=True)`` drops the empty
    ``tool_calls``/``tool_call_id``, and ``tools`` is omitted while unset, so a
    tool-free prompt keeps its historical hash.
    """

    payload: dict[str, object] = {
        "messages": [_message_hash_payload(message) for message in request.messages],
        "response_schema": request.response_schema,
        "temperature": request.temperature,
        "max_output_tokens": request.max_output_tokens,
        "model": model,
    }
    if request.tools is not None:
        payload["tools"] = [tool.model_dump(mode="json") for tool in request.tools]
        payload["tool_choice"] = request.tool_choice
    if strict_schema:
        payload["response_mode"] = "json_schema"
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


def _message_hash_payload(message: LLMMessage) -> dict[str, object]:
    """Serialize one message for the prompt hash without image bytes.

    The image payload is replaced by its stable hash and MIME type, so the same
    prompt and image keep the same hash while a different image changes it. A
    message without an image is dumped exactly as before this feature.
    """
    payload = message.model_dump(mode="json", exclude_defaults=True)
    image = message.image
    if image is not None:
        payload["image"] = {"mime_type": image.mime_type, "sha256": image.sha256}
    return payload


class OpenAICompatibleClient:
    """OpenAI-compatible completion client with normalized records and failures."""

    def __init__(
        self,
        config: AppConfig,
        call_sink: Callable[[LLMCall], None] | None = None,
        override: str | None = None,
        http_client: httpx.Client | None = None,
        pricing_table: PricingTable | None = None,
        cache: ResponseCache | None = None,
        limiter: RateLimiter | None = None,
        use_cache: bool = True,
    ) -> None:
        self._config: AppConfig = config
        self._call_sink: Callable[[LLMCall], None] | None = call_sink
        self._override: str | None = override
        self._http_client: httpx.Client | None = http_client
        # The cache and the limiter are opt-in for a caller that constructs the
        # client directly. A configured data root turns the real cache on so a
        # service and a hand-built client share the same on-disk store.
        # ``use_cache=False`` is an explicit bypass: it wins over both an
        # injected cache and the data-root auto-creation, so no read or write
        # can happen.
        if not use_cache:
            cache = None
        elif cache is None and config.data_root is not None:
            cache = ResponseCache.under_data_root(config.data_root)
            _ = cache.prune()
        self._cache: ResponseCache | None = cache
        self._limiter: RateLimiter | None = limiter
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
        strict_schema = _uses_strict_schema(provider, request)
        hash_value = prompt_hash(request, model, strict_schema=strict_schema)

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

        if request.tools is not None and provider.api_format == "anthropic":
            call = self._build_call(
                role=role,
                request=request,
                provider_id=provider.id,
                tier=provider.tier,
                model=model,
                prompt_hash_value=hash_value,
                latency_ms=0,
                error_class=FAILURE_UNSUPPORTED_TOOLS,
            )
            self._emit(call)
            raise LLMError(
                FAILURE_UNSUPPORTED_TOOLS,
                f"provider '{provider.id}' for role '{role.value}' uses "
                "api_format = 'anthropic', which does not support tools; assign the "
                "role to an OpenAI-compatible provider or stop offering tools",
                prompt_hash=hash_value,
            )

        if _contains_image(request) and not provider.supports_vision:
            call = self._build_call(
                role=role,
                request=request,
                provider_id=provider.id,
                tier=provider.tier,
                model=model,
                prompt_hash_value=hash_value,
                latency_ms=0,
                error_class=FAILURE_UNSUPPORTED_VISION,
            )
            self._emit(call)
            raise LLMError(
                FAILURE_UNSUPPORTED_VISION,
                f"provider '{provider.id}' for role '{role.value}' does not declare "
                "supports_vision; the image request was refused before any token was spent",
                prompt_hash=hash_value,
            )

        cache_key = _cache_key(provider.id, model, hash_value, request.temperature)
        # The response cache stores text and JSON only; it cannot replay the
        # assistant ``tool_calls`` a tool loop needs, so tool requests bypass it.
        cache = None if request.tools is not None else self._cache
        entry = None if cache is None else cache.get(cache_key)
        if entry is not None:
            call = self._build_call(
                role=role,
                request=request,
                provider_id=provider.id,
                tier=provider.tier,
                model=model,
                prompt_hash_value=hash_value,
                latency_ms=0,
                http_status=200,
                provider_model_version=entry.provider_model_version,
                finish_reason=entry.finish_reason,
                cache_hit=True,
            )
            self._emit(call)
            return LLMResponse(
                text=entry.text,
                data=entry.data,
                reasoning=entry.reasoning,
                prompt_tokens=0,
                cached_tokens=0,
                output_tokens=0,
                reasoning_tokens=0,
                finish_reason=entry.finish_reason,
                provider_model_version=entry.provider_model_version,
                latency_ms=0,
                call=call,
            )

        resolved = resolve_provider(self._config, role, self._override)
        self._acquire_limiter(resolved.provider, model, role, request, hash_value)
        retry_count = 0
        started = time.perf_counter()
        try:
            completion, retry_count, latency_ms = self._create_with_retries(
                resolved,
                request,
                _response_format(role, request.response_schema, strict_schema=strict_schema),
                role=role,
                model=model,
                prompt_hash_value=hash_value,
                retry_count=retry_count,
            )
        except _TransportError as exc:
            if not strict_schema or not exc.unsupported_response_format:
                latency_ms = _elapsed_ms(started)
                call = self._build_call(
                    role=role,
                    request=request,
                    provider_id=resolved.provider.id,
                    tier=resolved.provider.tier,
                    model=model,
                    prompt_hash_value=hash_value,
                    latency_ms=latency_ms,
                    error_class=exc.failure_class,
                    http_status=exc.http_status,
                    retry_count=retry_count,
                )
                self._emit(call)
                # The transport exception is dropped: it may echo response
                # content, while this message is safe to record.
                raise LLMError(
                    exc.failure_class,
                    exc.message,
                    http_status=exc.http_status,
                    prompt_hash=hash_value,
                ) from None

            # The provider clearly rejected only the strict response format:
            # record that attempt, then retry exactly once in json_object mode.
            self._emit(
                self._build_call(
                    role=role,
                    request=request,
                    provider_id=resolved.provider.id,
                    tier=resolved.provider.tier,
                    model=model,
                    prompt_hash_value=hash_value,
                    latency_ms=_elapsed_ms(started),
                    error_class=FAILURE_STRICT_SCHEMA,
                    http_status=exc.http_status,
                    retry_count=retry_count,
                )
            )
            retry_count += 1
            started = time.perf_counter()
            try:
                completion, retry_count, latency_ms = self._create_with_retries(
                    resolved,
                    request,
                    _response_format(role, request.response_schema, strict_schema=False),
                    role=role,
                    model=model,
                    prompt_hash_value=hash_value,
                    retry_count=retry_count,
                )
            except _TransportError as retry_exc:
                latency_ms = _elapsed_ms(started)
                self._emit(
                    self._build_call(
                        role=role,
                        request=request,
                        provider_id=resolved.provider.id,
                        tier=resolved.provider.tier,
                        model=model,
                        prompt_hash_value=hash_value,
                        latency_ms=latency_ms,
                        error_class=retry_exc.failure_class,
                        http_status=retry_exc.http_status,
                        retry_count=retry_count,
                    )
                )
                raise LLMError(
                    retry_exc.failure_class,
                    f"{retry_exc.message}; the json_object fallback after a strict-format "
                    "rejection also failed",
                    http_status=retry_exc.http_status,
                    prompt_hash=hash_value,
                ) from None

        provider_model_version = completion.model or model

        if completion.choice_count == 0:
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
                retry_count=retry_count,
            )

        if resolved.provider.api_format == "anthropic" and completion.tool_calls:
            # A tool_use block means the endpoint ignored the unsupported-tools
            # contract. Never return a partial response: record the attempt and
            # fail explicitly.
            self._emit(
                self._build_call(
                    role=role,
                    request=request,
                    provider_id=resolved.provider.id,
                    tier=resolved.provider.tier,
                    model=model,
                    prompt_hash_value=hash_value,
                    latency_ms=latency_ms,
                    http_status=200,
                    provider_model_version=provider_model_version,
                    usage=completion.usage,
                    finish_reason=completion.finish_reason,
                    error_class=FAILURE_UNSUPPORTED_TOOLS,
                    retry_count=retry_count,
                )
            )
            raise LLMError(
                FAILURE_UNSUPPORTED_TOOLS,
                f"provider '{resolved.provider.id}' returned a tool_use block for role "
                f"'{role.value}' but api_format = 'anthropic' does not support tools",
                http_status=200,
                prompt_hash=hash_value,
            )

        text = completion.text
        tool_calls = completion.tool_calls
        reasoning = completion.reasoning
        usage = completion.usage
        finish_reason = completion.finish_reason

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
                    retry_count=retry_count,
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
                    retry_count=retry_count,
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
            retry_count=retry_count,
        )
        self._emit(call)

        if self._limiter is not None and (
            resolved.provider.tpm is not None or resolved.provider.rpd is not None
        ):
            self._limiter.add_tokens(
                resolved.provider.id,
                model,
                usage.prompt_tokens + usage.output_tokens,
            )
        if cache is not None:
            try:
                _ = cache.put(
                    cache_key,
                    CacheEntry(
                        text=text,
                        data=data,
                        finish_reason=finish_reason,
                        provider_model_version=provider_model_version,
                        prompt_tokens=usage.prompt_tokens,
                        cached_tokens=usage.cached_tokens,
                        output_tokens=usage.output_tokens,
                        reasoning_tokens=usage.reasoning_tokens,
                        reasoning=reasoning,
                    ),
                )
            except (OSError, ValueError):
                # The cache is an optimization; a broken cache directory or an
                # entry that cannot be encoded (for example an unencodable
                # surrogate) must never turn a successful provider response
                # into a failure.
                pass

        return LLMResponse(
            text=text,
            data=data,
            tool_calls=tool_calls,
            reasoning=reasoning,
            prompt_tokens=usage.prompt_tokens,
            cached_tokens=usage.cached_tokens,
            output_tokens=usage.output_tokens,
            reasoning_tokens=usage.reasoning_tokens,
            finish_reason=finish_reason,
            provider_model_version=provider_model_version,
            latency_ms=latency_ms,
            call=call,
        )

    def _acquire_limiter(
        self,
        provider: ProviderConfig,
        model: str,
        role: Role,
        request: LLMRequest,
        prompt_hash_value: str,
    ) -> None:
        """Reserve provider quota before the network call, or record a refusal."""
        if self._limiter is None:
            return
        try:
            self._limiter.acquire(
                provider,
                model,
                tokens=_estimate_request_tokens(request),
            )
        except QuotaExceeded as error:
            call = self._build_call(
                role=role,
                request=request,
                provider_id=provider.id,
                tier=provider.tier,
                model=model,
                prompt_hash_value=prompt_hash_value,
                latency_ms=0,
                error_class=FAILURE_RATE_LIMIT,
                http_status=429,
            )
            self._emit(call)
            raise error from None

    def _create_with_retries(
        self,
        resolved: ResolvedProvider,
        request: LLMRequest,
        response_format: _ResponseFormat | None,
        *,
        role: Role,
        model: str,
        prompt_hash_value: str,
        retry_count: int,
    ) -> tuple[_Completion, int, int]:
        """Call the provider, retrying a rate limit within a hard attempt cap.

        Returns the normalized completion, the number of retries used, and the
        latency of the successful attempt. Every failed 429 attempt is emitted
        as its own call record with ``error_class=rate_limit``.
        """
        for attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
            started = time.perf_counter()
            try:
                return (
                    self._create_completion(resolved, request, response_format, role=role),
                    retry_count,
                    _elapsed_ms(started),
                )
            except _TransportError as exc:
                if not exc.retryable:
                    raise
                delay = exc.retry_after
                wait = _DEFAULT_BACKOFF_SECONDS * (attempt + 1) if delay is None else delay
                will_retry = attempt < _MAX_RATE_LIMIT_RETRIES and wait <= _MAX_RETRY_AFTER_SECONDS
                if not will_retry:
                    # The outer handler records this final attempt once.
                    raise
                self._emit(
                    self._build_call(
                        role=role,
                        request=request,
                        provider_id=resolved.provider.id,
                        tier=resolved.provider.tier,
                        model=model,
                        prompt_hash_value=prompt_hash_value,
                        latency_ms=_elapsed_ms(started),
                        error_class=FAILURE_RATE_LIMIT,
                        http_status=exc.http_status,
                        retry_count=retry_count,
                    )
                )
                if self._limiter is not None:
                    self._limiter.note_retry_after(resolved.provider, model, wait)
                time.sleep(wait + uniform(0.0, min(0.25, wait)))
                retry_count += 1
        raise AssertionError("rate-limit retry loop exhausted without a result")

    def _create_completion(
        self,
        resolved: ResolvedProvider,
        request: LLMRequest,
        response_format: _ResponseFormat | None,
        *,
        role: Role,
    ) -> _Completion:
        """Dispatch one transport call and return a normalized completion."""
        if resolved.provider.api_format == "anthropic":
            return self._create_anthropic_completion(resolved, request, role=role)
        return self._create_openai_completion(resolved, request, response_format, role=role)

    def _create_openai_completion(
        self,
        resolved: ResolvedProvider,
        request: LLMRequest,
        response_format: _ResponseFormat | None,
        *,
        role: Role,
    ) -> _Completion:
        """Call ``POST /chat/completions`` and normalize the SDK response."""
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
        tools: list[ChatCompletionToolParam] | None = (
            None if request.tools is None else [_tool_param(tool) for tool in request.tools]
        )

        completion: ChatCompletion
        try:
            try:
                if tools is not None:
                    completion = client.chat.completions.create(
                        model=resolved.model,
                        messages=messages,
                        temperature=request.temperature,
                        max_tokens=request.max_output_tokens,
                        tools=tools,
                        tool_choice=request.tool_choice or "auto",  # pyright: ignore[reportArgumentType]
                    )
                elif response_format is not None:
                    completion = client.chat.completions.create(
                        model=resolved.model,
                        messages=messages,
                        temperature=request.temperature,
                        max_tokens=request.max_output_tokens,
                        response_format=response_format,
                    )
                else:
                    completion = client.chat.completions.create(
                        model=resolved.model,
                        messages=messages,
                        temperature=request.temperature,
                        max_tokens=request.max_output_tokens,
                    )
            except openai.OpenAIError as exc:
                # Convert at the transport boundary so the retry loop and the
                # call record consume one neutral error type.
                raise _openai_transport_error(role, resolved.provider.id, exc) from None
        finally:
            # Do not close a caller-owned transport; tests inject and reuse it.
            if self._http_client is None:
                client.close()

        if not completion.choices:
            return _Completion(
                text="",
                tool_calls=[],
                reasoning="",
                usage=TokenUsage(),
                finish_reason="unknown",
                model=completion.model or "",
                choice_count=0,
            )

        choice = completion.choices[0]
        content = choice.message.content
        reasoning, _ = truncate_reasoning(extract_reasoning(choice.message))
        return _Completion(
            text=content if isinstance(content, str) else "",
            tool_calls=_tool_calls_from_message(choice.message),
            reasoning=reasoning,
            usage=_usage_from_completion(completion.usage),
            finish_reason=choice.finish_reason or "unknown",
            model=completion.model or "",
        )

    def _create_anthropic_completion(
        self,
        resolved: ResolvedProvider,
        request: LLMRequest,
        *,
        role: Role,
    ) -> _Completion:
        """Call ``POST {base_url}/messages`` and normalize the response."""
        client = self._http_client
        owned = client is None
        if client is None:
            client = httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
        body = build_messages_body(resolved.model, resolved.provider, request)
        headers = {
            "content-type": "application/json",
            "x-api-key": resolved.api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }
        try:
            try:
                response = client.post(
                    messages_url(resolved.provider.base_url),
                    headers=headers,
                    json=body,
                )
            except httpx.TimeoutException:
                raise _TransportError(
                    FAILURE_TIMEOUT,
                    f"provider '{resolved.provider.id}' timed out for role '{role.value}'",
                ) from None
            except httpx.InvalidURL:
                # ``InvalidURL`` does not inherit from ``HTTPError``. The URL
                # and the key are deliberately omitted from the safe message.
                raise _TransportError(
                    FAILURE_HTTP,
                    f"provider '{resolved.provider.id}' has an unusable base_url "
                    f"for role '{role.value}'",
                ) from None
            except httpx.HTTPError:
                raise _TransportError(
                    FAILURE_HTTP,
                    f"could not connect to provider '{resolved.provider.id}' for "
                    f"role '{role.value}'",
                ) from None
        finally:
            # Do not close a caller-owned transport; tests inject and reuse it.
            if owned:
                client.close()

        status = response.status_code
        if not 200 <= status < 300:
            failure_class = classify_status(status)
            raise _TransportError(
                failure_class,
                _anthropic_http_message(role, resolved.provider.id, failure_class, status),
                http_status=status,
                retryable=failure_class == FAILURE_RATE_LIMIT,
                retry_after=_retry_after_from_headers(response.headers),
            )

        try:
            payload: object = response.json()
        except ValueError:
            raise _TransportError(
                FAILURE_INVALID_RESPONSE,
                f"provider '{resolved.provider.id}' returned a response that is not "
                f"JSON for role '{role.value}'",
                http_status=status,
            ) from None

        try:
            parsed = parse_messages_response(payload)
        except (TypeError, ValueError):
            raise _TransportError(
                FAILURE_INVALID_RESPONSE,
                f"provider '{resolved.provider.id}' returned an invalid Messages "
                f"response for role '{role.value}'",
                http_status=status,
            ) from None

        return _Completion(
            text=parsed.text,
            tool_calls=parsed.tool_calls,
            reasoning="",
            usage=parsed.usage,
            finish_reason=parsed.finish_reason,
            model=parsed.model,
        )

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
        retry_count: int = 0,
    ) -> NoReturn:
        if (
            finish_reason == "max_tokens"
            and "the output was truncated at max_tokens" not in message
        ):
            message = f"{message}; the output was truncated at max_tokens; raise max_output_tokens"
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
            retry_count=retry_count,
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
        retry_count: int = 0,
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
            retry_count=retry_count,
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
        if message.tool_calls:
            calls: list[ChatCompletionMessageFunctionToolCallParam] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.arguments},
                }
                for call in message.tool_calls
            ]
            return ChatCompletionAssistantMessageParam(
                role="assistant",
                content=message.content or None,
                tool_calls=calls,
            )
        return ChatCompletionAssistantMessageParam(role="assistant", content=message.content)
    if message.role == "tool":
        return ChatCompletionToolMessageParam(
            role="tool",
            tool_call_id=message.tool_call_id or "",
            content=message.content,
        )
    if message.image is not None:
        text_part: ChatCompletionContentPartTextParam = {
            "type": "text",
            "text": message.content,
        }
        image_part: ChatCompletionContentPartImageParam = {
            "type": "image_url",
            "image_url": {
                "url": (f"data:{message.image.mime_type};base64,{message.image.data_base64}")
            },
        }
        content: list[ChatCompletionContentPartParam] = [text_part, image_part]
        return ChatCompletionUserMessageParam(role="user", content=content)
    return ChatCompletionUserMessageParam(role="user", content=message.content)


def _tool_param(tool: LLMToolSpec) -> ChatCompletionToolParam:
    """Build one OpenAI function-tool declaration from the closed spec."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.parameters,
        },
    }


def _tool_calls_from_message(message: object) -> list[LLMToolCall]:
    """Normalize the provider's tool calls without trusting their arguments."""
    raw = getattr(message, "tool_calls", None)
    if not raw:
        return []
    calls: list[LLMToolCall] = []
    for item in raw:
        if getattr(item, "type", None) != "function":
            continue
        function = getattr(item, "function", None)
        name = getattr(function, "name", None)
        if not isinstance(name, str) or not name:
            continue
        arguments = getattr(function, "arguments", "")
        calls.append(
            LLMToolCall(
                id=str(getattr(item, "id", "") or f"call_{len(calls) + 1}"),
                name=name,
                arguments=arguments if isinstance(arguments, str) else "{}",
            )
        )
    return calls


def _uses_strict_schema(provider: ProviderConfig, request: LLMRequest) -> bool:
    """Whether this request must use the provider's strict ``json_schema`` mode.

    The Messages API has no strict response format, so an Anthropic provider
    never opts into it even if a hand-built config declares the flag.
    """
    return (
        provider.api_format == "openai"
        and provider.supports_json_schema
        and request.response_schema is not None
    )


def _response_format(
    role: Role,
    schema: dict[str, object] | None,
    *,
    strict_schema: bool,
) -> _ResponseFormat | None:
    """Build the provider response format without modifying the schema."""
    if schema is None:
        return None
    if not strict_schema:
        return ResponseFormatJSONObject(type="json_object")
    return ResponseFormatJSONSchema(
        type="json_schema",
        json_schema={
            "name": _schema_name(role),
            "schema": schema,
            "strict": True,
        },
    )


def _schema_name(role: Role) -> str:
    """Return the stable response-format name for one artifact."""
    return _SCHEMA_NAMES.get(role, _DEFAULT_SCHEMA_NAME)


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


def _contains_image(request: LLMRequest) -> bool:
    """Whether any message carries an image content part."""
    return any(message.image is not None for message in request.messages)


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _cache_key(
    provider_id: str,
    model: str,
    prompt_hash_value: str,
    temperature: float,
) -> str:
    """Build the response-cache address for one request identity."""
    return ResponseCache.key(
        provider_id,
        model,
        prompt_hash_value,
        SCHEMA_VERSION,
        temperature,
    )


def _estimate_request_tokens(request: LLMRequest) -> int:
    """Estimate prompt plus reserved output tokens for the TPM bucket."""
    characters = sum(len(message.content) for message in request.messages)
    images = sum(1 for message in request.messages if message.image is not None)
    for message in request.messages:
        for call in message.tool_calls:
            characters += len(call.name) + len(call.arguments)
    if request.tools is not None:
        characters += len(
            json.dumps(
                [tool.model_dump(mode="json") for tool in request.tools],
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    if request.response_schema is not None:
        characters += len(
            json.dumps(
                request.response_schema,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            )
        )
    prompt_tokens = (characters + 3) // 4
    return prompt_tokens + images * _IMAGE_TOKEN_ESTIMATE + (request.max_output_tokens or 1024)


def _retry_after_seconds(exc: openai.OpenAIError) -> float | None:
    """Read ``Retry-After`` from a provider error, accepting seconds or a date."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    raw = headers.get("retry-after")
    return _retry_after_from_header_value(raw)


def _retry_after_from_headers(headers: httpx.Headers) -> float | None:
    """Read ``Retry-After`` from a plain httpx response."""
    return _retry_after_from_header_value(headers.get("retry-after"))


def _retry_after_from_header_value(raw: object) -> float | None:
    """Parse a ``Retry-After`` value expressed as seconds or as an HTTP date."""
    if not isinstance(raw, str) or not raw:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass
    try:
        retry_at = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=UTC)
    return max(0.0, (retry_at - datetime.now(UTC)).total_seconds())


def _openai_transport_error(
    role: Role,
    provider_id: str,
    exc: openai.OpenAIError,
) -> _TransportError:
    """Convert an SDK exception into the neutral transport failure.

    Failure class, HTTP status, and message stay exactly those of
    :func:`_classify_openai_error`. The original exception is dropped so no
    provider body can leak into a call record or a raised gateway error.
    """
    failure_class, http_status, message = _classify_openai_error(role, provider_id, exc)
    retryable = isinstance(exc, openai.RateLimitError)
    return _TransportError(
        failure_class,
        message,
        http_status=http_status,
        retryable=retryable,
        retry_after=_retry_after_seconds(exc) if retryable else None,
        unsupported_response_format=_is_unsupported_response_format(exc),
    )


def _anthropic_http_message(
    role: Role,
    provider_id: str,
    failure_class: str,
    status: int,
) -> str:
    """Build an error message that names the provider, role, and status."""
    suffix = f" (HTTP {status})"
    if failure_class == FAILURE_AUTH:
        return (
            f"authentication failed for provider '{provider_id}' on role "
            f"'{role.value}'{suffix}; check the provider key"
        )
    if failure_class == FAILURE_RATE_LIMIT:
        return f"provider '{provider_id}' rate-limited role '{role.value}'{suffix}; retry later"
    return f"provider '{provider_id}' returned an HTTP error for role '{role.value}'{suffix}"


def _is_unsupported_response_format(exc: openai.OpenAIError) -> bool:
    """Whether a provider error clearly rejects only the response format/schema.

    Unrelated client errors must fail normally: a bad model, a bad key, or a
    context overflow is not a schema problem and must not trigger a fallback.
    """
    if not isinstance(exc, openai.APIStatusError):
        return False
    status = _status_code(exc)
    if status is None or not 400 <= status < 500:
        return False

    text = _error_text(exc).lower()
    if not any(term in text for term in _FORMAT_TERMS):
        return False
    return any(term in text for term in _UNSUPPORTED_TERMS)


def _error_text(exc: openai.APIStatusError) -> str:
    """Collect the provider error text used for fallback detection.

    The text is inspected in memory only; it is never written to the call
    record, the debug log, or the raised gateway error.
    """
    parts: list[str] = [str(exc)]
    message = getattr(exc, "message", None)
    if isinstance(message, str):
        parts.append(message)

    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        decoded = cast(dict[str, object], body)
        error = decoded.get("error")
        # Prefer the provider's error object; a proxy that echoes the whole
        # request must not make prompt text look like a format rejection.
        if isinstance(error, dict):
            _collect_strings(cast(dict[str, object], error), parts)
        else:
            _collect_strings(decoded, parts)
    else:
        _collect_strings(body, parts)
    return " ".join(parts)


def _collect_strings(value: object, parts: list[str]) -> None:
    """Append every string inside a decoded JSON error body."""
    if isinstance(value, str):
        parts.append(value)
    elif isinstance(value, dict):
        for item in cast(dict[str, object], value).values():
            _collect_strings(item, parts)
    elif isinstance(value, list):
        for item in cast(list[object], value):
            _collect_strings(item, parts)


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
