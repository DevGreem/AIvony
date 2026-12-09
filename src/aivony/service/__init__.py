"""Service layer: configuration, preflight, and the per-paper review run."""

from __future__ import annotations

from aivony.types import RunHistoryEntry

from .config import config_hash, load_app_config, resolve_config_path, validate_app_config
from .errors import (
    AivonyError,
    ConfigError,
    PaperFailure,
    PreflightError,
    ValidationFailure,
    format_error,
)
from .history import DefaultRunHistory
from .preflight import (
    DoctorCheck,
    DoctorReport,
    PlanPaper,
    PlanReport,
    doctor,
    plan,
)
from .reasoning import ReasoningRecorder
from .release_held import ReleaseHeldService, ReleaseResult
from .review_service import PaperResult, ReviewService, RunResult

__all__ = [
    "AivonyError",
    "ConfigError",
    "DefaultRunHistory",
    "DoctorCheck",
    "DoctorReport",
    "PaperFailure",
    "PaperResult",
    "PlanPaper",
    "PlanReport",
    "PreflightError",
    "ReasoningRecorder",
    "ReleaseHeldService",
    "ReleaseResult",
    "ReviewService",
    "RunHistoryEntry",
    "RunResult",
    "ValidationFailure",
    "config_hash",
    "doctor",
    "format_error",
    "load_app_config",
    "plan",
    "resolve_config_path",
    "validate_app_config",
]
