"""The only auditable path from pipeline roles to language models.

Public surface: provider resolution, the real OpenAI-compatible client, the
offline mock, the shared prompt hash, and the ``make_client`` factory.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from ..types import (
    MAX_REASONING_CHARS_PER_ARTIFACT,
    MAX_REASONING_CHARS_PER_CALL,
    REASONING_SCHEMA_VERSION,
    AppConfig,
    LLMCall,
    LLMRequest,
    LLMResponse,
    ReasoningArtifact,
    ReasoningCall,
)
from .cache import CacheEntry, ResponseCache
from .gateway import LLMClient, LLMError, OpenAICompatibleClient, prompt_hash
from .limiter import QuotaExceeded, QuotaRemaining, RateLimiter
from .mock import MockLLMClient, load_mock_responses
from .pricing import (
    ENV_PRICING,
    PriceEntry,
    PricingAlias,
    PricingError,
    PricingTable,
    Tier,
    TokenUsage,
    attempt_cost,
    entry_cost,
    load_pricing_table,
    resolve_pricing_path,
)
from .providers import (
    ProviderConfigError,
    ProviderKeyError,
    ProviderSection,
    ResolvedProvider,
    load_provider_section,
    resolve_provider,
    resolve_provider_config,
    structured_output_mode,
    validate_capabilities,
)
from .reasoning import extract_reasoning, truncate_reasoning

ENV_MOCK_RESPONSES = "AIVONY_MOCK_RESPONSES"


def make_client(
    config: AppConfig,
    *,
    mock: bool,
    responses_path: Path | None = None,
    call_sink: Callable[[LLMCall], None] | None = None,
    cache: ResponseCache | None = None,
    limiter: RateLimiter | None = None,
    use_cache: bool = True,
) -> LLMClient:
    """Build the real or mock client without reading a provider key in mock mode.

    Mock responses come from ``responses_path``, then ``AIVONY_MOCK_RESPONSES``,
    then the repository's ``tests/fixtures/mock_responses.json`` when present.
    The real client gets the response cache and the rate limiter, both rooted at
    the configured data root; the mock client never uses either. ``use_cache``
    set to ``False`` bypasses the cache entirely: nothing is created, read, or
    written, and the client is told not to auto-create it from ``data_root``.
    """

    if not mock:
        data_root = _data_root(config)
        real_cache: ResponseCache | None = None
        if use_cache:
            real_cache = cache if cache is not None else ResponseCache.under_data_root(data_root)
            _ = real_cache.prune()
        real_limiter = limiter if limiter is not None else RateLimiter(data_root)
        return OpenAICompatibleClient(
            config,
            call_sink=call_sink,
            cache=real_cache,
            limiter=real_limiter,
            use_cache=use_cache,
        )

    path = responses_path if responses_path is not None else _default_mock_responses_path()
    responses = load_mock_responses(path) if path is not None else {}
    return MockLLMClient(responses, call_sink=call_sink)


def _data_root(config: AppConfig) -> Path:
    """Resolve the data root with the same precedence as the service."""
    value = config.data_root or os.environ.get("AIVONY_DATA_ROOT") or "~/.aivony"
    return Path(value).expanduser()


def _default_mock_responses_path() -> Path | None:
    env_path = os.environ.get(ENV_MOCK_RESPONSES, "").strip()
    if env_path:
        return Path(env_path).expanduser()

    candidate = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "mock_responses.json"
    if candidate.is_file():
        return candidate
    return None


__all__ = [
    "ENV_PRICING",
    "MAX_REASONING_CHARS_PER_ARTIFACT",
    "MAX_REASONING_CHARS_PER_CALL",
    "REASONING_SCHEMA_VERSION",
    "CacheEntry",
    "LLMCall",
    "LLMClient",
    "LLMError",
    "LLMRequest",
    "LLMResponse",
    "MockLLMClient",
    "OpenAICompatibleClient",
    "PriceEntry",
    "PricingAlias",
    "PricingError",
    "PricingTable",
    "ProviderConfigError",
    "ProviderKeyError",
    "ProviderSection",
    "QuotaExceeded",
    "QuotaRemaining",
    "RateLimiter",
    "ReasoningArtifact",
    "ReasoningCall",
    "ResolvedProvider",
    "ResponseCache",
    "Tier",
    "TokenUsage",
    "attempt_cost",
    "entry_cost",
    "extract_reasoning",
    "load_mock_responses",
    "load_pricing_table",
    "load_provider_section",
    "make_client",
    "prompt_hash",
    "resolve_pricing_path",
    "resolve_provider",
    "resolve_provider_config",
    "structured_output_mode",
    "truncate_reasoning",
    "validate_capabilities",
]
