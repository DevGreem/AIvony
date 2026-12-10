"""Pure mapping helpers for Anthropic-compatible Messages API endpoints.

The shared gateway owns retries, the cache, the limiter, cost accounting, and
the call record. This module only translates between the gateway's normalized
request/response models and the wire format documented at
``POST {base_url}/messages``.

Nothing here logs or embeds a provider key, prompt body, or image payload: a
raised ``ValueError`` never includes the decoded response.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Final, cast

from ..types import LLMMessage, LLMRequest, LLMToolCall, ProviderConfig
from .pricing import TokenUsage

ANTHROPIC_VERSION: Final[str] = "2023-06-01"
DEFAULT_MAX_TOKENS: Final[int] = 4096
MESSAGES_SUFFIX: Final[str] = "/messages"
REQUEST_TIMEOUT_SECONDS: Final[float] = 600.0


@dataclass(frozen=True, slots=True)
class MessagesResponse:
    """Fields extracted from one Messages API response."""

    text: str
    tool_calls: list[LLMToolCall]
    usage: TokenUsage
    finish_reason: str
    model: str


def messages_url(base_url: str) -> str:
    """Return the Messages endpoint, stripping only one trailing slash."""
    return f"{base_url.removesuffix('/')}{MESSAGES_SUFFIX}"


def build_messages_body(
    model: str,
    provider: ProviderConfig,
    request: LLMRequest,
) -> dict[str, object]:
    """Map one gateway request to a Messages API JSON body.

    System messages become the top-level ``system`` string and leave
    ``messages``. A user image becomes a base64 image block followed by its
    text block. ``response_format`` is never sent: the pipeline prompts already
    embed the schema and require JSON.
    """
    system_parts: list[str] = []
    messages: list[dict[str, object]] = []
    for message in request.messages:
        if message.role == "system":
            system_parts.append(message.content)
            continue
        if message.role == "tool":
            # Tools are refused before this transport. If an old history still
            # carries a tool result, keep its text as a user turn instead of
            # silently dropping provider-visible content.
            messages.append({"role": "user", "content": message.content})
            continue
        if message.role == "assistant":
            messages.append({"role": "assistant", "content": message.content})
            continue
        messages.append(_user_message(message))

    body: dict[str, object] = {
        "model": model,
        "max_tokens": _max_tokens(provider, request),
        "temperature": request.temperature,
        "messages": messages,
    }
    if system_parts:
        body["system"] = "\n".join(system_parts)
    return body


def classify_status(status: int) -> str:
    """Map an HTTP error status to an existing gateway failure class."""
    if status in {401, 403}:
        return "auth"
    if status == 429:
        return "rate_limit"
    return "http_error"


def parse_messages_response(payload: object) -> MessagesResponse:
    """Extract text, tool calls, usage, finish reason, and model.

    Raises:
        TypeError: if the payload is not a Messages API object or a content
            block is not an object.
        ValueError: if a content block has the wrong shape. Neither message
            contains provider content.
    """
    if not isinstance(payload, dict):
        raise TypeError("Messages response must be a JSON object")
    document = cast(dict[str, object], payload)
    content = document.get("content")
    if not isinstance(content, list):
        raise TypeError("Messages response must contain a content array")

    text_parts: list[str] = []
    tool_calls: list[LLMToolCall] = []
    for raw_block in cast(list[object], content):
        if not isinstance(raw_block, dict):
            raise TypeError("Messages content blocks must be objects")
        block = cast(dict[str, object], raw_block)
        block_type = block.get("type")
        if block_type == "text":
            text = block.get("text")
            if not isinstance(text, str):
                raise ValueError("Messages text block must carry a text string")
            text_parts.append(text)
        elif block_type == "tool_use":
            tool_calls.append(_tool_call(block, len(tool_calls)))
        # Other block types (for example a provider thinking block) carry no
        # artifact the pipeline consumes, so they are explicitly ignored.

    finish_reason = document.get("stop_reason")
    model = document.get("model")
    return MessagesResponse(
        text="".join(text_parts),
        tool_calls=tool_calls,
        usage=_usage(document.get("usage")),
        finish_reason=(
            finish_reason if isinstance(finish_reason, str) and finish_reason else "unknown"
        ),
        model=model if isinstance(model, str) else "",
    )


def _user_message(message: LLMMessage) -> dict[str, object]:
    """Build one user message, attaching an image as the leading block."""
    image = message.image
    if image is None:
        return {"role": "user", "content": message.content}
    blocks: list[dict[str, object]] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": image.mime_type,
                "data": image.data_base64,
            },
        },
        {"type": "text", "text": message.content},
    ]
    return {"role": "user", "content": blocks}


def _max_tokens(provider: ProviderConfig, request: LLMRequest) -> int:
    """Resolve the required cap: request, then provider, then 4096."""
    if request.max_output_tokens is not None:
        return request.max_output_tokens
    if provider.max_output_tokens is not None:
        return provider.max_output_tokens
    return DEFAULT_MAX_TOKENS


def _tool_call(block: dict[str, object], index: int) -> LLMToolCall:
    """Normalize one ``tool_use`` block without trusting its input."""
    name = block.get("name")
    if not isinstance(name, str) or not name:
        raise ValueError("Messages tool_use block must carry a name")
    call_id = block.get("id")
    raw_input = block.get("input")
    if isinstance(raw_input, str):
        arguments = raw_input
    elif raw_input is None:
        arguments = "{}"
    else:
        arguments = json.dumps(raw_input, sort_keys=True, ensure_ascii=False)
    return LLMToolCall(
        id=call_id if isinstance(call_id, str) and call_id else f"call_{index + 1}",
        name=name,
        arguments=arguments,
    )


def _usage(raw: object) -> TokenUsage:
    """Map Anthropic usage categories; missing categories stay ``0``.

    In the Messages API ``input_tokens`` excludes cache reads and cache
    creations: both are additional billable prompt categories. The normalized
    prompt total therefore adds all three, while ``cached_tokens`` stays the
    cache-read subset so it can never exceed the prompt total.
    """
    if not isinstance(raw, dict):
        return TokenUsage()
    usage = cast(dict[str, object], raw)
    cache_read = _count(usage.get("cache_read_input_tokens"))
    prompt_tokens = (
        _count(usage.get("input_tokens"))
        + cache_read
        + _count(usage.get("cache_creation_input_tokens"))
    )
    return TokenUsage(
        prompt_tokens=prompt_tokens,
        cached_tokens=cache_read,
        output_tokens=_count(usage.get("output_tokens")),
    )


def _count(value: object) -> int:
    """Read a non-negative integer token count, defaulting to zero."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)


__all__ = [
    "ANTHROPIC_VERSION",
    "DEFAULT_MAX_TOKENS",
    "MESSAGES_SUFFIX",
    "REQUEST_TIMEOUT_SECONDS",
    "MessagesResponse",
    "build_messages_body",
    "classify_status",
    "messages_url",
    "parse_messages_response",
]
