"""Data and code inspection: deterministic checks, sandbox, tools, and inspector."""

from __future__ import annotations

from .apply import apply_checks
from .checks import NO_TEMPLATE_ID, TEMPLATE_IDS, not_run_checks, run_checks
from .inspector import EXECUTION_TEMPLATE_ID, InspectorOutcome, run_inspector
from .sandbox import (
    FAILURE_CLASSES,
    Sandbox,
    SandboxResult,
    detect_isolation_tier,
    execution_id_for,
    redact_secrets,
)
from .tools import (
    TOOL_FETCH_RESOURCE,
    TOOL_READ_DATA_SLICE,
    TOOL_RUN_CODE,
    ToolContext,
    ToolOutcome,
    closed_tool_specs,
    execute_tool,
)
from .vision import (
    VISION_CALL_CAP,
    VisionAttempt,
    VisionOutcome,
    VisionResult,
    VisionTranscription,
    VisionTranscriptionPayload,
    transcribe_vision_needs,
)

__all__ = [
    "EXECUTION_TEMPLATE_ID",
    "FAILURE_CLASSES",
    "NO_TEMPLATE_ID",
    "TEMPLATE_IDS",
    "TOOL_FETCH_RESOURCE",
    "TOOL_READ_DATA_SLICE",
    "TOOL_RUN_CODE",
    "VISION_CALL_CAP",
    "InspectorOutcome",
    "Sandbox",
    "SandboxResult",
    "ToolContext",
    "ToolOutcome",
    "VisionAttempt",
    "VisionOutcome",
    "VisionResult",
    "VisionTranscription",
    "VisionTranscriptionPayload",
    "apply_checks",
    "closed_tool_specs",
    "detect_isolation_tier",
    "execute_tool",
    "execution_id_for",
    "not_run_checks",
    "redact_secrets",
    "run_checks",
    "run_inspector",
    "transcribe_vision_needs",
]
