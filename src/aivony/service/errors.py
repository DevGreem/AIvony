"""Typed application errors that always carry a problem, cause, and fix.

The CLI never prints a traceback for these errors (unless ``--debug`` is
passed): each one explains what failed, why, and what the user can do next.
Messages are composed by the application and never include provider keys or
paper body text.
"""

from __future__ import annotations

from typing import ClassVar


class AivonyError(Exception):
    """A user-facing failure with an actionable explanation and exit code."""

    problem: str
    cause: str
    fix: str
    exit_code: int
    default_exit_code: ClassVar[int] = 1

    def __init__(
        self,
        problem: str,
        *,
        cause: str = "",
        fix: str = "",
        exit_code: int | None = None,
    ) -> None:
        self.problem = problem
        self.cause = cause
        self.fix = fix
        self.exit_code = self.default_exit_code if exit_code is None else exit_code
        super().__init__(problem)


class ConfigError(AivonyError):
    """The configuration file is missing, malformed, or inconsistent."""

    default_exit_code = 2


class PreflightError(AivonyError):
    """The environment or the input folder cannot start a run."""

    default_exit_code = 2


class PaperFailure(AivonyError):
    """At least one paper failed while the run continued."""

    default_exit_code = 3


class ValidationFailure(AivonyError):
    """A dossier was withheld because validation failed."""

    default_exit_code = 4


class RunCancelled(BaseException):
    """The user stopped the run at a safe point."""


def format_error(error: BaseException) -> str:
    """Render an error as problem, cause, and fix without a traceback.

    Unexpected exceptions fall back to their type and message; the message is
    the one the application built, never a provider payload or a key.
    """
    if isinstance(error, AivonyError):
        lines: list[str] = [f"Problem: {error.problem}"]
        if error.cause.strip():
            lines.append(f"Cause: {error.cause}")
        if error.fix.strip():
            lines.append(f"Fix: {error.fix}")
        return "\n".join(lines)
    message = str(error).strip()
    label = type(error).__name__
    return f"Problem: {label}: {message}" if message else f"Problem: {label}"


__all__ = [
    "AivonyError",
    "ConfigError",
    "PaperFailure",
    "PreflightError",
    "RunCancelled",
    "ValidationFailure",
    "format_error",
]
