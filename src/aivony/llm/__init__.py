"""The only auditable path from pipeline roles to language models.

Public surface: provider resolution, the real OpenAI-compatible client, the
offline mock, the shared prompt hash, and the ``make_client`` factory.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from ..types import AppConfig, LLMCall, LLMRequest, LLMResponse
from .gateway import LLMClient, LLMError, OpenAICompatibleClient, prompt_hash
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

ENV_MOCK_RESPONSES = "AIVONY_MOCK_RESPONSES"


def make_client(
    config: AppConfig,
    *,
    mock: bool,
    responses_path: Path | None = None,
    call_sink: Callable[[LLMCall], None] | None = None,
) -> LLMClient:
    """Build the real or mock client without reading a provider key in mock mode.

    Mock responses come from ``responses_path``, then ``AIVONY_MOCK_RESPONSES``,
    then the repository's ``tests/fixtures/mock_responses.json`` when present.
    """

    if not mock:
        return OpenAICompatibleClient(config, call_sink=call_sink)

    path = responses_path if responses_path is not None else _default_mock_responses_path()
    responses = load_mock_responses(path) if path is not None else {}
    return MockLLMClient(responses, call_sink=call_sink)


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
    "ResolvedProvider",
    "Tier",
    "TokenUsage",
    "attempt_cost",
    "entry_cost",
    "load_mock_responses",
    "load_pricing_table",
    "load_provider_section",
    "make_client",
    "prompt_hash",
    "resolve_pricing_path",
    "resolve_provider",
    "resolve_provider_config",
    "structured_output_mode",
    "validate_capabilities",
]
