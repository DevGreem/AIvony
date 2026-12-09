"""The additive execution artifact published beside a paper dossier.

The artifact is a bounded, read-only view of the code executions the optional
inspector recorded for one paper. Its JSON shape is a frozen contract shared
with the browser UI and the run-history reader, so the field names and the
caps live here rather than in the service layer.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

EXECUTION_ARTIFACT_SCHEMA_VERSION: Final[str] = "execution-artifact-v1"
MAX_EXECUTION_ENTRIES: Final[int] = 100
MAX_EXECUTION_OUTPUT_LINES: Final[int] = 20
MAX_EXECUTION_OUTPUT_CHARS: Final[int] = 4_000
MAX_EXECUTION_CODE_CHARS: Final[int] = 20_000


class ExecutionEntry(BaseModel):
    """One bounded code execution as exposed by the artifact."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    execution_id: str
    file: str | None = None
    command: str
    isolation_tier: str
    exit_code: int | None = None
    duration_ms: int = 0
    failure_class: str | None = None
    outcome: Literal["succeeded", "failed"]
    output: str = ""
    output_truncated: bool = False
    code: str | None = None
    code_truncated: bool = False


class ExecutionArtifact(BaseModel):
    """The versioned execution artifact for one paper."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = EXECUTION_ARTIFACT_SCHEMA_VERSION
    run_id: str
    paper_id: str
    truncated: bool = False
    executions: list[ExecutionEntry] = []
