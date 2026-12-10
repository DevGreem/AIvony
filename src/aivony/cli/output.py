"""stdout/stderr separation and error rendering for the CLI.

Machine-readable JSON goes to stdout and progress to stderr, so ``--json``
always leaves a single parseable document on stdout. Error output carries the
problem, cause, and fix; a traceback is printed only in debug mode.
"""

from __future__ import annotations

import json
import traceback
from collections.abc import Mapping
from typing import Any

import typer

from aivony.service.errors import AivonyError, format_error


def emit_json(payload: Mapping[str, Any]) -> None:
    """Write one JSON document to stdout."""
    typer.echo(json.dumps(dict(payload), indent=2, ensure_ascii=False))


def format_elapsed_ms(value: int | None) -> str:
    """Render milliseconds as ``842 ms``, ``12.3 s``, or ``1m 02s``.

    ``None`` is a run or paper that did not measure its duration; it is
    rendered as ``unavailable``, never as a fabricated zero. The arithmetic is
    integer-only to keep the text deterministic across platforms.
    """
    if value is None:
        return "unavailable"
    if value < 1000:
        return f"{value} ms"
    seconds, millis = divmod(value, 1000)
    if value < 60_000:
        tenths = millis // 100
        return f"{seconds}.{tenths} s"
    minutes, remainder = divmod(value, 60_000)
    return f"{minutes}m {remainder // 1000:02d}s"


def progress(message: str) -> None:
    """Write a progress line to stderr."""
    typer.echo(message, err=True)


def print_error(
    error: BaseException,
    *,
    debug: bool = False,
    as_json: bool = False,
) -> None:
    """Render an error without a traceback (unless debug) and without keys."""
    if as_json:
        emit_json({"ok": False, "error": _error_payload(error)})
        return
    typer.echo(format_error(error), err=True)
    if debug:
        typer.echo(
            "".join(traceback.format_exception(type(error), error, error.__traceback__)),
            err=True,
        )


def error_payload(error: BaseException) -> dict[str, Any]:
    """Return a JSON-ready error object."""
    return _error_payload(error)


def _error_payload(error: BaseException) -> dict[str, Any]:
    """Build the machine-readable error description."""
    if isinstance(error, AivonyError):
        return {
            "problem": error.problem,
            "cause": error.cause,
            "fix": error.fix,
            "exit_code": error.exit_code,
        }
    return {
        "problem": format_error(error),
        "cause": "",
        "fix": "",
        "exit_code": 1,
    }


__all__ = ["emit_json", "error_payload", "format_elapsed_ms", "print_error", "progress"]
