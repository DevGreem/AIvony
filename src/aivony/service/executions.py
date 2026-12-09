"""Build and serialize the per-paper execution artifact.

The artifact is an additive, read-only view of the bounded code executions the
optional inspector recorded for one paper. The builder maps the inspector
outcome to the frozen JSON contract, clips every field to its cap, and never
opens SQLite or reads a path outside the paper folder.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path
from typing import Any, Final, cast

from aivony.inspect import TOOL_RUN_CODE
from aivony.types import (
    MAX_EXECUTION_CODE_CHARS,
    MAX_EXECUTION_ENTRIES,
    MAX_EXECUTION_OUTPUT_CHARS,
    MAX_EXECUTION_OUTPUT_LINES,
    ExecutionArtifact,
    ExecutionEntry,
    ExecutionRecord,
)

EXECUTION_ARTIFACT_FILENAME: Final[str] = "executions.json"


def build_execution_artifact(
    *,
    run_id: str,
    paper_id: str,
    paper_dir: Path,
    executions: list[ExecutionRecord],
    audit: list[dict[str, Any]],
) -> ExecutionArtifact | None:
    """Build one paper's execution artifact, or ``None`` without executions.

    The audited ``file`` argument of each ``run_code`` call is preferred. When
    the audit trail does not carry it, the script name is parsed from the
    recorded command. An unreadable or unsafe source leaves ``code`` as
    ``None`` instead of guessing a path.
    """
    if not executions:
        return None
    audited_files = _audited_files(audit)
    entries: list[ExecutionEntry] = []
    for record in executions[:MAX_EXECUTION_ENTRIES]:
        file = audited_files.get(record.execution_id) or _file_from_command(record.command)
        code, code_truncated = _read_code(paper_dir, file)
        output, output_truncated = _clip_output(record.output_summary)
        succeeded = record.failure_class is None and record.exit_code == 0
        entries.append(
            ExecutionEntry(
                execution_id=record.execution_id,
                file=file,
                command=record.command,
                isolation_tier=record.isolation_tier.value,
                exit_code=record.exit_code,
                duration_ms=record.duration_ms,
                failure_class=record.failure_class,
                outcome="succeeded" if succeeded else "failed",
                output=output,
                output_truncated=output_truncated,
                code=code,
                code_truncated=code_truncated,
            )
        )
    return ExecutionArtifact(
        run_id=run_id,
        paper_id=paper_id,
        truncated=len(executions) > MAX_EXECUTION_ENTRIES,
        executions=entries,
    )


def execution_artifact_json(artifact: ExecutionArtifact) -> str:
    """Serialize an execution artifact with the frozen JSON contract."""
    return json.dumps(artifact.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n"


def _audited_files(audit: list[dict[str, Any]]) -> dict[str, str]:
    """Map each audited ``run_code`` execution ID to its paper-relative file."""
    files: dict[str, str] = {}
    for entry in audit:
        if entry.get("name") != TOOL_RUN_CODE:
            continue
        execution_id = entry.get("execution_id")
        arguments = entry.get("arguments")
        if not isinstance(execution_id, str) or not execution_id.strip():
            continue
        if not isinstance(arguments, dict):
            continue
        file = cast(dict[str, Any], arguments).get("file")
        if isinstance(file, str) and file.strip():
            files[execution_id] = file.strip()
    return files


def _file_from_command(command: str) -> str | None:
    """Fallback: return the script token of a recorded sandbox command."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        return None
    for token in tokens:
        if Path(token).suffix.lower() in {".py", ".r"}:
            return token
    return None


def _read_code(paper_dir: Path, file: str | None) -> tuple[str | None, bool]:
    """Read one visible source file safely and clip it to the code cap."""
    if file is None:
        return None, False
    try:
        base = paper_dir.resolve()
        candidate = (base / file).resolve()
    except (OSError, RuntimeError):
        return None, False
    if candidate != base and base not in candidate.parents:
        return None, False
    try:
        if not candidate.is_file():
            return None, False
        raw = candidate.read_bytes()
    except OSError:
        return None, False
    text = raw.decode("utf-8", errors="replace")
    if len(text) > MAX_EXECUTION_CODE_CHARS:
        return text[:MAX_EXECUTION_CODE_CHARS], True
    return text, False


def _clip_output(summary: str) -> tuple[str, bool]:
    """Clip a recorded output summary by lines first, then by characters."""
    text = summary
    truncated = False
    lines = text.splitlines(keepends=True)
    if len(lines) > MAX_EXECUTION_OUTPUT_LINES:
        text = "".join(lines[:MAX_EXECUTION_OUTPUT_LINES])
        truncated = True
    if len(text) > MAX_EXECUTION_OUTPUT_CHARS:
        text = text[:MAX_EXECUTION_OUTPUT_CHARS]
        truncated = True
    return text, truncated


__all__ = [
    "EXECUTION_ARTIFACT_FILENAME",
    "build_execution_artifact",
    "execution_artifact_json",
]
