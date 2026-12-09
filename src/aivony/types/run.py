"""Run configuration, persisted records, and gateway request/response models."""

from __future__ import annotations

from typing import Any, Final, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, field_validator

from .enums import EvidenceTier, PaperStatus, Role

_BASE_URL_ERROR: Final[str] = "base_url must use https; http is allowed only for loopback hosts"
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})


class ProviderConfig(BaseModel):
    """One OpenAI-compatible provider endpoint."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    base_url: str
    api_key_env: str
    tier: Literal["free", "paid"] = "free"
    supports_vision: bool = False
    supports_json: bool = True
    # Opt-in strict structured output (``response_format`` ``json_schema``).
    # It is separate from ``supports_json`` (JSON object mode) because many
    # OpenAI-compatible endpoints accept the latter but reject the former.
    supports_json_schema: bool = False
    supports_tools: bool = False
    max_context: int = 128000
    max_output_tokens: int | None = None

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        """Reject cleartext remote endpoints and malformed URLs."""
        try:
            parts = urlsplit(value)
            hostname = parts.hostname
        except ValueError as exc:
            raise ValueError(_BASE_URL_ERROR) from exc
        if parts.scheme not in {"http", "https"}:
            raise ValueError(_BASE_URL_ERROR)
        if not hostname:
            raise ValueError(_BASE_URL_ERROR)
        if parts.scheme == "http" and hostname not in _LOOPBACK_HOSTS:
            raise ValueError(_BASE_URL_ERROR)
        return value


class RoleConfig(BaseModel):
    """Provider and optional model assigned to one role."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: str
    model: str | None = None


class Caps(BaseModel):
    """Per-paper and per-role hard caps."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claims_per_paper: int = 12
    vision_calls_per_paper: int = 3
    reviewer_tool_calls: int = 4
    inspector_tool_calls: int = 12
    data_checks_per_paper: int = 2
    preview_rows: int = 5
    preview_chars: int = 2000


class Budget(BaseModel):
    """Request, cost, and time budget for a run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_requests: int | None = None
    budget_usd: float | None = None
    deadline_seconds: int | None = None


class AppConfig(BaseModel):
    """Effective application configuration after merging TOML and defaults."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    providers: list[ProviderConfig] = []
    roles: dict[Role, RoleConfig] = {}
    default_provider: str | None = None
    caps: Caps = Caps()
    budget: Budget = Budget()
    data_root: str | None = None
    out_root: str | None = None
    manifest_path: str | None = None
    execution_policy: str = "disabled"
    vision_enabled: bool = False


class FileRecord(BaseModel):
    """One input file of a paper after classification."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    path: str
    name: str
    sha256: str
    material_type: str | None = None
    label: str = "unknown"
    tier: EvidenceTier = EvidenceTier.NONE
    visible: bool = True
    reason: str | None = None


class PaperRecord(BaseModel):
    """Per-paper run record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    paper_id: str
    title: str | None = None
    status: PaperStatus
    failure_reason: str | None = None
    sections_not_assessed: list[str] = []
    started_at: str
    ended_at: str | None = None
    cost_usd: float | None = None
    validation_status: str | None = None


class RunManifest(BaseModel):
    """Provenance record written once per run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    schema_version: str
    pipeline_version: str
    policy_version: str
    prompt_version: str
    git_commit: str
    config_hash: str
    manifest_path: str | None = None
    providers: list[ProviderConfig] = []
    roles: dict[Role, RoleConfig] = {}
    execution_consent: str = "disabled"
    vision_enabled: bool = False
    allow_in_repo: bool = False
    too_long_policy: str = "stop"
    budget: Budget = Budget()
    input_hashes: dict[str, str] = {}
    started_at: str
    ended_at: str | None = None


class LLMMessage(BaseModel):
    """One chat message sent to a provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Literal["system", "user", "assistant"]
    content: str


class LLMRequest(BaseModel):
    """A gateway request independent of any provider SDK."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    messages: list[LLMMessage]
    response_schema: dict[str, Any] | None = None
    temperature: float = 0.0
    max_output_tokens: int | None = None
    run_id: str | None = None
    paper_id: str | None = None
    quarantine_texts: list[str] = []


class LLMCall(BaseModel):
    """Normalized record of one provider attempt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    call_id: str
    run_id: str | None = None
    paper_id: str | None = None
    role: Role
    provider_id: str
    configured_model: str | None = None
    provider_model_version: str | None = None
    prompt_hash: str
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    image_tokens: int = 0
    finish_reason: str | None = None
    error_class: str | None = None
    latency_ms: int = 0
    retry_count: int = 0
    http_status: int | None = None
    # ``None`` means "no price is known", never a measured zero. A zero means
    # the call really cost nothing: a free tier, a cache hit, or zero usage.
    cost_free_usd: float | None = None
    cost_paid_usd: float | None = None
    cache_hit: bool = False
    created_at: str


class LLMResponse(BaseModel):
    """A normalized provider response plus its call record."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    data: dict[str, Any] | None = None
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    finish_reason: str = "stop"
    provider_model_version: str
    latency_ms: int
    call: LLMCall
