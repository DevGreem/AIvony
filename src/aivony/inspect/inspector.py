"""One bounded inspector loop over the closed tool set.

The inspector is an optional agentic path for claims that the deterministic
templates cannot answer. It runs with the ``inspector`` role, or with the
``reviewer`` role as a consented fallback, offers only the tools the run is
allowed to use, and stops at the per-paper cap for that role. Every tool call
and result is recorded; an unknown tool, a bad path, or a quarantined file is a
normal tool error and the loop continues.

A final check is only valid when it cites an execution recorded in this loop and
a visible ``file_line`` span. The reported value must appear in the redacted,
recorded execution output, so an uncited number can never become evidence.
"""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, cast

from aivony.llm import LLMClient, LLMError, ProviderConfigError, ProviderKeyError
from aivony.parse import ParsedDocument
from aivony.types import (
    BasisCode,
    Caps,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    EvidenceTier,
    ExecutionRecord,
    FileLine,
    FileRecord,
    IsolationTier,
    LLMMessage,
    LLMRequest,
    ResourceSlice,
    Role,
    SourceKind,
    Span,
)

from .sandbox import Sandbox
from .tools import (
    ToolContext,
    ToolOutcome,
    closed_tool_specs,
    execute_tool,
)

EXECUTION_TEMPLATE_ID: Final[str] = "code_execution"
MAX_LOOP_SECONDS: Final[float] = 120.0
MAX_ARTIFACT_BYTES: Final[int] = 100 * 1024 * 1024
MAX_OUTPUT_TOKENS: Final[int] = 1600
_MAX_CLAIMS: Final[int] = 12
_MAX_CLAIM_CHARS: Final[int] = 400
_MAX_CODE_SOURCE_CHARS: Final[int] = 3000
_MAX_DATA_PREVIEW_ROWS: Final[int] = 3
_MAX_DATA_FILES: Final[int] = 6
_MAX_MODEL_ANSWER_CHARS: Final[int] = 20000
_PERCENT_UNITS: Final[frozenset[str]] = frozenset({"%", "percent", "percentage", "pct"})
_NUMBER_RE: Final[re.Pattern[str]] = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_PERCENT_RE: Final[re.Pattern[str]] = re.compile(r"([-+]?\d+(?:\.\d+)?)\s*%")
_DEFAULT_TOLERANCE: Final[float] = 0.01

SYSTEM_PROMPT: Final[str] = (
    "You are the data and code inspector for a scientific-paper review. "
    "You may call only the provided tools. Never request a path outside the visible "
    "manifest, never ask for a shell, and never read the quarantine store. "
    "read_data_slice reads a bounded slice of a visible data preview. run_code "
    "executes one visible Python or R file inside the sandbox; it is available only "
    "with explicit consent. fetch_resource is unavailable in this build. "
    "A valid check must cite an execution_id returned by run_code and a 1-based line "
    "range inside the executed visible file. The computed value must be the value the "
    "execution actually printed. Never invent an execution, a value, or a line. "
    "When finished, reply with one JSON object and no prose: "
    '{"checks":[{"claim_id":"C1","computed":12.4,"execution_id":"X...",'
    '"file":"analysis.py","line_start":3,"line_end":3,"output":"12.4"}],"note":"..."} '
    'If no check is possible, reply {"checks":[],"note":"reason"}.'
)
_RESOURCE_PROMPT: Final[str] = (
    "fetch_resource returns a bounded catalog slice of an in-scope external resource; "
    "it never performs a network request."
)


@dataclass(frozen=True, slots=True)
class InspectorOutcome:
    """The bounded result of one inspector loop."""

    checks: list[CheckResult] = field(default_factory=list[CheckResult])
    executions: list[ExecutionRecord] = field(default_factory=list[ExecutionRecord])
    audit: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    status: CheckStatus = CheckStatus.NOT_RUN
    isolation_tier: IsolationTier = IsolationTier.NONE
    failure_class: str | None = None
    reason: str = ""
    used_tools: bool = False

    @property
    def ran(self) -> bool:
        """Whether the loop started (as opposed to a pre-flight fallback)."""
        return self.reason not in {
            "",
            "no_quantitative_claims",
            "execution_disabled",
            "no_visible_code_file",
        }


@dataclass(frozen=True, slots=True)
class _Target:
    """One quantitative claim the inspector may try to check."""

    claim: Claim
    reported: float
    tolerance: float


def run_inspector(
    client: LLMClient,
    *,
    run_id: str,
    paper_id: str,
    claims: list[Claim],
    parsed: ParsedDocument,
    files: list[FileRecord],
    visible_spans: list[Span],
    paper_dir: Path,
    caps: Caps,
    sandbox: Sandbox,
    allow_exec: bool,
    role: Role = Role.INSPECTOR,
    max_calls: int | None = None,
    quarantined_files: frozenset[str] = frozenset(),
    timeout_seconds: float = MAX_LOOP_SECONDS,
    artifact_cap_bytes: int = MAX_ARTIFACT_BYTES,
    resolver_enabled: bool = False,
    resource_slices: dict[str, ResourceSlice] | None = None,
) -> InspectorOutcome:
    """Run one bounded inspector loop and return its checks and executions.

    The dedicated ``inspector`` role is the default tool model. A run may pass
    the ``reviewer`` role as a consented fallback; ``max_calls`` then bounds
    that role's tool calls instead of ``caps.inspector_tool_calls``.
    """
    tool_cap = _tool_call_cap(caps, role) if max_calls is None else max(0, max_calls)
    targets = _targets(claims)
    if not targets:
        return InspectorOutcome(reason="no_quantitative_claims")
    if not allow_exec:
        # Defense in depth: the loop only runs with consent, and run_code is not
        # even registered without it.
        return InspectorOutcome(reason="execution_disabled")
    if not any(
        record.visible and Path(record.path).suffix.lower() in {".py", ".r"} for record in files
    ):
        return InspectorOutcome(reason="no_visible_code_file")

    context = ToolContext(
        parsed=parsed,
        files=files,
        paper_dir=paper_dir,
        run_id=run_id,
        paper_id=paper_id,
        allow_exec=allow_exec,
        sandbox=sandbox,
        resolver_enabled=resolver_enabled,
        quarantined_files=quarantined_files,
        resource_slices=dict(resource_slices or {}),
    )
    specs = closed_tool_specs(allow_exec=allow_exec, resolver_enabled=resolver_enabled)
    messages: list[LLMMessage] = [
        LLMMessage(role="system", content=_system_prompt(resolver_enabled)),
        LLMMessage(
            role="user",
            content=_context_message(
                targets,
                parsed,
                files,
                caps,
                tool_cap,
                quarantined_files,
                sorted(resource_slices or {}),
            ),
        ),
    ]
    executions: list[ExecutionRecord] = []
    audit: list[dict[str, Any]] = []
    tool_calls = 0
    artifacts = 0
    started = time.monotonic()
    used_tools = False
    stop_reason = "completed"
    cap_reason: str | None = None
    cap_notified = False

    while True:
        remaining = timeout_seconds - (time.monotonic() - started)
        if remaining <= 0.0:
            stop_reason = "time_cap"
            break
        request = LLMRequest(
            messages=messages,
            temperature=0.0,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            run_id=run_id,
            paper_id=paper_id,
            tools=specs,
        )
        try:
            response = client.complete(role, request)
        except LLMError as error:
            return InspectorOutcome(
                executions=executions,
                audit=audit,
                status=CheckStatus.FAILED,
                isolation_tier=_tier_of(executions),
                failure_class=error.failure_class,
                reason=f"model_error:{error.failure_class}",
                used_tools=used_tools,
            )
        except (ProviderKeyError, ProviderConfigError):
            return InspectorOutcome(
                executions=executions,
                audit=audit,
                status=CheckStatus.FAILED,
                isolation_tier=_tier_of(executions),
                failure_class="provider_unavailable",
                reason="inspector_provider_unavailable",
                used_tools=used_tools,
            )

        if response.tool_calls:
            used_tools = True
            budget = max(0, tool_cap - tool_calls)
            selected = response.tool_calls[:budget]
            messages.append(
                LLMMessage(
                    role="assistant",
                    content=response.text,
                    tool_calls=list(selected),
                )
            )
            for call in selected:
                tool_calls += 1
                outcome = execute_tool(call.name, call.arguments, context)
                _record_execution(executions, outcome)
                if outcome.execution is not None:
                    artifacts += outcome.execution.artifact_bytes
                audit.append(_audit_entry(tool_calls, outcome))
                messages.append(
                    LLMMessage(
                        role="tool",
                        content=outcome.content,
                        tool_call_id=call.id,
                    )
                )
            if len(selected) < len(response.tool_calls):
                cap_reason = "tool_cap"
                if not cap_notified:
                    cap_notified = True
                    messages.append(
                        LLMMessage(
                            role="user",
                            content=(
                                "The tool budget is exhausted. Return the final JSON now "
                                "using only executions you already ran."
                            ),
                        )
                    )
                    continue
                break
            if artifacts >= artifact_cap_bytes:
                cap_reason = "size_cap"
                break
            continue

        checks, note = _parse_answer(
            response.text,
            targets=targets,
            executions=executions,
            visible_spans=visible_spans,
            caps=caps,
        )
        stop_reason = cap_reason or note
        status = _status_for(executions)
        return InspectorOutcome(
            checks=checks,
            executions=executions,
            audit=audit,
            status=status,
            isolation_tier=_tier_of(executions),
            failure_class=_failure_for(executions),
            reason=stop_reason,
            used_tools=used_tools,
        )

    return InspectorOutcome(
        executions=executions,
        audit=audit,
        status=_status_for(executions),
        isolation_tier=_tier_of(executions),
        failure_class=_failure_for(executions),
        reason=cap_reason or stop_reason,
        used_tools=used_tools,
    )


def _targets(claims: list[Claim]) -> list[_Target]:
    """Return the main, active, quantitative claims worth inspecting."""
    targets: list[_Target] = []
    for claim in claims:
        if not claim.is_main or claim.status is not ClaimStatus.OK:
            continue
        if claim.quantitative is None:
            continue
        reported = _reported_number(claim)
        if reported is None:
            continue
        percent_mode = _is_percent_claim(claim.text, claim.quantitative.unit)
        tolerance = 0.0 if _is_integer(reported) and not percent_mode else _DEFAULT_TOLERANCE
        targets.append(_Target(claim=claim, reported=reported, tolerance=tolerance))
        if len(targets) >= _MAX_CLAIMS:
            break
    return targets


def _reported_number(claim: Claim) -> float | None:
    """Return the value a claim reports, preferring percent or fraction forms."""
    quantitative = claim.quantitative
    if quantitative is None:
        return None
    explicit = _PERCENT_RE.search(claim.text)
    if explicit is not None:
        return float(explicit.group(1))
    if (
        quantitative.numerator is not None
        and quantitative.denominator is not None
        and quantitative.denominator != 0
    ):
        ratio = quantitative.numerator / quantitative.denominator
        return ratio * 100 if _is_percent_claim(claim.text, quantitative.unit) else ratio
    return quantitative.value


def _is_percent_claim(text: str, unit: str | None) -> bool:
    """Whether a claim reports a percentage rather than a raw ratio."""
    return "%" in text or (unit is not None and unit.strip().lower() in _PERCENT_UNITS)


def _is_integer(value: float) -> bool:
    """Whether a number has no fractional part."""
    return math.isfinite(value) and float(value).is_integer()


def _tool_call_cap(caps: Caps, role: Role) -> int:
    """Return the tool-call cap that belongs to the model driving the loop."""
    if role is Role.REVIEWER:
        return max(0, caps.reviewer_tool_calls)
    return max(0, caps.inspector_tool_calls)


def _context_message(
    targets: list[_Target],
    parsed: ParsedDocument,
    files: list[FileRecord],
    caps: Caps,
    tool_cap: int,
    quarantined_files: frozenset[str],
    resource_ids: list[str] | None = None,
) -> str:
    """Build a bounded, visible-only context for the first inspector message."""
    by_path = {record.path: record for record in files}
    code_files = [
        _code_context(parsed, record)
        for record in files
        if record.visible
        and Path(record.path).suffix.lower() in {".py", ".r"}
        and record.path not in quarantined_files
    ]
    data_files: list[dict[str, Any]] = []
    for sheet in parsed.data_documents:
        record = by_path.get(sheet.file)
        if (
            record is None
            or not record.visible
            or record.tier is EvidenceTier.NONE
            or sheet.error is not None
            or sheet.file in quarantined_files
        ):
            continue
        if len(data_files) >= _MAX_DATA_FILES:
            break
        data_files.append(
            {
                "file": sheet.file,
                "sheet": sheet.sheet,
                "headers": sheet.headers,
                "row_count": sheet.row_count,
                "preview_rows": [
                    [cell[:80] for cell in row] for row in sheet.rows[:_MAX_DATA_PREVIEW_ROWS]
                ],
            }
        )
    payload: dict[str, Any] = {
        "paper_id": parsed.paper_id,
        "execution_consent": "allowed",
        "claims": [
            {
                "id": target.claim.id,
                "text": target.claim.text[:_MAX_CLAIM_CHARS],
                "reported_value": f"{target.reported:.10g}",
                "unit": target.claim.quantitative.unit if target.claim.quantitative else None,
            }
            for target in targets
        ],
        "code_files": code_files,
        "data_files": data_files,
        "caps": {
            "tool_calls": tool_cap,
            "checks": caps.data_checks_per_paper,
            "executions": tool_cap,
        },
    }
    if resource_ids:
        payload["resource_ids"] = resource_ids
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _system_prompt(resolver_enabled: bool) -> str:
    """Return the inspector prompt with the accurate fetch_resource notice."""
    if not resolver_enabled:
        return SYSTEM_PROMPT
    return SYSTEM_PROMPT.replace(
        "fetch_resource is unavailable in this build.",
        _RESOURCE_PROMPT,
    )


def _code_context(parsed: ParsedDocument, record: FileRecord) -> dict[str, Any]:
    """Return a bounded source excerpt so the model can cite a real line."""
    source = next((doc.text for doc in parsed.text_docs if doc.file == record.path), "")
    lines = source.splitlines()
    excerpt = "\n".join(lines[:80])
    if len(excerpt) > _MAX_CODE_SOURCE_CHARS:
        excerpt = excerpt[:_MAX_CODE_SOURCE_CHARS]
    return {
        "file": record.path,
        "lines": len(lines),
        "source_excerpt": excerpt,
    }


def _parse_answer(
    text: str,
    *,
    targets: list[_Target],
    executions: list[ExecutionRecord],
    visible_spans: list[Span],
    caps: Caps,
) -> tuple[list[CheckResult], str]:
    """Turn the model's final JSON into provenance-checked check results."""
    if len(text) > _MAX_MODEL_ANSWER_CHARS:
        return [], "answer_too_long"
    try:
        decoded: object = json.loads(text)
    except (TypeError, ValueError):
        return [], "invalid_response"
    if not isinstance(decoded, dict):
        return [], "invalid_response"
    payload = cast(dict[str, Any], decoded)
    raw_checks = payload.get("checks")
    if not isinstance(raw_checks, list):
        return [], "invalid_response"
    limit = max(0, int(caps.data_checks_per_paper))
    targets_by_id = {target.claim.id: target for target in targets}
    executions_by_id = {execution.execution_id: execution for execution in executions}
    checks: list[CheckResult] = []
    seen_claims: set[str] = set()
    for raw in cast(list[object], raw_checks):
        if len(checks) >= limit:
            break
        if not isinstance(raw, dict):
            continue
        entry = cast(dict[str, Any], raw)
        claim_id = entry.get("claim_id")
        if not isinstance(claim_id, str) or claim_id not in targets_by_id:
            continue
        if claim_id in seen_claims:
            continue
        check = _check_from_entry(
            entry,
            targets_by_id[claim_id],
            executions_by_id,
            visible_spans,
        )
        if check is None:
            continue
        seen_claims.add(claim_id)
        checks.append(check.model_copy(update={"check_id": f"E{len(checks) + 1}"}))
    return checks, "completed" if checks else "no_checks"


def _check_from_entry(
    entry: dict[str, Any],
    target: _Target,
    executions: dict[str, ExecutionRecord],
    visible_spans: list[Span],
) -> CheckResult | None:
    """Build one provenance-checked ``CheckResult``, or skip a fabricated entry."""
    execution_id = entry.get("execution_id")
    if not isinstance(execution_id, str) or execution_id not in executions:
        return None
    execution = executions[execution_id]
    if execution.failure_class is not None or execution.exit_code != 0:
        reason = execution.failure_class or "exit_nonzero"
        return _failed_check(
            target,
            reason=reason,
            execution=execution,
            detail="the execution did not complete; the output is not evidence",
        )
    computed = _number(entry.get("computed"))
    if computed is None:
        computed = _number(entry.get("output"))
    if computed is None:
        return None
    numbers = _numbers_in_text(execution.output_summary)
    if not any(_values_match(computed, value, _DEFAULT_TOLERANCE) for value in numbers):
        return _failed_check(
            target,
            reason="uncited_output",
            execution=execution,
            detail="the computed value does not appear in the recorded execution output",
        )
    file = entry.get("file")
    line_start = entry.get("line_start")
    line_end = entry.get("line_end")
    if (
        not isinstance(file, str)
        or not isinstance(line_start, int)
        or isinstance(line_start, bool)
        or not isinstance(line_end, int)
        or isinstance(line_end, bool)
        or line_start < 1
        or line_end < line_start
    ):
        return _failed_check(
            target,
            reason="unresolved_locator",
            execution=execution,
            detail="the check does not name a valid file line range",
        )
    span = _line_span(visible_spans, file, line_start, line_end)
    if span is None:
        return _failed_check(
            target,
            reason="unresolved_locator",
            execution=execution,
            detail="the named file line range is not a visible stored span",
        )
    locator = FileLine(
        file=span.file,
        line_start=span.line_start or 1,
        line_end=span.line_end or span.line_start or 1,
        text_hash=span.text_hash,
    )
    matched = _values_match(computed, target.reported, target.tolerance)
    return CheckResult(
        check_id="",
        claim_id=target.claim.id,
        template_id=EXECUTION_TEMPLATE_ID,
        inputs={
            "file": span.file,
            "line_start": locator.line_start,
            "line_end": locator.line_end,
            "command": execution.command,
            "execution_id": execution.execution_id,
            "computed": _format_number(computed),
            "match": matched,
        },
        output=f"{execution.command} -> {_format_number(computed)}",
        reported_value=_format_number(target.reported),
        locator=locator,
        status=CheckStatus.OK,
        basis_code=BasisCode.INTERNAL_CONSISTENCY,
        tier=EvidenceTier.AUTHOR_DATA,
        source_kind=SourceKind.FILE,
    )


def _failed_check(
    target: _Target,
    *,
    reason: str,
    execution: ExecutionRecord,
    detail: str,
) -> CheckResult:
    """Build an honest failed check that cannot change a verdict."""
    return CheckResult(
        check_id="",
        claim_id=target.claim.id,
        template_id=EXECUTION_TEMPLATE_ID,
        inputs={
            "reason": reason,
            "execution_id": execution.execution_id,
            "command": execution.command,
            "detail": detail,
        },
        output=None,
        reported_value=_format_number(target.reported),
        locator=None,
        status=CheckStatus.FAILED,
        basis_code=BasisCode.NONE,
        tier=EvidenceTier.NONE,
        source_kind=SourceKind.FILE,
    )


def _line_span(
    visible_spans: list[Span],
    file: str,
    line_start: int,
    line_end: int,
) -> Span | None:
    """Find the visible file-line span a locator can resolve against."""
    for span in visible_spans:
        if span.file != file or span.line_start is None:
            continue
        if line_start <= span.line_start <= line_end:
            return span
    return None


def _numbers_in_text(text: str) -> list[float]:
    """Return every finite number printed in a bounded output summary."""
    numbers: list[float] = []
    for match in _NUMBER_RE.finditer(text):
        try:
            value = float(match.group(0))
        except ValueError:
            continue
        if math.isfinite(value):
            numbers.append(value)
    return numbers


def _number(value: object) -> float | None:
    """Parse a model-provided number without trusting its formatting."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = float(value)
    elif isinstance(value, str):
        candidate = _NUMBER_RE.search(value.strip().replace(",", ""))
        if candidate is None:
            return None
        number = float(candidate.group(0))
    else:
        return None
    return number if math.isfinite(number) else None


def _values_match(computed: float, reported: float, tolerance: float) -> bool:
    """Compare a computed value with a reported value and tolerance."""
    if not math.isfinite(computed) or not math.isfinite(reported):
        return False
    if tolerance <= 0.0:
        return math.isclose(computed, reported, rel_tol=0.0, abs_tol=1e-9)
    threshold = max(abs(reported) * tolerance, 0.01)
    return abs(computed - reported) <= threshold


def _format_number(value: float) -> str:
    """Format a number deterministically without trailing zeros."""
    if not math.isfinite(value):
        return "nan"
    return f"{value:.6g}"


def _record_execution(executions: list[ExecutionRecord], outcome: ToolOutcome) -> None:
    """Append an execution record once, keeping the deterministic ID idempotent."""
    record = outcome.execution_record
    if record is None:
        return
    if any(existing.execution_id == record.execution_id for existing in executions):
        return
    executions.append(record)


def _audit_entry(index: int, outcome: ToolOutcome) -> dict[str, Any]:
    """Summarize one tool call without storing full arguments or raw output."""
    entry: dict[str, Any] = {
        "index": index,
        "name": outcome.name,
        "status": outcome.status,
        "arguments": _bounded_arguments(outcome.arguments),
    }
    if outcome.execution_record is not None:
        entry["execution_id"] = outcome.execution_record.execution_id
        entry["duration_ms"] = outcome.execution_record.duration_ms
        entry["isolation_tier"] = outcome.execution_record.isolation_tier.value
    return entry


def _bounded_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    """Keep only short, non-sensitive tool arguments in the audit trail."""
    bounded: dict[str, Any] = {}
    for key, value in arguments.items():
        if isinstance(value, str):
            bounded[key] = value[:200]
        elif isinstance(value, list):
            bounded[key] = [str(item)[:100] for item in cast(list[object], value)[:8]]
        elif isinstance(value, int | float | bool) or value is None:
            bounded[key] = value
    return bounded


def _tier_of(executions: list[ExecutionRecord]) -> IsolationTier:
    """Return the weakest isolation tier used by any recorded execution."""
    if not executions:
        return IsolationTier.NONE
    if any(record.isolation_tier is IsolationTier.PROCESS for record in executions):
        return IsolationTier.PROCESS
    return IsolationTier.DOCKER


def _status_for(executions: list[ExecutionRecord]) -> CheckStatus:
    """Summarize the execution status without pretending a failure succeeded."""
    if not executions:
        return CheckStatus.NOT_RUN
    if any(record.failure_class is None and record.exit_code == 0 for record in executions):
        return CheckStatus.OK
    return CheckStatus.FAILED


def _failure_for(executions: list[ExecutionRecord]) -> str | None:
    """Return the first failure class, or ``None`` when every run succeeded."""
    for record in executions:
        if record.failure_class is not None:
            return record.failure_class
    if executions and any(record.exit_code not in (0, None) for record in executions):
        return "exit_nonzero"
    return None


__all__ = [
    "EXECUTION_TEMPLATE_ID",
    "MAX_ARTIFACT_BYTES",
    "MAX_LOOP_SECONDS",
    "SYSTEM_PROMPT",
    "InspectorOutcome",
    "run_inspector",
]
