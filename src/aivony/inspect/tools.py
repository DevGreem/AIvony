"""The closed inspector tool set.

Only three tools exist: ``read_data_slice`` over visible spreadsheet previews,
``fetch_resource`` when an external resolver is explicitly enabled, and
``run_code`` when the user granted execution consent. A path outside the visible
manifest, a quarantined file, an unknown tool, or a disabled feature is a normal
tool error: the loop records it and continues.

Nothing here reads the quarantine store or reaches the network. ``run_code``
delegates to :class:`aivony.inspect.sandbox.Sandbox`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from aivony.parse import ParsedDocument, SheetData
from aivony.types import (
    EvidenceTier,
    ExecutionRecord,
    FileRecord,
    IsolationTier,
    LLMToolSpec,
    ResourceSlice,
)

from .sandbox import (
    FAILURE_MISSING_INPUT,
    FAILURE_SANDBOX_ERROR,
    FAILURE_UNSUPPORTED,
    Sandbox,
    SandboxResult,
    execution_id_for,
)

TOOL_READ_DATA_SLICE: Final[str] = "read_data_slice"
TOOL_FETCH_RESOURCE: Final[str] = "fetch_resource"
TOOL_RUN_CODE: Final[str] = "run_code"

TOOL_NAMES: Final[frozenset[str]] = frozenset(
    {TOOL_READ_DATA_SLICE, TOOL_FETCH_RESOURCE, TOOL_RUN_CODE}
)

_MAX_ROWS: Final[int] = 50
_MAX_COLUMNS: Final[int] = 20
_MAX_CELL_CHARS: Final[int] = 300
_MAX_TOOL_CONTENT: Final[int] = 12000
_MAX_ARGS: Final[int] = 16
_MAX_ARG_CHARS: Final[int] = 200

_READ_DATA_SLICE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "file": {
            "type": "string",
            "description": "Paper-relative path of a visible data file.",
        },
        "sheet": {
            "type": "string",
            "description": "Sheet or data-object name; omit when the file has one.",
        },
        "start_row": {
            "type": "integer",
            "minimum": 1,
            "description": "First data row (1-based, excluding the header).",
        },
        "end_row": {
            "type": "integer",
            "minimum": 1,
            "description": "Last data row (1-based, inclusive).",
        },
        "columns": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Header names to return; omit for every column.",
        },
    },
    "required": ["file"],
}

_FETCH_RESOURCE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "resource_id": {
            "type": "string",
            "description": "Identifier from the paper's resource manifest.",
        }
    },
    "required": ["resource_id"],
}

_RUN_CODE_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "file": {
            "type": "string",
            "description": "Paper-relative path of a visible Python or R file.",
        },
        "args": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Bounded argv passed to the script, without a shell.",
        },
    },
    "required": ["file"],
}


@dataclass(frozen=True, slots=True)
class ToolContext:
    """Everything a tool may touch for one paper."""

    parsed: ParsedDocument
    files: list[FileRecord]
    paper_dir: Path
    run_id: str
    paper_id: str
    allow_exec: bool
    sandbox: Sandbox | None
    resolver_enabled: bool = False
    # Any quarantine record that names a file makes every tool refusal on that
    # file; the quarantine store itself is never passed to a tool.
    quarantined_files: frozenset[str] = frozenset()
    # Bounded catalog slices prepared by the resolver; the tool never fetches.
    resource_slices: dict[str, ResourceSlice] = field(default_factory=dict[str, ResourceSlice])
    max_rows: int = _MAX_ROWS
    max_columns: int = _MAX_COLUMNS


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """The normalized result of one tool call."""

    name: str
    status: str
    content: str
    arguments: dict[str, Any] = field(default_factory=dict[str, Any])
    execution: SandboxResult | None = None
    execution_record: ExecutionRecord | None = None

    @property
    def ok(self) -> bool:
        """Whether the tool completed its request."""
        return self.status == "ok"


def closed_tool_specs(
    *,
    allow_exec: bool,
    resolver_enabled: bool = False,
) -> list[LLMToolSpec]:
    """Return only the tools the run is allowed to offer the model."""
    specs = [
        LLMToolSpec(
            name=TOOL_READ_DATA_SLICE,
            description=(
                "Read a bounded slice of one visible spreadsheet sheet. Only "
                "headers and preview rows already parsed from the paper are visible."
            ),
            parameters=_READ_DATA_SLICE_SCHEMA,
        )
    ]
    if resolver_enabled:
        specs.append(
            LLMToolSpec(
                name=TOOL_FETCH_RESOURCE,
                description=(
                    "Return a bounded catalog slice of an in-scope external resource "
                    "named in the paper. The resolver only reads allowlisted public "
                    "datasets, code, or records and never fetches during the tool call."
                ),
                parameters=_FETCH_RESOURCE_SCHEMA,
            )
        )
    if allow_exec:
        specs.append(
            LLMToolSpec(
                name=TOOL_RUN_CODE,
                description=(
                    "Execute one visible Python or R file inside the sandbox with "
                    "the supplied bounded argv. No shell, no network, no paper "
                    "paths outside the copied file."
                ),
                parameters=_RUN_CODE_SCHEMA,
            )
        )
    return specs


def execute_tool(name: str, raw_arguments: str, context: ToolContext) -> ToolOutcome:
    """Validate and dispatch one tool call without raising into the loop."""
    arguments = _parse_arguments(raw_arguments)
    if arguments is None:
        return _error(name, "invalid_arguments", "arguments must be a JSON object")
    if name == TOOL_READ_DATA_SLICE:
        outcome = _read_data_slice(arguments, context)
    elif name == TOOL_FETCH_RESOURCE:
        outcome = _fetch_resource(arguments, context)
    elif name == TOOL_RUN_CODE:
        outcome = _run_code(arguments, context)
    else:
        return _error(
            name,
            FAILURE_UNSUPPORTED,
            f"unknown tool {name!r}; the inspector only has the closed tool set",
            arguments,
        )
    return outcome


def _read_data_slice(arguments: dict[str, Any], context: ToolContext) -> ToolOutcome:
    """Return a bounded, visible-only slice of one parsed spreadsheet."""
    file = _string(arguments, "file")
    if file is None:
        return _error(TOOL_READ_DATA_SLICE, "invalid_arguments", "file is required", arguments)
    record = _visible_file(context, file)
    if record is None or record.tier is EvidenceTier.NONE:
        return _error(
            TOOL_READ_DATA_SLICE,
            FAILURE_UNSUPPORTED,
            f"{file!r} is not a visible data file",
            arguments,
        )
    if file in context.quarantined_files:
        return _error(
            TOOL_READ_DATA_SLICE,
            FAILURE_UNSUPPORTED,
            f"{file!r} is quarantined and cannot be read",
            arguments,
        )
    sheets = [
        sheet
        for sheet in context.parsed.data_documents
        if sheet.file == file and sheet.error is None
    ]
    requested_sheet = _string(arguments, "sheet")
    if requested_sheet is not None:
        sheets = [sheet for sheet in sheets if sheet.sheet == requested_sheet]
    if not sheets:
        return _error(
            TOOL_READ_DATA_SLICE,
            FAILURE_MISSING_INPUT,
            f"{file!r} has no readable data sheet"
            + ("" if requested_sheet is None else f" named {requested_sheet!r}"),
            arguments,
        )
    sheet = sheets[0]
    columns = _columns(arguments, sheet, context.max_columns)
    if columns is None:
        return _error(
            TOOL_READ_DATA_SLICE,
            "invalid_arguments",
            "columns must name known headers",
            arguments,
        )
    start_raw = _integer(arguments, "start_row")
    end_raw = _integer(arguments, "end_row")
    start = max(1, start_raw or 1)
    available = len(sheet.rows)
    if available == 0:
        end = start - 1
    else:
        end = min(available, end_raw if end_raw is not None else available)
    end = min(end, start + context.max_rows - 1)
    selected_rows = sheet.rows[max(0, start - 1) : max(0, end)]
    payload = {
        "file": sheet.file,
        "sheet": sheet.sheet,
        "headers": [sheet.headers[index] for index in columns],
        "row_count": sheet.row_count,
        "start_row": start,
        "end_row": end,
        "truncated": start > 1 or end < available or sheet.row_count > available,
        "rows": [[_cell_text(row[index]) for index in columns] for row in selected_rows],
    }
    return _ok(TOOL_READ_DATA_SLICE, payload, arguments)


def _fetch_resource(arguments: dict[str, Any], context: ToolContext) -> ToolOutcome:
    """Return a bounded catalog slice; never fetch during a tool call."""
    resource_id = _string(arguments, "resource_id")
    if resource_id is None:
        return _error(
            TOOL_FETCH_RESOURCE, "invalid_arguments", "resource_id is required", arguments
        )
    if not context.resolver_enabled:
        return _error(
            TOOL_FETCH_RESOURCE,
            FAILURE_UNSUPPORTED,
            "no resource resolver is enabled; no network request was made",
            arguments,
        )
    resolved = context.resource_slices.get(resource_id)
    if resolved is None or not resolved.in_scope:
        return _error(
            TOOL_FETCH_RESOURCE,
            "unknown_identifier",
            (
                f"resource {resource_id!r} is not an in-scope resolved resource; "
                "no network request was made"
            ),
            arguments,
        )
    if resolved.status != "ok":
        return _error(
            TOOL_FETCH_RESOURCE,
            resolved.status,
            (
                f"resource {resource_id!r} is not available ({resolved.status}); "
                "the catalog has no readable slice"
            ),
            arguments,
        )
    return _ok(
        TOOL_FETCH_RESOURCE,
        {
            "resource_id": resource_id,
            "slice": resolved.content,
            "note": "catalog slice only; the raw resource body is not exposed",
        },
        arguments,
    )


def _run_code(arguments: dict[str, Any], context: ToolContext) -> ToolOutcome:
    """Execute one visible code file inside the sandbox, with consent."""
    if not context.allow_exec:
        return _error(
            TOOL_RUN_CODE,
            FAILURE_UNSUPPORTED,
            "execution consent was not granted; run_code is unavailable",
            arguments,
        )
    file = _string(arguments, "file")
    if file is None:
        return _error(TOOL_RUN_CODE, "invalid_arguments", "file is required", arguments)
    record = _visible_file(context, file)
    if record is None or not _is_code_path(record.path):
        return _error(
            TOOL_RUN_CODE,
            FAILURE_UNSUPPORTED,
            f"{file!r} is not a visible Python or R file",
            arguments,
        )
    if file in context.quarantined_files:
        return _error(
            TOOL_RUN_CODE,
            FAILURE_UNSUPPORTED,
            f"{file!r} is quarantined and cannot be executed",
            arguments,
        )
    args = _arguments(arguments)
    if args is None:
        return _error(
            TOOL_RUN_CODE,
            "invalid_arguments",
            f"args must be at most {_MAX_ARGS} strings of at most {_MAX_ARG_CHARS} characters",
            arguments,
        )
    if context.sandbox is None:
        return _error(
            TOOL_RUN_CODE,
            FAILURE_SANDBOX_ERROR,
            "the sandbox is not available",
            arguments,
        )
    source = _read_source(context.paper_dir, record.path)
    if source is None:
        return _error(
            TOOL_RUN_CODE,
            FAILURE_MISSING_INPUT,
            f"cannot read {file!r} from the paper folder",
            arguments,
        )
    result = context.sandbox.run_code(Path(record.path).name, source, args)
    execution_id = execution_id_for(
        context.run_id,
        context.paper_id,
        result.command,
        result.input_hash,
    )
    execution_record = ExecutionRecord(
        execution_id=execution_id,
        run_id=context.run_id,
        paper_id=context.paper_id,
        command=result.command,
        isolation_tier=result.isolation_tier,
        exit_code=result.exit_code,
        duration_ms=result.duration_ms,
        input_hash=result.input_hash,
        output_hash=result.output_hash,
        failure_class=result.failure_class,
        output_summary=result.output_summary,
    )
    payload: dict[str, Any] = {
        "execution_id": execution_id,
        "file": record.path,
        "command": result.command,
        "isolation_tier": result.isolation_tier.value,
        "exit_code": result.exit_code,
        "duration_ms": result.duration_ms,
        "failure_class": result.failure_class,
        "output_summary": result.output_summary,
    }
    if result.isolation_tier is IsolationTier.PROCESS:
        payload["disclosure"] = (
            "process isolation is not a security boundary; network access is best-effort off"
        )
    status = "ok" if result.ok else (result.failure_class or FAILURE_SANDBOX_ERROR)
    return ToolOutcome(
        name=TOOL_RUN_CODE,
        status=status,
        content=_bounded_json(payload),
        arguments=arguments,
        execution=result,
        execution_record=execution_record,
    )


def _visible_file(context: ToolContext, path: str) -> FileRecord | None:
    """Resolve a paper-relative path against the visible manifest only."""
    candidate = Path(path)
    if candidate.is_absolute() or ".." in candidate.parts:
        return None
    normalized = candidate.as_posix()
    for record in context.files:
        if record.visible and record.path == normalized:
            return record
    return None


def _is_code_path(path: str) -> bool:
    """Whether a visible file is Python or R source."""
    return Path(path).suffix.lower() in {".py", ".r"}


def _read_source(paper_dir: Path, relative: str) -> bytes | None:
    """Read a visible code file without escaping the paper folder."""
    base = paper_dir.resolve()
    candidate = (base / relative).resolve()
    if candidate != base and base not in candidate.parents:
        return None
    try:
        if not candidate.is_file():
            return None
        return candidate.read_bytes()
    except OSError:
        return None


def _parse_arguments(raw: str) -> dict[str, Any] | None:
    """Parse the model's raw tool arguments and require an object."""
    try:
        decoded: object = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(decoded, dict):
        return None
    return cast(dict[str, Any], decoded)


def _string(arguments: dict[str, Any], key: str) -> str | None:
    """Read a non-empty string argument."""
    value = arguments.get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _integer(arguments: dict[str, Any], key: str) -> int | None:
    """Read an integer argument, ignoring booleans and non-integers."""
    value = arguments.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _columns(arguments: dict[str, Any], sheet: SheetData, limit: int) -> list[int] | None:
    """Map requested header names to column indexes, bounded and visible-only."""
    raw = arguments.get("columns")
    if raw is None:
        indexes = list(range(len(sheet.headers)))[:limit]
        return indexes
    if not isinstance(raw, list):
        return None
    names = [item for item in cast(list[object], raw) if isinstance(item, str)]
    if len(names) != len(cast(list[object], raw)) or not names:
        return None
    indexes: list[int] = []
    for name in names[:limit]:
        if name not in sheet.headers:
            return None
        indexes.append(sheet.headers.index(name))
    return indexes


def _arguments(arguments: dict[str, Any]) -> list[str] | None:
    """Validate the bounded argv of ``run_code``; never a shell string."""
    raw = arguments.get("args", [])
    if not isinstance(raw, list):
        return None
    items = cast(list[object], raw)
    if len(items) > _MAX_ARGS:
        return None
    args: list[str] = []
    for item in items:
        if not isinstance(item, str) or len(item) > _MAX_ARG_CHARS or "\x00" in item:
            return None
        args.append(item)
    return args


def _error(
    name: str,
    status: str,
    message: str,
    arguments: dict[str, Any] | None = None,
) -> ToolOutcome:
    """Build a normal tool error the loop can record and continue past."""
    return ToolOutcome(
        name=name,
        status=status,
        content=_bounded_json({"error": status, "message": message}),
        arguments=arguments or {},
    )


def _ok(name: str, payload: dict[str, Any], arguments: dict[str, Any]) -> ToolOutcome:
    """Build a successful tool result."""
    return ToolOutcome(
        name=name,
        status="ok",
        content=_bounded_json(payload),
        arguments=arguments,
    )


def _bounded_json(payload: dict[str, Any]) -> str:
    """Serialize a tool result and keep it inside a fixed character budget."""
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)
    if len(text) <= _MAX_TOOL_CONTENT:
        return text
    return json.dumps(
        {"truncated": True, "message": text[: _MAX_TOOL_CONTENT - 60]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _cell_text(value: str) -> str:
    """Bound one preview cell before it reaches the model."""
    if len(value) <= _MAX_CELL_CHARS:
        return value
    return value[: _MAX_CELL_CHARS - 1] + "…"


__all__ = [
    "TOOL_FETCH_RESOURCE",
    "TOOL_NAMES",
    "TOOL_READ_DATA_SLICE",
    "TOOL_RUN_CODE",
    "ToolContext",
    "ToolOutcome",
    "closed_tool_specs",
    "execute_tool",
]
