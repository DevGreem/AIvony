"""Deterministic, offline test double keyed by prompt hash.

Recorded responses are the JSON objects a model would return. For structured
requests the object is exposed as ``LLMResponse.data`` and its canonical JSON
as ``LLMResponse.text``; for text requests a ``{"text": "..."}`` object works
the same way. The mock never imports a network transport at call time.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import uuid4

from ..types import LLMCall, LLMRequest, LLMResponse, Role
from .gateway import LLMError, prompt_hash

MODEL_NAME = "mock"
FAILURE_UNRECORDED_PROMPT = "unrecorded_prompt"


class MockLLMClient:
    """A strict, offline client that replays recorded responses by prompt hash."""

    def __init__(
        self,
        responses: Mapping[str, Mapping[str, object]],
        call_sink: Callable[[LLMCall], None] | None = None,
        strict: bool = True,
        reasoning: Mapping[str, str] | None = None,
    ) -> None:
        self._responses: dict[str, dict[str, object]] = {
            key: copy.deepcopy(dict(value)) for key, value in responses.items()
        }
        # Optional reasoning text keyed by prompt hash. It never changes the
        # recorded ``data`` object or the hash that selects it.
        self._reasoning: dict[str, str] = dict(reasoning) if reasoning is not None else {}
        self._call_sink: Callable[[LLMCall], None] | None = call_sink
        self._strict: bool = strict

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Return a recorded response or fail with the unrecorded prompt hash."""

        hash_value = prompt_hash(request, MODEL_NAME)
        recorded = self._responses.get(hash_value)
        recorded_reasoning = self._reasoning.get(hash_value, "")

        if recorded is None:
            call = _build_mock_call(
                role,
                request,
                hash_value,
                error_class=FAILURE_UNRECORDED_PROMPT,
            )
            self._emit(call)
            if self._strict:
                raise LLMError(
                    FAILURE_UNRECORDED_PROMPT,
                    f"no recorded mock response for prompt hash {hash_value}",
                    prompt_hash=hash_value,
                )
            return _mock_response(
                text="",
                data=None,
                finish_reason="mock_miss",
                reasoning=recorded_reasoning,
                call=call,
            )

        payload = copy.deepcopy(recorded)
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        call = _build_mock_call(role, request, hash_value, finish_reason=MODEL_NAME)
        self._emit(call)
        return _mock_response(
            text=text,
            data=payload,
            finish_reason=MODEL_NAME,
            reasoning=recorded_reasoning,
            call=call,
        )

    def _emit(self, call: LLMCall) -> None:
        if self._call_sink is not None:
            self._call_sink(call)


def load_mock_responses(path: Path) -> dict[str, dict[str, object]]:
    """Load a prompt-hash to response-object mapping from JSON."""

    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OSError(f"cannot read mock responses from '{path}': {exc}") from exc

    decoded: object = json.loads(raw_text)
    if not isinstance(decoded, dict):
        raise TypeError(f"mock responses in '{path}' must be a JSON object")

    responses: dict[str, dict[str, object]] = {}
    for key, value in cast(dict[str, object], decoded).items():
        if not key:
            raise ValueError(f"mock responses in '{path}' contain an empty prompt hash")
        if not isinstance(value, dict):
            raise TypeError(f"mock response for prompt hash '{key}' must be a JSON object")
        responses[key] = cast(dict[str, object], value)

    return responses


def _mock_response(
    *,
    text: str,
    data: dict[str, object] | None,
    finish_reason: str,
    reasoning: str,
    call: LLMCall,
) -> LLMResponse:
    return LLMResponse(
        text=text,
        data=data,
        reasoning=reasoning,
        prompt_tokens=0,
        cached_tokens=0,
        output_tokens=0,
        reasoning_tokens=0,
        finish_reason=finish_reason,
        provider_model_version=MODEL_NAME,
        latency_ms=0,
        call=call,
    )


def _build_mock_call(
    role: Role,
    request: LLMRequest,
    prompt_hash_value: str,
    *,
    error_class: str | None = None,
    finish_reason: str | None = None,
) -> LLMCall:
    return LLMCall(
        call_id=uuid4().hex,
        run_id=request.run_id,
        paper_id=request.paper_id,
        role=role,
        provider_id=MODEL_NAME,
        configured_model=MODEL_NAME,
        provider_model_version=MODEL_NAME,
        prompt_hash=prompt_hash_value,
        finish_reason=finish_reason,
        error_class=error_class,
        latency_ms=0,
        retry_count=0,
        http_status=None,
        cost_free_usd=0.0,
        cost_paid_usd=0.0,
        created_at=datetime.now(UTC).isoformat(),
    )
