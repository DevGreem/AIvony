"""Render ``run_log.json`` from the per-run SQLite store.

The run log is a projection of ``runs``, ``papers``, and ``model_calls``. It is
never built from in-memory results, so a partial or resumed run produces the
same audit view as a clean run. It carries no prompt text and no API key; model
attempts are identified by their prompt hash only.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from aivony.store import Repository
from aivony.types import (
    RunLog,
    RunLogCall,
    RunLogPaper,
    RunLogProvider,
    RunLogRole,
    RunLogSummary,
    RunLogTokens,
    RunLogTotals,
    RunLogVersions,
)


def build_run_log(
    repository: Repository,
    run_id: str,
    *,
    summary: RunLogSummary | None = None,
) -> RunLog:
    """Read the run store and build its auditable run-log record.

    Raises:
        KeyError: if the run does not exist.
    """
    connection = repository.db.connect()
    run_row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if run_row is None:
        raise KeyError(f"unknown run: {run_id}")

    providers = _providers(run_row["providers_json"])
    roles = _roles(run_row["roles_json"])
    calls = _calls(connection, run_id)
    papers = _papers(connection, run_id)

    return RunLog(
        run_id=str(run_row["run_id"]),
        status=str(run_row["status"]),
        versions=RunLogVersions(
            schema_version=str(run_row["schema_version"]),
            pipeline_version=str(run_row["pipeline_version"]),
            policy_version=str(run_row["policy_version"]),
            prompt_version=str(run_row["prompt_version"]),
        ),
        git_commit=str(run_row["git_commit"]),
        config_hash=str(run_row["config_hash"]),
        started_at=str(run_row["started_at"]),
        ended_at=_optional_str(run_row["ended_at"]),
        providers=providers,
        roles=roles,
        calls=calls,
        papers=papers,
        summary=summary,
        totals=_totals(calls, papers),
    )


def run_log_json(record: RunLog) -> str:
    """Render the canonical run-log JSON artifact with a trailing newline."""
    payload = record.model_dump(mode="json")
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def run_log_json_schema() -> dict[str, Any]:
    """Return the JSON Schema generated from the ``RunLog`` model."""
    return RunLog.model_json_schema()


def run_log_schema_bytes() -> bytes:
    """Serialize the schema exactly as it is committed."""
    payload = json.dumps(run_log_json_schema(), indent=2, ensure_ascii=False) + "\n"
    return payload.encode("utf-8")


def write_run_log_schema(path: Path) -> None:
    """Write the run-log schema to ``path``, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(run_log_schema_bytes())


def check_run_log_schema(path: Path) -> bool:
    """Return whether ``path`` already holds the generated schema bytes."""
    return path.is_file() and path.read_bytes() == run_log_schema_bytes()


def _providers(raw: object) -> list[RunLogProvider]:
    """Rebuild provider metadata without keys or endpoint credentials."""
    providers: list[RunLogProvider] = []
    for payload in _loads_list(raw):
        if not isinstance(payload, dict):
            continue
        item = cast(dict[str, Any], payload)
        provider_id = item.get("id")
        if not isinstance(provider_id, str) or not provider_id:
            continue
        tier = item.get("tier")
        providers.append(
            RunLogProvider(
                id=provider_id,
                tier="paid" if tier == "paid" else "free",
                supports_json=bool(item.get("supports_json", True)),
                supports_json_schema=bool(item.get("supports_json_schema", False)),
                max_context=int(item.get("max_context", 128000)),
            )
        )
    return sorted(providers, key=lambda provider: provider.id)


def _roles(raw: object) -> dict[str, RunLogRole]:
    """Rebuild the role-to-provider assignments recorded for the run."""
    roles: dict[str, RunLogRole] = {}
    for role_name, payload in _loads_object(raw).items():
        if not isinstance(payload, dict):
            continue
        item = cast(dict[str, Any], payload)
        provider_id = item.get("provider_id")
        if not isinstance(provider_id, str):
            continue
        model = item.get("model")
        roles[role_name] = RunLogRole(
            provider_id=provider_id,
            model=None if model is None else str(model),
        )
    return dict(sorted(roles.items()))


def _calls(connection: sqlite3.Connection, run_id: str) -> list[RunLogCall]:
    """Read every model attempt in deterministic order."""
    rows = connection.execute(
        """
        SELECT * FROM model_calls
        WHERE run_id = ?
        ORDER BY created_at, call_id
        """,
        (run_id,),
    ).fetchall()
    return [
        RunLogCall(
            call_id=str(row["call_id"]),
            paper_id=_optional_str(row["paper_id"]),
            role=str(row["role"]),
            provider_id=str(row["provider_id"]),
            configured_model=_optional_str(row["configured_model"]),
            returned_model=_optional_str(row["provider_model_version"]),
            prompt_hash=str(row["prompt_hash"]),
            tokens=RunLogTokens(
                prompt=int(row["prompt_tokens"]),
                cached=int(row["cached_tokens"]),
                output=int(row["output_tokens"]),
                reasoning=int(row["reasoning_tokens"]),
                image=int(row["image_tokens"]),
            ),
            finish_reason=_optional_str(row["finish_reason"]),
            failure_class=_optional_str(row["error_class"]),
            latency_ms=int(row["latency_ms"]),
            retry_count=int(row["retry_count"]),
            http_status=_optional_int(row["http_status"]),
            cost_free_usd=_optional_float(row["cost_free_usd"]),
            cost_paid_usd=_optional_float(row["cost_paid_usd"]),
            created_at=str(row["created_at"]),
        )
        for row in rows
    ]


def _papers(connection: sqlite3.Connection, run_id: str) -> list[RunLogPaper]:
    """Read every per-paper record in deterministic order."""
    rows = connection.execute(
        "SELECT * FROM papers WHERE run_id = ? ORDER BY paper_id",
        (run_id,),
    ).fetchall()
    papers: list[RunLogPaper] = []
    for row in rows:
        started_at = str(row["started_at"])
        ended_at = _optional_str(row["ended_at"])
        papers.append(
            RunLogPaper(
                paper_id=str(row["paper_id"]),
                title=_optional_str(row["title"]),
                status=str(row["status"]),
                failure_reason=_optional_str(row["failure_reason"]),
                validation_status=_optional_str(row["validation_status"]),
                started_at=started_at,
                ended_at=ended_at,
                elapsed_ms=_elapsed_ms(started_at, ended_at),
                cost_usd=_optional_float(row["cost_usd"]),
            )
        )
    return papers


def _totals(calls: list[RunLogCall], papers: list[RunLogPaper]) -> RunLogTotals:
    """Aggregate call tokens and paper counts without inventing a cost."""
    tokens = RunLogTokens(
        prompt=sum(call.tokens.prompt for call in calls),
        cached=sum(call.tokens.cached for call in calls),
        output=sum(call.tokens.output for call in calls),
        reasoning=sum(call.tokens.reasoning for call in calls),
        image=sum(call.tokens.image for call in calls),
    )
    published = sum(1 for paper in papers if paper.status == "ok")
    return RunLogTotals(
        papers=len(papers),
        published=published,
        failed=len(papers) - published,
        calls=len(calls),
        tokens=tokens,
        cost_free_usd=_sum_optional([call.cost_free_usd for call in calls]),
        cost_paid_usd=_sum_optional([call.cost_paid_usd for call in calls]),
        cost_usd=_sum_optional([paper.cost_usd for paper in papers]),
    )


def _elapsed_ms(started_at: str, ended_at: str | None) -> int | None:
    """Return elapsed milliseconds, or ``None`` when a timestamp is unusable."""
    if ended_at is None:
        return None
    try:
        start = datetime.fromisoformat(started_at)
        end = datetime.fromisoformat(ended_at)
    except ValueError:
        return None
    return max(0, int((end - start).total_seconds() * 1000))


def _sum_optional(values: list[float | None]) -> float | None:
    """Sum measured values, or return ``None`` when any value is unavailable."""
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def _loads_object(raw: object) -> dict[str, Any]:
    """Parse a stored JSON object, treating malformed data as empty."""
    if not isinstance(raw, str):
        return {}
    try:
        value: object = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return cast(dict[str, Any], value) if isinstance(value, dict) else {}


def _loads_list(raw: object) -> list[Any]:
    """Parse a stored JSON array, treating malformed data as empty."""
    if not isinstance(raw, str):
        return []
    try:
        value: object = json.loads(raw)
    except json.JSONDecodeError:
        return []
    return cast(list[Any], value) if isinstance(value, list) else []


def _optional_str(value: object) -> str | None:
    """Return a text column as ``str`` or ``None``."""
    return None if value is None else str(value)


def _optional_int(value: object) -> int | None:
    """Return an integer column as ``int`` or ``None``."""
    return None if value is None else int(cast(Any, value))


def _optional_float(value: object) -> float | None:
    """Return a real column as ``float`` or ``None``."""
    return None if value is None else float(cast(Any, value))


__all__ = [
    "build_run_log",
    "check_run_log_schema",
    "run_log_json",
    "run_log_json_schema",
    "run_log_schema_bytes",
    "write_run_log_schema",
]
