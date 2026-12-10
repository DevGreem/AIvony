"""Offline tests for the published-run history backend.

The tests build temporary output trees with real dossier and run-log files.
They never open SQLite, call a provider, or import NiceGUI: the backend under
test reads the same files a restarted UI would find.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, cast

import pytest

import aivony.service.history as history_module
from aivony.service.history import DefaultRunHistory
from aivony.types import AppConfig


def _write_json(path: Path, payload: object) -> None:
    """Write one JSON file, creating its parent directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_paper(
    run: Path,
    paper_id: str = "paper",
    *,
    status: str = "ok",
    failure_reason: str | None = None,
    validation: bool = False,
) -> Path:
    """Publish one dossier pair and optionally a validation report."""
    paper = run / paper_id
    _write_json(
        paper / "dossier.json",
        {"paper_id": paper_id, "status": status, "failure_reason": failure_reason},
    )
    _ = (paper / "dossier.md").write_text(f"# {paper_id}\n\nReadable.\n", encoding="utf-8")
    if validation:
        _write_json(paper / "validation.json", {"ok": False})
    return paper


def _write_run(
    run: Path,
    *,
    paper_status: str = "ok",
    validation_status: str = "ok",
    failure_reason: str | None = None,
    validation_file: bool = False,
    run_log: bool = True,
    name: str | None = None,
    include_name: bool = True,
    started_at: str = "2026-12-09T10:00:00+00:00",
    ended_at: str | None = None,
    paper_ended_at: str | None = None,
) -> None:
    """Build one published run with a matching run log by default."""
    _write_paper(
        run,
        status=paper_status,
        failure_reason=failure_reason,
        validation=validation_file,
    )
    if not run_log:
        return
    complete = paper_status == "ok" and validation_status == "ok"
    document: dict[str, Any] = {
        "run_id": run.name,
        "status": "complete" if complete else "partial",
        "started_at": started_at,
        "papers": [
            {
                "paper_id": "paper",
                "status": paper_status,
                "failure_reason": failure_reason,
                "validation_status": validation_status,
                "started_at": started_at,
            }
        ],
    }
    if include_name:
        document["name"] = name
    if ended_at is not None:
        document["ended_at"] = ended_at
    if paper_ended_at is not None:
        papers = cast(list[dict[str, Any]], document["papers"])
        papers[0]["ended_at"] = paper_ended_at
    _write_json(run / "run_log.json", document)


def test_list_runs_reads_published_runs_newest_first(tmp_path: Path) -> None:
    root = tmp_path / "out"
    older = root / "older-run"
    newer = root / "newer-run"
    _write_run(older)
    _write_run(newer)
    _ = (newer / "index.md").write_text("# Collection index\n", encoding="utf-8")
    _ = (newer / "collection_summary.md").write_text("# Summary\n", encoding="utf-8")
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(newer, (1_700_000_100, 1_700_000_100))

    history = DefaultRunHistory(root=root)
    entries = history.list_runs()

    assert [entry.run_id for entry in entries] == ["newer-run", "older-run"]
    newest = entries[0]
    assert newest.out_dir == str(newer.resolve())
    assert newest.status == "complete"
    assert newest.paper_count == 1
    assert newest.created_at == "2026-12-09T10:00:00+00:00"
    assert newest.has_run_log
    assert newest.has_index
    assert newest.has_collection_summary
    assert not entries[1].has_index
    assert not entries[1].has_collection_summary


def test_old_run_without_run_log_is_discovered_from_its_dossier(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "old-run"
    _write_paper(run)
    os.utime(run, (1_700_000_000, 1_700_000_000))

    history = DefaultRunHistory(root=root)
    entries = history.list_runs()

    assert len(entries) == 1
    assert entries[0].has_run_log is False
    assert entries[0].status == "published"
    assert entries[0].paper_count == 1
    assert entries[0].created_at.endswith("+00:00")
    assert entries[0].name is None
    assert entries[0].elapsed_ms is None

    result = history.load_run(str(run))
    assert result is not None
    assert result.run_id == "old-run"
    assert result.out_dir == str(run.resolve())
    assert result.exit_code == 0
    assert result.errors == []
    assert result.checks_enabled
    assert result.artifacts == {}
    assert result.name is None
    assert result.elapsed_ms is None
    assert len(result.papers) == 1
    paper = result.papers[0]
    assert paper.paper_id == "paper"
    assert paper.status == "ok"
    assert paper.validation_status == "ok"
    assert paper.error is None
    assert paper.elapsed_ms is None
    assert set(paper.dossier_paths) == {"json", "markdown"}


def test_old_run_with_validation_report_fails_validation(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "invalid-run"
    _write_paper(run, status="failed", failure_reason="validation_failed", validation=True)

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    assert result.exit_code == 4
    assert result.papers[0].validation_status == "validation_failed"
    assert result.papers[0].error == "validation_failed"
    assert "validation" in result.papers[0].dossier_paths


def test_directories_without_a_run_log_or_dossier_are_ignored(tmp_path: Path) -> None:
    root = tmp_path / "out"
    empty = root / "empty"
    empty.mkdir(parents=True)
    hidden = root / ".staging"
    _write_run(hidden, run_log=False)
    plain_file = root / "not-a-run.txt"
    _ = plain_file.write_text("x", encoding="utf-8")

    history = DefaultRunHistory(root=root)

    assert history.list_runs() == []
    assert history.load_run(str(empty)) is None


def test_load_run_refuses_a_path_outside_the_output_root(tmp_path: Path) -> None:
    root = tmp_path / "out"
    inside = root / "run"
    _write_run(inside)
    outside = tmp_path / "outside"
    _write_run(outside)

    history = DefaultRunHistory(root=root)

    assert history.load_run(str(outside)) is None
    assert history.load_run(str(root.parent)) is None


def test_load_run_refuses_a_symlink_escaping_the_output_root(tmp_path: Path) -> None:
    root = tmp_path / "out"
    root.mkdir()
    outside = tmp_path / "outside"
    _write_run(outside)
    escape = root / "escape"
    try:
        escape.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("the platform does not support directory symlinks")

    assert DefaultRunHistory(root=root).load_run(str(escape)) is None


def test_malformed_run_log_falls_back_to_the_dossiers(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "broken-log"
    _write_paper(run, status="failed", failure_reason="parse_failed")
    _ = (run / "run_log.json").write_text("not json [", encoding="utf-8")

    history = DefaultRunHistory(root=root)
    entries = history.list_runs()
    result = history.load_run(str(run))

    assert len(entries) == 1
    assert entries[0].has_run_log is True
    assert entries[0].status == "published"
    assert entries[0].paper_count == 1
    assert result is not None
    assert result.exit_code == 3
    assert result.papers[0].status == "failed"
    assert result.papers[0].error == "parse_failed"


def test_run_log_validation_failure_sets_exit_four(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "invalid-log"
    _write_run(
        run,
        paper_status="failed",
        validation_status="validation_failed",
        failure_reason="validation_failed",
        validation_file=True,
    )

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    assert result.exit_code == 4
    assert result.papers[0].validation_status == "validation_failed"
    assert result.papers[0].error == "validation_failed"
    assert result.papers[0].dossier_paths["validation"].endswith("validation.json")


def test_run_log_failure_without_validation_sets_exit_three(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "failed-log"
    _write_run(run, paper_status="failed", failure_reason="model_unavailable")

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    assert result.exit_code == 3
    assert result.papers[0].error == "model_unavailable"


def test_run_log_with_an_unsafe_paper_id_is_ignored(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "unsafe-log"
    _write_paper(run)
    _write_json(
        run / "run_log.json",
        {
            "run_id": "unsafe-log",
            "status": "complete",
            "papers": [
                {"paper_id": "../escape", "status": "ok", "validation_status": "ok"},
                {"paper_id": "paper", "status": "ok", "validation_status": "ok"},
            ],
        },
    )

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    assert [paper.paper_id for paper in result.papers] == ["paper"]


def test_run_log_artifacts_are_reported_when_present(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "artifacts"
    _write_run(run)
    _ = (run / "index.md").write_text("# Index\n", encoding="utf-8")
    _ = (run / "collection_summary.md").write_text("# Summary\n", encoding="utf-8")

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    assert set(result.artifacts) == {"run_log", "index", "collection_summary"}
    assert result.artifacts["run_log"].endswith("run_log.json")


def test_run_log_name_and_timing_are_projected(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "named-run"
    _write_run(
        run,
        name="baseline",
        ended_at="2026-12-09T10:00:02.500000+00:00",
        paper_ended_at="2026-12-09T10:00:01.250000+00:00",
    )

    entry = DefaultRunHistory(root=root).list_runs()[0]
    result = DefaultRunHistory(root=root).load_run(str(run))

    assert entry.name == "baseline"
    assert entry.elapsed_ms == 2500
    assert result is not None
    assert result.name == "baseline"
    assert result.elapsed_ms == 2500
    assert result.papers[0].elapsed_ms == 1250


def test_old_run_log_without_name_or_end_time_degrades_to_none(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "old-log"
    _write_run(run, include_name=False)

    entry = DefaultRunHistory(root=root).list_runs()[0]
    result = DefaultRunHistory(root=root).load_run(str(run))

    assert entry.name is None
    assert entry.elapsed_ms is None
    assert result is not None
    assert result.name is None
    assert result.elapsed_ms is None
    assert result.papers[0].elapsed_ms is None


def test_malformed_run_log_timestamps_degrade_to_no_elapsed(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "bad-time"
    _write_run(run, ended_at="not-a-timestamp", paper_ended_at="not-a-timestamp")

    entry = DefaultRunHistory(root=root).list_runs()[0]
    result = DefaultRunHistory(root=root).load_run(str(run))

    assert entry.elapsed_ms is None
    assert result is not None
    assert result.elapsed_ms is None
    assert result.papers[0].elapsed_ms is None


def test_mixed_naive_and_aware_run_log_timestamps_degrade_to_no_elapsed(
    tmp_path: Path,
) -> None:
    root = tmp_path / "out"
    run = root / "mixed-time"
    _write_run(
        run,
        started_at="2026-12-09T10:00:00",
        ended_at="2026-12-09T10:00:02.500000+00:00",
        paper_ended_at="2026-12-09T10:00:01.250000+00:00",
    )

    entries = DefaultRunHistory(root=root).list_runs()
    result = DefaultRunHistory(root=root).load_run(str(run))

    assert len(entries) == 1
    assert entries[0].elapsed_ms is None
    assert result is not None
    assert result.elapsed_ms is None
    assert result.papers[0].elapsed_ms is None


@pytest.mark.parametrize("bad_name", ["x" * 81, "bad\nname", "bad\tname"])
def test_malformed_run_log_name_degrades_to_none(tmp_path: Path, bad_name: str) -> None:
    root = tmp_path / "out"
    run = root / "bad-name"
    _write_run(run, name=bad_name)

    entry = DefaultRunHistory(root=root).list_runs()[0]
    result = DefaultRunHistory(root=root).load_run(str(run))

    assert entry.name is None
    assert result is not None
    assert result.name is None


def _write_executions(paper: Path) -> None:
    """Publish a minimal execution artifact for one paper directory."""
    _write_json(
        paper / "executions.json",
        {
            "schema_version": "execution-artifact-v1",
            "run_id": paper.parent.name,
            "paper_id": paper.name,
            "truncated": False,
            "executions": [],
        },
    )


def test_run_log_paper_exposes_the_execution_artifact(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "with-executions"
    _write_run(run)
    _write_executions(run / "paper")

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    paper = result.papers[0]
    assert set(paper.dossier_paths) == {"json", "markdown", "executions"}
    assert paper.dossier_paths["executions"].endswith("executions.json")


def test_dossier_fallback_paper_exposes_the_execution_artifact(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "old-with-executions"
    _write_paper(run)
    _write_executions(run / "paper")

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    paper = result.papers[0]
    assert set(paper.dossier_paths) == {"json", "markdown", "executions"}
    assert paper.dossier_paths["executions"].endswith("executions.json")


def test_out_root_prefers_config_then_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_root = tmp_path / "config-out"
    env_root = tmp_path / "env-out"
    monkeypatch.setenv("AIVONY_OUT", str(env_root))
    monkeypatch.setattr(
        history_module,
        "load_app_config",
        lambda: AppConfig(out_root=str(config_root)),
    )

    assert DefaultRunHistory().out_root() == config_root

    monkeypatch.setattr(history_module, "load_app_config", lambda: AppConfig())
    assert DefaultRunHistory().out_root() == env_root


def test_out_root_expands_home_and_ignores_an_invalid_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AIVONY_OUT", "~/runs")
    monkeypatch.setattr(
        history_module,
        "load_app_config",
        lambda: AppConfig(out_root="~/configured"),
    )

    assert DefaultRunHistory().out_root() == tmp_path / "home" / "configured"

    def broken_config() -> AppConfig:
        raise history_module.ConfigError("invalid")

    monkeypatch.setattr(history_module, "load_app_config", broken_config)
    assert DefaultRunHistory().out_root() == tmp_path / "home" / "runs"

    monkeypatch.delenv("AIVONY_OUT")
    fallback = DefaultRunHistory().out_root()
    assert fallback.name == "out"
    assert fallback.parent.name == ".aivony"


def test_entry_model_has_the_documented_fields(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = root / "entry"
    _write_run(run)

    entry = DefaultRunHistory(root=root).list_runs()[0]

    payload: dict[str, Any] = entry.model_dump()
    assert set(payload) == {
        "run_id",
        "name",
        "out_dir",
        "status",
        "paper_count",
        "created_at",
        "elapsed_ms",
        "has_run_log",
        "has_index",
        "has_collection_summary",
    }
