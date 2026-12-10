"""Offline tests for the browser UI view models.

These tests use real ``RunResult``/``PaperResult`` values and temporary run
directories. They never import NiceGUI, never call the pipeline, and never open
SQLite: the UI's service-only boundary is what is under test.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from aivony.service import PaperResult, RunResult
from aivony.types import ReasoningCall, ReasoningProgress, RunHistoryEntry
from aivony.ui.state import (
    LIVE_EVENT_CAP,
    Artifact,
    ErrorView,
    RunOptions,
    UiState,
    build_config_summary,
    build_executions_view,
    build_run_view,
    clip_output_lines,
    escape_markdown,
    format_elapsed_ms,
    read_artifact,
    run_display_name,
    vision_configuration_problem,
)


def _write_dossier(
    base: Path,
    paper_id: str,
    *,
    markdown: str = "# Dossier\n\nReadable.\n",
    data: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Write a dossier pair under the run directory and return its paths."""
    paper_dir = base / paper_id
    paper_dir.mkdir(parents=True)
    markdown_path = paper_dir / "dossier.md"
    json_path = paper_dir / "dossier.json"
    _ = markdown_path.write_text(markdown, encoding="utf-8")
    _ = json_path.write_text(json.dumps(data or {}), encoding="utf-8")
    return {"markdown": str(markdown_path), "json": str(json_path)}


def _paper(
    paper_id: str,
    *,
    status: str = "ok",
    validation_status: str = "ok",
    dossier_paths: dict[str, str] | None = None,
    error: str | None = None,
    elapsed_ms: int | None = None,
) -> PaperResult:
    """Build one paper result."""
    return PaperResult(
        paper_id=paper_id,
        status=status,
        validation_status=validation_status,
        dossier_paths={} if dossier_paths is None else dossier_paths,
        error=error,
        elapsed_ms=elapsed_ms,
    )


def _run(
    out_dir: Path,
    papers: list[PaperResult],
    *,
    exit_code: int = 0,
    errors: list[str] | None = None,
    cache_hits: int = 0,
    stop_reason: str | None = None,
    name: str | None = None,
    elapsed_ms: int | None = None,
) -> RunResult:
    """Build one run result."""
    return RunResult(
        run_id=out_dir.name,
        out_dir=str(out_dir),
        papers=papers,
        exit_code=exit_code,
        errors=[] if errors is None else errors,
        cache_hits=cache_hits,
        stop_reason=stop_reason,
        name=name,
        elapsed_ms=elapsed_ms,
    )


def _reasoning_call(
    call_id: str,
    *,
    role: str = "reviewer",
    model: str | None = "model-a",
    reasoning: str = "thought",
    reasoning_tokens: int = 0,
    truncated: bool = False,
) -> dict[str, Any]:
    """Build one reasoning call payload."""
    return {
        "call_id": call_id,
        "role": role,
        "provider_id": "provider-a",
        "model": model,
        "created_at": "2026-12-09T10:00:00+00:00",
        "reasoning": reasoning,
        "reasoning_tokens": reasoning_tokens,
        "truncated": truncated,
    }


def _reasoning_artifact(
    calls: list[dict[str, Any]],
    *,
    run_id: str = "run",
    paper_id: str | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    """Build one reasoning artifact payload."""
    return {
        "run_id": run_id,
        "paper_id": paper_id,
        "truncated": truncated,
        "calls": calls,
    }


def _write_reasoning(out: Path, name: str, payload: dict[str, Any] | str) -> Path:
    """Write a reasoning artifact under ``.reasoning/`` in the run directory."""
    if name == "collection":
        path = out / ".reasoning" / "collection.json"
    else:
        path = out / ".reasoning" / "papers" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    _ = path.write_text(text, encoding="utf-8")
    return path


def _progress(
    call_id: str,
    *,
    paper_id: str | None = "paper",
    role: str = "reviewer",
    model: str | None = "model-a",
    reasoning: str = "thought",
    reasoning_tokens: int = 0,
    truncated: bool = False,
) -> ReasoningProgress:
    """Build one live reasoning event."""
    return ReasoningProgress(
        run_id="run",
        paper_id=paper_id,
        call=ReasoningCall(
            call_id=call_id,
            role=role,
            provider_id="provider-a",
            model=model,
            created_at="2026-12-09T10:00:00+00:00",
            reasoning=reasoning,
            reasoning_tokens=reasoning_tokens,
            truncated=truncated,
        ),
    )


def _execution_entry(
    execution_id: str = "X0123456789abcdef",
    *,
    file: str | None = "analysis.py",
    command: str = "python analysis.py",
    isolation_tier: str = "process",
    exit_code: int | None = 0,
    duration_ms: int = 123,
    failure_class: str | None = None,
    outcome: str = "succeeded",
    output: str = "42\n",
    output_truncated: bool = False,
    code: str | None = "print(6 * 7)\n",
    code_truncated: bool = False,
) -> dict[str, Any]:
    """Build one synthetic execution entry matching the frozen schema."""
    return {
        "execution_id": execution_id,
        "file": file,
        "command": command,
        "isolation_tier": isolation_tier,
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "failure_class": failure_class,
        "outcome": outcome,
        "output": output,
        "output_truncated": output_truncated,
        "code": code,
        "code_truncated": code_truncated,
    }


def _executions_artifact(
    executions: list[dict[str, Any]],
    *,
    truncated: bool = False,
    schema_version: str = "execution-artifact-v1",
) -> Artifact:
    """Build an execution artifact from a synthetic document."""
    document: dict[str, Any] = {
        "schema_version": schema_version,
        "run_id": "run-1",
        "paper_id": "paper",
        "truncated": truncated,
        "executions": executions,
    }
    return Artifact(label="executions", path=None, text=json.dumps(document), note="")


def _write_executions(
    base: Path,
    paper_id: str,
    entries: list[dict[str, Any]],
) -> str:
    """Write a synthetic executions.json under the run directory and return its path."""
    paper_dir = base / paper_id
    paper_dir.mkdir(parents=True, exist_ok=True)
    path = paper_dir / "executions.json"
    document: dict[str, Any] = {
        "schema_version": "execution-artifact-v1",
        "run_id": base.name,
        "paper_id": paper_id,
        "truncated": False,
        "executions": entries,
    }
    _ = path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def test_complete_run_reads_every_dossier(tmp_path: Path) -> None:
    out = tmp_path / "run"
    first = _write_dossier(out, "alpha")
    second = _write_dossier(out, "beta", markdown="# Beta\n\nAlso readable.\n")

    view = build_run_view(
        _run(out, [_paper("alpha", dossier_paths=first), _paper("beta", dossier_paths=second)])
    )

    assert view.status == "complete"
    assert view.exit_code == 0
    assert [paper.paper_id for paper in view.papers] == ["alpha", "beta"]
    assert view.paper("alpha") is not None
    assert view.paper("missing") is None
    assert view.papers[0].markdown.available
    assert "Readable" in (view.papers[0].markdown.text or "")
    assert view.papers[1].json_artifact.available
    assert view.errors == ()


def test_run_view_copies_the_cache_hits_and_options_default_to_off(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    dossier = _write_dossier(out, "paper")

    cached = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)], cache_hits=2))
    uncached = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    assert cached.cache_hits == 2
    assert uncached.cache_hits == 0
    assert RunOptions().use_cache is False
    assert RunOptions(use_cache=True).use_cache is True
    assert RunOptions().mock is False
    assert RunOptions().execution_consent == "disabled"
    assert RunOptions().vision_enabled is False
    assert RunOptions().resolve_enabled is False
    assert RunOptions().too_long_policy == "stop"
    assert RunOptions().name is None
    assert RunOptions(name="baseline").name == "baseline"


def test_run_view_carries_the_name_and_elapsed_times(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")

    view = build_run_view(
        _run(
            out,
            [_paper("paper", dossier_paths=dossier, elapsed_ms=842)],
            name="baseline no vision",
            elapsed_ms=62_000,
        )
    )

    assert view.name == "baseline no vision"
    assert view.elapsed_ms == 62_000
    assert view.papers[0].elapsed_ms == 842


def test_run_view_keeps_unavailable_times_as_none(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")

    view = build_run_view(
        _run(out, [_paper("paper", dossier_paths=dossier)], name=None, elapsed_ms=None)
    )

    assert view.name is None
    assert view.elapsed_ms is None
    assert view.papers[0].elapsed_ms is None
    assert format_elapsed_ms(view.elapsed_ms) == "unavailable"


def test_format_elapsed_ms_uses_the_human_units() -> None:
    assert format_elapsed_ms(None) == "unavailable"
    assert format_elapsed_ms(0) == "0 ms"
    assert format_elapsed_ms(842) == "842 ms"
    assert format_elapsed_ms(12_300) == "12.3 s"
    assert format_elapsed_ms(62_000) == "1m 02s"


def test_run_display_name_falls_back_to_the_run_id() -> None:
    assert run_display_name("baseline", "run-1") == "baseline"
    assert run_display_name("  baseline  ", "run-1") == "baseline"
    assert run_display_name(None, "run-1") == "run-1"
    assert run_display_name("   ", "run-1") == "run-1"
    assert run_display_name(None, "") == "(unknown run)"


def test_partial_run_keeps_the_successful_dossier_readable(tmp_path: Path) -> None:
    out = tmp_path / "run"
    good = _write_dossier(out, "good")
    failed = _write_dossier(out, "bad", markdown="# Failed paper\n")

    view = build_run_view(
        _run(
            out,
            [
                _paper("good", dossier_paths=good),
                _paper(
                    "bad",
                    status="failed",
                    validation_status="not_run",
                    dossier_paths=failed,
                    error="model_unavailable",
                ),
            ],
            exit_code=3,
            errors=["bad: model_unavailable"],
        )
    )

    assert view.status == "partial"
    assert view.errors == ("bad: model_unavailable",)
    assert view.papers[0].markdown.available
    bad = view.paper("bad")
    assert bad is not None
    assert bad.error == "model_unavailable"
    assert bad.markdown.available


def test_stopped_run_keeps_the_published_papers_and_reports_stopped(
    tmp_path: Path,
) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")

    view = build_run_view(
        _run(
            out,
            [_paper("paper", dossier_paths=dossier)],
            exit_code=3,
            errors=["run stopped: stopped_by_user: the user stopped the run"],
            stop_reason="stopped_by_user",
        )
    )

    assert view.status == "stopped"
    assert view.stop_reason == "stopped_by_user"
    assert view.exit_code == 3
    assert view.errors == ("run stopped: stopped_by_user: the user stopped the run",)
    assert view.papers[0].status == "ok"
    assert view.papers[0].markdown.available


def test_all_failed_run_is_failed(tmp_path: Path) -> None:
    out = tmp_path / "run"
    failed = _write_dossier(out, "bad", markdown="# Failed paper\n")

    view = build_run_view(
        _run(
            out,
            [
                _paper(
                    "bad",
                    status="failed",
                    validation_status="not_run",
                    dossier_paths=failed,
                    error="parse_failed",
                )
            ],
            exit_code=3,
            errors=["bad: parse_failed"],
        )
    )

    assert view.status == "failed"
    assert view.papers[0].status == "failed"


def test_validation_failure_exposes_the_report(tmp_path: Path) -> None:
    out = tmp_path / "run"
    paper_dir = out / "paper"
    paper_dir.mkdir(parents=True)
    markdown = paper_dir / "dossier.md"
    json_path = paper_dir / "dossier.json"
    validation = paper_dir / "validation.json"
    _ = markdown.write_text("# Failed validation\n", encoding="utf-8")
    _ = json_path.write_text("{}", encoding="utf-8")
    _ = validation.write_text('{"ok": false}', encoding="utf-8")
    paths = {
        "markdown": str(markdown),
        "json": str(json_path),
        "validation": str(validation),
    }

    view = build_run_view(
        _run(
            out,
            [
                _paper(
                    "paper",
                    status="failed",
                    validation_status="validation_failed",
                    dossier_paths=paths,
                    error="validation_failed",
                )
            ],
            exit_code=4,
            errors=["paper: validation_failed"],
        )
    )

    paper = view.paper("paper")
    assert paper is not None
    assert paper.validation_status == "validation_failed"
    assert paper.validation.available
    assert view.status == "failed"


def test_missing_optional_artifacts_are_not_available(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    dossier = _write_dossier(out, "paper")

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    assert not view.index.available
    assert not view.collection_summary.available
    assert not view.run_log.available
    assert "not available" in view.index.note
    assert "not available" in view.collection_summary.note
    assert "not available" in view.run_log.note
    assert view.cost is None
    assert view.vision is None


def test_run_log_supplies_measured_cost_and_vision_when_recorded(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    dossier = _write_dossier(out, "paper")
    _ = (out / "run_log.json").write_text(
        json.dumps({"cost_usd": 0.0, "vision_enabled": False}),
        encoding="utf-8",
    )

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    assert view.run_log.available
    assert view.cost == "0.0000 USD"
    assert view.vision == "disabled"


def test_empty_checks_report_the_recorded_status_without_a_result(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(
        out,
        "paper",
        data={
            "data_code_check": {
                "checks": [],
                "execution_status": "execution_disabled",
                "outcomes": ["Execution is disabled by the run manifest."],
            }
        },
    )

    paper = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)])).paper("paper")

    assert paper is not None
    assert paper.checks.status_text == "execution_disabled"
    assert paper.checks.count_text == "none recorded"
    assert "passed" not in paper.checks.count_text.lower()
    assert paper.checks.outcomes == ("Execution is disabled by the run manifest.",)


def test_checks_count_is_read_when_present(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(
        out,
        "paper",
        data={
            "data_code_check": {
                "checks": [{"name": "one"}, {"name": "two"}],
                "execution_status": "executed",
            }
        },
    )

    paper = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)])).paper("paper")

    assert paper is not None
    assert paper.checks.count_text == "2 recorded"


def test_executions_view_reads_two_valid_entries() -> None:
    """The two entry kinds the dialog must render: code plus a failed run."""
    artifact = _executions_artifact(
        [
            _execution_entry(),
            _execution_entry(
                execution_id="Xfedcba9876543210",
                file=None,
                command="Rscript model.R",
                isolation_tier="container",
                exit_code=1,
                duration_ms=250,
                failure_class="timeout",
                outcome="failed",
                output="line\n",
                code=None,
            ),
        ]
    )

    view = build_executions_view(artifact)

    assert view.available
    assert view.note == ""
    assert view.truncated is False
    assert len(view.entries) == 2
    first = view.entries[0]
    assert first.execution_id == "X0123456789abcdef"
    assert first.name == "analysis.py"
    assert first.language == "python"
    assert first.outcome == "succeeded"
    assert first.result_text == "succeeded · exit 0 · 123 ms"
    assert first.command == "python analysis.py"
    assert first.isolation_tier == "process"
    assert first.exit_code == 0
    assert first.duration_ms == 123
    assert first.failure_class is None
    assert first.output == "42\n"
    assert first.output_truncated is False
    assert first.code == "print(6 * 7)\n"
    assert first.code_truncated is False
    second = view.entries[1]
    assert second.name == "Rscript model.R"
    assert second.language == "r"
    assert second.outcome == "failed"
    assert second.result_text == "failed · timeout · 250 ms"
    assert second.output == "line\n"
    assert second.code is None


def test_executions_view_accepts_an_empty_list() -> None:
    view = build_executions_view(_executions_artifact([], truncated=True))

    assert view.available
    assert view.note == ""
    assert view.entries == ()
    assert view.truncated is True


def test_executions_view_reports_a_missing_artifact() -> None:
    view = build_executions_view(Artifact.unavailable("paper executions"))

    assert not view.available
    assert view.entries == ()
    assert "not available" in view.note


def test_executions_view_rejects_malformed_json() -> None:
    artifact = Artifact(label="executions", path=None, text="{not json", note="")

    view = build_executions_view(artifact)

    assert not view.available
    assert view.entries == ()
    assert "not available" in view.note


def test_executions_view_rejects_an_unknown_schema() -> None:
    view = build_executions_view(_executions_artifact([], schema_version="execution-artifact-v2"))

    assert not view.available
    assert view.entries == ()
    assert "schema" in view.note


def test_executions_view_rejects_a_malformed_entry() -> None:
    view = build_executions_view(_executions_artifact([{"execution_id": "X1"}]))

    assert not view.available
    assert view.entries == ()
    assert "malformed" in view.note


def test_executions_view_falls_back_from_file_to_command_to_id() -> None:
    artifact = _executions_artifact(
        [
            _execution_entry(file="analysis.py"),
            _execution_entry(execution_id="X2", file=None, command="python run.py"),
            _execution_entry(execution_id="X3", file=None, command=""),
        ]
    )

    view = build_executions_view(artifact)

    assert [entry.name for entry in view.entries] == [
        "analysis.py",
        "python run.py",
        "X3",
    ]


def test_executions_view_maps_the_code_language() -> None:
    artifact = _executions_artifact(
        [
            _execution_entry(file="analysis.py"),
            _execution_entry(file="model.r"),
            _execution_entry(file="model.R"),
            _execution_entry(file="notes.txt"),
            _execution_entry(file=None, command="python -m analysis"),
        ]
    )

    view = build_executions_view(artifact)

    assert [entry.language for entry in view.entries] == [
        "python",
        "r",
        "r",
        "text",
        "text",
    ]


def test_executions_view_clips_output_to_twenty_lines() -> None:
    output = "\n".join(f"line {index}" for index in range(25)) + "\n"
    artifact = _executions_artifact([_execution_entry(output=output)])

    entry = build_executions_view(artifact).entries[0]

    assert entry.output.splitlines() == [f"line {index}" for index in range(20)]
    assert entry.output_truncated is True


def test_executions_view_keeps_the_artifact_output_flag() -> None:
    artifact = _executions_artifact([_execution_entry(output="one line\n", output_truncated=True)])

    entry = build_executions_view(artifact).entries[0]

    assert entry.output == "one line\n"
    assert entry.output_truncated is True


def test_executions_view_keeps_the_code_truncation_flag() -> None:
    artifact = _executions_artifact([_execution_entry(code="x = 1\n", code_truncated=True)])

    entry = build_executions_view(artifact).entries[0]

    assert entry.code == "x = 1\n"
    assert entry.code_truncated is True


def test_executions_view_accepts_a_null_exit_code_for_timeouts() -> None:
    artifact = _executions_artifact(
        [
            _execution_entry(
                execution_id="Xtimeout",
                exit_code=None,
                duration_ms=250,
                failure_class="timeout",
                outcome="failed",
                output="",
                code=None,
            )
        ]
    )

    view = build_executions_view(artifact)

    assert view.available
    assert len(view.entries) == 1
    entry = view.entries[0]
    assert entry.exit_code is None
    assert entry.failure_class == "timeout"
    assert entry.result_text == "failed · timeout · 250 ms"


def test_executions_view_reports_a_failed_entry_without_exit_or_class() -> None:
    artifact = _executions_artifact(
        [
            _execution_entry(
                exit_code=None,
                failure_class=None,
                outcome="failed",
                output="",
            )
        ]
    )

    view = build_executions_view(artifact)

    assert view.available
    assert view.entries[0].result_text == "failed · no exit code · 123 ms"
    assert view.entries[0].exit_code is None


def test_clip_output_lines_reports_whether_it_cut() -> None:
    assert clip_output_lines("one\ntwo\n") == ("one\ntwo\n", False)
    assert clip_output_lines("one\ntwo\nthree", max_lines=2) == ("one\ntwo", True)


def test_run_view_builds_executions_from_the_dossier_path(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    dossier["executions"] = _write_executions(out, "paper", [_execution_entry()])

    paper = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)])).paper("paper")

    assert paper is not None
    assert paper.executions.available
    assert [entry.name for entry in paper.executions.entries] == ["analysis.py"]


def test_run_view_without_executions_key_is_unavailable(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")

    paper = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)])).paper("paper")

    assert paper is not None
    assert not paper.executions.available
    assert paper.executions.entries == ()
    assert "no executions dossier path" in paper.executions.note


def test_script_tags_are_escaped_before_markdown_rendering() -> None:
    escaped = escape_markdown("<script>alert('x')</script> **safe**")

    assert "<script>" not in escaped
    assert "&lt;script&gt;" in escaped
    assert "**safe**" in escaped


def test_artifact_outside_the_run_directory_is_unavailable(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    outside = tmp_path / "secret.md"
    _ = outside.write_text("do not read", encoding="utf-8")

    artifact = read_artifact(outside, out, label="outside")

    assert not artifact.available
    assert "outside the run directory" in artifact.note
    assert artifact.text is None


def test_artifact_missing_file_is_unavailable(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()

    artifact = read_artifact(out / "index.md", out, label="index")

    assert not artifact.available
    assert "not available" in artifact.note


def test_error_view_keeps_problem_cause_and_fix_without_a_traceback() -> None:
    class FakePreflightError(Exception):
        problem = "missing API key for role 'reviewer'"
        cause = "environment variable AIVONY_TEST_KEY is not set"
        fix = "export AIVONY_TEST_KEY or run the review with --mock"
        exit_code = 2

    error = ErrorView.from_exception(FakePreflightError())

    assert error.problem == "missing API key for role 'reviewer'"
    assert "AIVONY_TEST_KEY" in error.cause
    assert "--mock" in error.fix
    assert error.exit_code == 2
    assert "Traceback" not in error.problem
    assert "Traceback" not in error.cause
    assert "Traceback" not in error.fix


def test_unexpected_error_view_has_no_traceback() -> None:
    error = ErrorView.from_exception(ValueError("bad value"))

    assert error.problem == "bad value"
    assert error.cause == ""
    assert error.fix == ""
    assert error.exit_code is None


def test_ui_state_tracks_running_and_finished_sessions(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    state = UiState()

    session = state.create(
        folder="/tmp/paper",
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    assert session.status == "running"
    assert state.get(session.ui_id) is session
    assert state.all() == (session,)
    assert len(state) == 1

    session.finish(build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)])))
    assert session.status == "complete"

    other = state.create(folder="/tmp/other", options=RunOptions(), out_dir=str(out))
    other.fail(ErrorView.from_exception(ValueError("boom")))
    assert other.status == "error"
    assert len(state) == 2


def _history_entry(out: Path) -> RunHistoryEntry:
    """Build a published-run entry without touching the filesystem."""
    return RunHistoryEntry(
        run_id=out.name,
        out_dir=str(out),
        status="complete",
        paper_count=2,
        created_at="2026-12-09T10:00:00+00:00",
        has_run_log=True,
        has_index=True,
        has_collection_summary=False,
    )


def test_ui_state_registers_history_and_dedupes_by_out_dir(tmp_path: Path) -> None:
    out = tmp_path / "run"
    state = UiState()
    entry = _history_entry(out)

    session = state.register_history(entry)

    assert session.history
    assert session.status_hint == "complete"
    assert session.status == "complete"
    assert session.folder == ""
    assert session.created_at == entry.created_at
    assert state.get(session.ui_id) is session
    assert state.find_by_out_dir(str(out)) is session
    assert state.find_by_out_dir(str(out / "missing")) is None
    assert state.history() == (session,)
    assert state.all() == (session,)
    assert len(state) == 1

    again = state.register_history(entry)

    assert again is session
    assert len(state) == 1


def test_ui_state_history_does_not_duplicate_a_live_run(tmp_path: Path) -> None:
    out = tmp_path / "run"
    state = UiState()
    live = state.create(
        folder="/tmp/paper",
        options=RunOptions(mock=True),
        out_dir=str(out),
    )

    session = state.register_history(_history_entry(out))

    assert session is live
    assert not session.history
    assert state.history() == ()
    assert state.all() == (live,)
    assert len(state) == 1


def test_run_session_drains_progress_in_order(tmp_path: Path) -> None:
    out = tmp_path / "run"
    state = UiState()
    session = state.create(
        folder="/tmp/paper",
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    first = _progress("call-1")
    second = _progress("call-2", paper_id=None)

    assert session.live == []

    session.push_progress(first)
    session.push_progress(second)

    # The worker only enqueues; nothing is visible until the UI thread drains.
    assert session.live == []

    session.drain_progress()

    assert session.live == [first, second]

    # An empty queue is a no-op and keeps the already drained events.
    session.drain_progress()

    assert session.live == [first, second]


def test_run_session_keeps_only_the_newest_live_events(tmp_path: Path) -> None:
    out = tmp_path / "run"
    state = UiState()
    session = state.create(
        folder="/tmp/paper",
        options=RunOptions(mock=True),
        out_dir=str(out),
    )

    for index in range(120):
        session.push_progress(_progress(f"call-{index}"))
    session.drain_progress()
    total = LIVE_EVENT_CAP + 50
    for index in range(120, total):
        session.push_progress(_progress(f"call-{index}"))
    session.drain_progress()

    assert len(session.live) == LIVE_EVENT_CAP
    assert session.live[0].call.call_id == f"call-{total - LIVE_EVENT_CAP}"
    assert session.live[-1].call.call_id == f"call-{total - 1}"


def test_run_session_request_cancel_sets_the_event(tmp_path: Path) -> None:
    out = tmp_path / "run"
    state = UiState()
    session = state.create(
        folder="/tmp/paper",
        options=RunOptions(mock=True),
        out_dir=str(out),
    )

    assert isinstance(session.cancel_event, threading.Event)
    assert not session.cancel_requested
    assert not session.cancel_event.is_set()

    session.request_cancel()

    assert session.cancel_requested
    assert session.cancel_event.is_set()

    # The request is idempotent: a second click changes nothing.
    session.request_cancel()

    assert session.cancel_requested
    assert session.cancel_event.is_set()


def test_debug_artifacts_are_named_but_not_read(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    dossier = _write_dossier(out, "paper")
    _ = (out / "debug.json").write_text('{"events": ["secret paper text"]}', encoding="utf-8")
    _ = (out / "debug.jsonl").write_text("", encoding="utf-8")

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    assert len(view.debug_paths) == 2
    assert all("debug." in path for path in view.debug_paths)
    assert all("secret paper text" not in path for path in view.debug_paths)


_CONFIG_TOML = """
default_provider = "openrouter"
data_root = "~/.aivony"
out_root = "~/.aivony/out"
execution_policy = "disabled"
vision_enabled = false
too_long_threshold = 0.9

[[providers]]
id = "openrouter"
base_url = "https://openrouter.ai/api/v1"
api_key_env = "AIVONY_OPENROUTER_KEY"
tier = "free"
supports_json = true
supports_json_schema = false
supports_vision = false
max_context = 128000
# A stray secret-like field must never reach the preview.
api_key = "sk-must-not-appear"

[roles.reviewer]
provider_id = "openrouter"
model = "openrouter/auto"

[caps]
claims_per_paper = 12
preview_rows = 5

[budget]
max_requests = 32
budget_usd = 1.0
"""


def test_config_summary_reads_the_preview_groups() -> None:
    summary = build_config_summary(_CONFIG_TOML)

    assert summary is not None
    assert [provider.provider_id for provider in summary.providers] == ["openrouter"]
    provider = summary.providers[0]
    assert provider.api_key_env == "AIVONY_OPENROUTER_KEY"
    assert provider.base_url == "https://openrouter.ai/api/v1"
    assert provider.tier == "free"
    assert provider.supports == ("json",)
    assert provider.max_context == "128000"
    assert provider.max_output_tokens == "not set"
    assert provider.api_format == "openai"
    assert [role.role for role in summary.roles] == ["reviewer"]
    assert summary.roles[0].provider_id == "openrouter"
    assert summary.roles[0].model == "openrouter/auto"
    caps = {item.label: item.value for item in summary.caps}
    assert caps["claims_per_paper"] == "12"
    assert caps["preview_rows"] == "5"
    assert caps["preview_chars"] == "not set"
    budget = {item.label: item.value for item in summary.budget}
    assert budget["max_requests"] == "32"
    assert budget["budget_usd"] == "1.0"
    assert budget["deadline_seconds"] == "not set"
    roots = {item.label: item.value for item in summary.roots}
    assert roots["default_provider"] == "openrouter"
    assert roots["data_root"] == "~/.aivony"
    assert roots["out_root"] == "~/.aivony/out"
    assert roots["manifest_path"] == "not set"
    toggles = {item.label: item.value for item in summary.toggles}
    assert toggles["execution_policy"] == "disabled"
    assert toggles["vision_enabled"] == "false"
    assert toggles["too_long_threshold"] == "0.9"
    assert "sk-must-not-appear" not in repr(summary)


def test_config_summary_rejects_invalid_toml() -> None:
    assert build_config_summary("not toml [") is None
    assert build_config_summary("[[providers]\n") is None


def test_config_summary_reads_the_provider_api_format() -> None:
    summary = build_config_summary(
        """
[[providers]]
id = "claude"
base_url = "https://api.anthropic.com/v1"
api_key_env = "AIVONY_ANTHROPIC_KEY"
api_format = "anthropic"
"""
    )

    assert summary is not None
    assert summary.providers[0].api_format == "anthropic"


def test_config_summary_tolerates_mistyped_tables() -> None:
    summary = build_config_summary('providers = "nope"\nroles = 3\ncaps = []\n')

    assert summary is not None
    assert summary.providers == ()
    assert summary.roles == ()
    assert {item.value for item in summary.caps} == {"not set"}


def test_paper_reasoning_reads_calls_in_order(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "alpha")
    _ = _write_reasoning(
        out,
        "alpha",
        _reasoning_artifact(
            [
                _reasoning_call(
                    "call-1",
                    role="reviewer",
                    model="model-a",
                    reasoning="first thought",
                    reasoning_tokens=12,
                ),
                _reasoning_call(
                    "call-2",
                    role="inspector",
                    model=None,
                    reasoning="second thought",
                    truncated=True,
                ),
            ],
            paper_id="alpha",
        ),
    )

    view = build_run_view(_run(out, [_paper("alpha", dossier_paths=dossier)]))
    reasoning = view.papers[0].reasoning

    assert reasoning.available
    assert reasoning.note is None
    assert reasoning.truncated is False
    assert reasoning.path.endswith(".reasoning/papers/alpha.json")
    assert [call.role for call in reasoning.calls] == ["reviewer", "inspector"]
    assert reasoning.calls[0].model == "model-a"
    assert reasoning.calls[0].text == "first thought"
    assert reasoning.calls[0].reasoning_tokens == 12
    assert reasoning.calls[0].truncated is False
    assert reasoning.calls[1].model is None
    assert reasoning.calls[1].text == "second thought"
    assert reasoning.calls[1].truncated is True


def test_collection_reasoning_is_read_from_the_run_root(tmp_path: Path) -> None:
    out = tmp_path / "run"
    out.mkdir()
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "collection",
        _reasoning_artifact([_reasoning_call("call-1", role="summarizer")], paper_id=None),
    )

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    assert view.collection_reasoning.available
    assert view.collection_reasoning.note is None
    assert view.collection_reasoning.path.endswith(".reasoning/collection.json")
    assert [call.role for call in view.collection_reasoning.calls] == ["summarizer"]


def test_missing_reasoning_is_not_available(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    reasoning = view.papers[0].reasoning

    assert reasoning.available is False
    assert reasoning.calls == ()
    assert reasoning.truncated is False
    assert reasoning.note is not None
    assert "was not published" in reasoning.note
    assert "reasoning/papers/paper.json" in reasoning.path


def test_malformed_reasoning_degrades_without_raising(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    payloads = (
        "{not json",
        json.dumps({"run_id": "run", "calls": [{"call_id": "only"}]}),
        json.dumps({"run_id": "run", "unexpected": True}),
    )

    for payload in payloads:
        _ = _write_reasoning(out, "paper", payload)
        view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))
        reasoning = view.papers[0].reasoning
        assert reasoning.available is False
        assert reasoning.calls == ()
        assert reasoning.note == "not available: the reasoning artifact is malformed"


def test_empty_reasoning_is_not_available(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(out, "paper", _reasoning_artifact([], paper_id="paper"))

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    reasoning = view.papers[0].reasoning

    assert reasoning.available is False
    assert reasoning.calls == ()
    assert reasoning.note == "not available: no reasoning was recorded"


def test_truncated_reasoning_flag_is_copied(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "paper",
        _reasoning_artifact(
            [_reasoning_call("call-1", truncated=True)],
            paper_id="paper",
            truncated=True,
        ),
    )

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    reasoning = view.papers[0].reasoning

    assert reasoning.available
    assert reasoning.truncated is True
    assert reasoning.calls[0].truncated is True


def test_reasoning_from_another_run_is_not_available(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "paper",
        _reasoning_artifact(
            [_reasoning_call("call-1")],
            run_id="another-run",
            paper_id="paper",
        ),
    )

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    reasoning = view.papers[0].reasoning

    assert reasoning.available is False
    assert reasoning.calls == ()
    assert reasoning.note == (
        "not available: the reasoning artifact belongs to another run or paper"
    )


def test_reasoning_for_another_paper_is_not_available(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "paper",
        _reasoning_artifact([_reasoning_call("call-1")], paper_id="another-paper"),
    )

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    reasoning = view.papers[0].reasoning

    assert reasoning.available is False
    assert reasoning.calls == ()
    assert reasoning.note == (
        "not available: the reasoning artifact belongs to another run or paper"
    )


def test_collection_reasoning_with_a_paper_id_is_not_available(tmp_path: Path) -> None:
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "collection",
        _reasoning_artifact([_reasoning_call("call-1", role="summarizer")], paper_id="paper"),
    )

    view = build_run_view(_run(out, [_paper("paper", dossier_paths=dossier)]))

    reasoning = view.collection_reasoning

    assert reasoning.available is False
    assert reasoning.calls == ()
    assert reasoning.note == (
        "not available: the reasoning artifact belongs to another run or paper"
    )


def _vision_document(**provider_overrides: Any) -> dict[str, Any]:
    """Build a raw configuration document with a vision role and one provider."""
    provider: dict[str, Any] = {
        "id": "vision-provider",
        "supports_vision": True,
        "supports_json": True,
        "max_context": 4096,
    }
    provider.update(provider_overrides)
    return {
        "providers": [provider],
        "roles": {"vision": {"provider_id": "vision-provider", "model": "vision-model"}},
    }


def test_vision_configuration_problem_requires_a_role() -> None:
    assert vision_configuration_problem({}) == "no vision role is configured"
    assert (
        vision_configuration_problem({"roles": {"reviewer": {"provider_id": "p"}}})
        == "no vision role is configured"
    )


def test_vision_configuration_problem_accepts_a_ready_provider() -> None:
    assert vision_configuration_problem(_vision_document()) is None


def test_vision_configuration_problem_requires_a_provider_and_model() -> None:
    document = _vision_document()
    document["roles"]["vision"] = {"provider_id": "vision-provider"}
    assert vision_configuration_problem(document) == "the vision role has no model"

    document = _vision_document()
    document["roles"]["vision"] = {"provider_id": "missing", "model": "model"}
    assert vision_configuration_problem(document) == "provider 'missing' is not defined"


def test_vision_configuration_problem_checks_capabilities_and_context() -> None:
    problem = vision_configuration_problem(_vision_document(supports_vision=False))
    assert problem is not None and "supports_vision" in problem

    problem = vision_configuration_problem(_vision_document(supports_json=False))
    assert problem is not None and "supports_json" in problem

    problem = vision_configuration_problem(_vision_document(max_context=2048))
    assert problem is not None and "max_context" in problem
