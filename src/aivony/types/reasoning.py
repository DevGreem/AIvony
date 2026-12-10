"""Normalized, bounded reasoning traces captured from provider responses.

A provider may expose its internal reasoning as free text. These models are the
shared contract between the gateway that captures it, the service that writes
it, and the UI that renders it. The types are immutable and reject unknown
fields so an artifact written by one version stays readable by the next.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

REASONING_SCHEMA_VERSION: Final[str] = "1.0"
# A single call is capped low enough to keep one provider response bounded; the
# whole artifact gets a second, higher cap so a long run stays writable.
MAX_REASONING_CHARS_PER_CALL: Final[int] = 64_000
MAX_REASONING_CHARS_PER_ARTIFACT: Final[int] = 1_000_000


class ReasoningCall(BaseModel):
    """The reasoning text captured for one provider call."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    call_id: str
    role: str
    provider_id: str
    model: str | None = None
    created_at: str
    reasoning: str
    reasoning_tokens: int = 0
    truncated: bool = False


class ReasoningArtifact(BaseModel):
    """The reasoning traces of one run, optionally scoped to one paper."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = REASONING_SCHEMA_VERSION
    run_id: str
    paper_id: str | None = None
    truncated: bool = False
    calls: list[ReasoningCall] = Field(  # pyright: ignore[reportUnknownVariableType]
        default_factory=list
    )


class ReasoningProgress(BaseModel):
    """One live reasoning event from a running review."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["reasoning"] = "reasoning"
    run_id: str
    paper_id: str | None = None
    call: ReasoningCall


ProgressSink = Callable[[ReasoningProgress], None]
