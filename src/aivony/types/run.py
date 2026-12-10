"""Run configuration, persisted records, and gateway request/response models."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Final, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import EvidenceTier, IsolationTier, PaperStatus, Role

_BASE_URL_ERROR: Final[str] = "base_url must use https; http is allowed only for loopback hosts"
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})
MAX_RUN_NAME_CHARS: Final[int] = 80


def normalize_run_name(value: str | None) -> str | None:
    """Trim an optional run label and reject names that cannot be displayed.

    An empty or whitespace-only value means "no name". The original text is
    kept otherwise: no slug, transliteration, or case folding.

    Raises:
        ValueError: if the trimmed name exceeds ``MAX_RUN_NAME_CHARS`` or
            contains a C0 control character.
    """
    if value is None:
        return None
    name = value.strip()
    if not name:
        return None
    if len(name) > MAX_RUN_NAME_CHARS:
        raise ValueError(f"run name must be at most {MAX_RUN_NAME_CHARS} characters")
    if any(ord(char) < 32 for char in name):
        raise ValueError("run name must not contain control characters")
    return name


def elapsed_ms(started_at: str | None, ended_at: str | None) -> int | None:
    """Return ``max(0, ended_at - started_at)`` in milliseconds.

    ``None`` is returned when either timestamp is missing, unparseable, or
    cannot be subtracted (for example one naive and one timezone-aware
    timestamp), so a renderer never fabricates a measured zero for a paper
    that did not finish.
    """
    if started_at is None or ended_at is None:
        return None
    try:
        start = datetime.fromisoformat(started_at)
        end = datetime.fromisoformat(ended_at)
        delta = end - start
    except (TypeError, ValueError):
        return None
    return max(0, int(delta.total_seconds() * 1000))


class ProviderConfig(BaseModel):
    """One OpenAI-compatible provider endpoint."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    base_url: str
    api_key_env: str
    # Wire format discriminator. ``openai`` keeps the existing
    # ``POST /chat/completions`` transport; ``anthropic`` selects the Messages
    # API (``POST {base_url}/messages``) with ``x-api-key``.
    api_format: Literal["openai", "anthropic"] = "openai"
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
    # Optional provider rate limits. ``None`` means the limit is unknown and is
    # not enforced; the limiter then behaves exactly as before this feature.
    # The short names are canonical; the long names are accepted as aliases so
    # an explicit config can read naturally.
    rpm: int | None = Field(
        default=None,
        validation_alias=AliasChoices("rpm", "requests_per_minute"),
    )
    tpm: int | None = Field(
        default=None,
        validation_alias=AliasChoices("tpm", "tokens_per_minute"),
    )
    rpd: int | None = Field(
        default=None,
        validation_alias=AliasChoices("rpd", "requests_per_day"),
    )

    @field_validator("rpm", "tpm", "rpd")
    @classmethod
    def _positive_limit(cls, value: int | None) -> int | None:
        """Reject a non-positive rate limit instead of silently disabling it."""
        if value is not None and value <= 0:
            raise ValueError("rate limits must be positive when set")
        return value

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
    # Fraction of the provider context a request may use before the paper is
    # considered too long. 0.9 keeps room for provider-side overhead.
    too_long_threshold: float = 0.9

    @field_validator("too_long_threshold")
    @classmethod
    def _valid_threshold(cls, value: float) -> float:
        """Keep the too-long threshold in the (0, 1] interval."""
        if not 0.0 < value <= 1.0:
            raise ValueError("too_long_threshold must be greater than 0 and at most 1")
        return value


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
    name: str | None = None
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
    resolve_enabled: bool = False
    allow_in_repo: bool = False
    too_long_policy: str = "stop"
    budget: Budget = Budget()
    input_hashes: dict[str, str] = {}
    started_at: str
    ended_at: str | None = None

    @field_validator("name")
    @classmethod
    def _valid_run_name(cls, value: str | None) -> str | None:
        """Trim the label and reject control characters or an overlong name."""
        return normalize_run_name(value)


class RunLogVersions(BaseModel):
    """The versions that identify the code and policy behind a run log."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str
    pipeline_version: str
    policy_version: str
    prompt_version: str


class RunLogProvider(BaseModel):
    """A provider entry without its key variable or endpoint credentials."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    tier: Literal["free", "paid"] = "free"
    supports_json: bool = True
    supports_json_schema: bool = False
    max_context: int = 128000


class RunLogRole(BaseModel):
    """The provider and model assigned to one role."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: str
    model: str | None = None


class RunLogTokens(BaseModel):
    """Token usage categories recorded for one provider attempt."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt: int = 0
    cached: int = 0
    output: int = 0
    reasoning: int = 0
    image: int = 0


class RunLogCall(BaseModel):
    """One model attempt as stored in ``model_calls``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    call_id: str
    paper_id: str | None = None
    role: str
    provider_id: str
    configured_model: str | None = None
    returned_model: str | None = None
    prompt_hash: str
    tokens: RunLogTokens = RunLogTokens()
    finish_reason: str | None = None
    failure_class: str | None = None
    latency_ms: int = 0
    retry_count: int = 0
    http_status: int | None = None
    cost_free_usd: float | None = None
    cost_paid_usd: float | None = None
    created_at: str


class RunLogPaper(BaseModel):
    """One per-paper record as stored in ``papers``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    paper_id: str
    title: str | None = None
    status: str
    failure_reason: str | None = None
    validation_status: str | None = None
    started_at: str
    ended_at: str | None = None
    elapsed_ms: int | None = None
    cost_usd: float | None = None


class RunLogSummarizer(BaseModel):
    """How the collection-summary prose was produced."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["model", "deterministic_fallback", "not_called"]
    reason: str | None = None


class RunLogSummary(BaseModel):
    """Publication status of the collection summary."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["ok", "not_assessed", "failed"]
    reason: str | None = None
    summarizer: RunLogSummarizer


class RunLogTotals(BaseModel):
    """Aggregated run counters and token/cost totals.

    A cost total is ``None`` (unavailable) when at least one contributing record
    has no measured price; it is never a silently partial sum.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    papers: int = 0
    published: int = 0
    failed: int = 0
    calls: int = 0
    tokens: RunLogTokens = RunLogTokens()
    cost_free_usd: float | None = None
    cost_paid_usd: float | None = None
    cost_usd: float | None = None


class RunLog(BaseModel):
    """The auditable ``run_log.json`` projection of a run database."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    name: str | None = None
    status: str
    versions: RunLogVersions
    git_commit: str
    config_hash: str
    started_at: str
    ended_at: str | None = None
    providers: list[RunLogProvider] = []
    roles: dict[str, RunLogRole] = {}
    calls: list[RunLogCall] = []
    papers: list[RunLogPaper] = []
    summary: RunLogSummary | None = None
    totals: RunLogTotals = RunLogTotals()

    @field_validator("name")
    @classmethod
    def _valid_run_name(cls, value: str | None) -> str | None:
        """Trim the label and reject control characters or an overlong name."""
        return normalize_run_name(value)


class LLMToolCall(BaseModel):
    """One function call requested by the model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    name: str
    # Raw JSON as returned by the provider; the inspector validates it.
    arguments: str = "{}"


class LLMToolSpec(BaseModel):
    """One closed function tool offered to the model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    description: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict[str, Any])


class LLMImage(BaseModel):
    """One image content part with provenance but no filesystem path.

    The base64 payload is sent to the provider; the hash identifies it in the
    prompt hash, the call record, and the stored span. It is never serialized
    to a dossier, event, or log.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    mime_type: str = Field(min_length=1)
    data_base64: str = Field(min_length=1)
    sha256: str = Field(min_length=1)


class LLMMessage(BaseModel):
    """One chat message sent to a provider."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    # Empty unless this assistant message requested tools. The defaults are
    # excluded from the prompt hash so tool-free prompts keep their old hash.
    tool_calls: list[LLMToolCall] = []
    tool_call_id: str | None = None
    # Optional image content part for vision requests. ``None`` is excluded
    # from the prompt hash, so text-only prompts keep their historical hash.
    image: LLMImage | None = None

    @model_validator(mode="after")
    def _image_only_on_user_messages(self) -> LLMMessage:
        """Reject an image attached to a non-user chat message."""
        if self.image is not None and self.role != "user":
            raise ValueError("an image content part is only allowed on a user message")
        return self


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
    # ``None`` keeps the historical prompt hash unchanged; an empty list is an
    # explicit "no tools" and is not used by the pipeline.
    tools: list[LLMToolSpec] | None = None
    tool_choice: str | None = None


class ExecutionRecord(BaseModel):
    """One bounded code execution recorded in the run store."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    execution_id: str
    run_id: str
    paper_id: str
    command: str
    isolation_tier: IsolationTier
    exit_code: int | None = None
    duration_ms: int = 0
    input_hash: str
    output_hash: str | None = None
    failure_class: str | None = None
    output_summary: str = ""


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
    tool_calls: list[LLMToolCall] = []
    # Normalized reasoning trace. It is optional metadata: it is excluded from
    # the prompt hash and never stored in ``LLMCall``, the debug log, or errors.
    reasoning: str = ""
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    finish_reason: str = "stop"
    provider_model_version: str
    latency_ms: int
    call: LLMCall


class RunHistoryEntry(BaseModel):
    """One published run discovered under the output root.

    The entry is built from the published files only: it never comes from
    SQLite and never carries prompt text, a key, or a provider payload. It is
    shared by the service that scans the tree and the UI that lists it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: str
    name: str | None = None
    out_dir: str
    status: str
    paper_count: int
    created_at: str
    elapsed_ms: int | None = None
    has_run_log: bool = False
    has_index: bool = False
    has_collection_summary: bool = False

    @field_validator("name")
    @classmethod
    def _valid_run_name(cls, value: str | None) -> str | None:
        """Trim the label and reject control characters or an overlong name."""
        return normalize_run_name(value)
