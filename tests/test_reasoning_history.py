"""Reasoning across a published run loaded from history.

The tests rebuild a run from its files with ``DefaultRunHistory`` and expose it
through the UI view model, fixing the ``.reasoning/papers/`` path and the
run/paper identity. They never import NiceGUI and never open SQLite.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aivony.service.history import DefaultRunHistory
from aivony.ui.state import build_run_view


def _write_json(path: Path, payload: object) -> None:
    """Write one JSON file, creating its parent directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _write_paper(run: Path, paper_id: str) -> None:
    """Publish one readable dossier pair under the run directory."""
    paper = run / paper_id
    _write_json(
        paper / "dossier.json",
        {"paper_id": paper_id, "status": "ok", "failure_reason": None},
    )
    _ = (paper / "dossier.md").write_text(f"# {paper_id}\n\nReadable.\n", encoding="utf-8")


def _write_run_log(run: Path, paper_id: str) -> None:
    """Write the minimal run log ``DefaultRunHistory`` expects."""
    _write_json(
        run / "run_log.json",
        {
            "run_id": run.name,
            "status": "complete",
            "started_at": "2026-12-09T10:00:00+00:00",
            "papers": [
                {
                    "paper_id": paper_id,
                    "status": "ok",
                    "validation_status": "ok",
                }
            ],
        },
    )


def _write_reasoning(run: Path, paper_id: str) -> Path:
    """Publish a paper reasoning artifact attributed to this run and paper."""
    path = run / ".reasoning" / "papers" / f"{paper_id}.json"
    _write_json(
        path,
        {
            "schema_version": "1.0",
            "run_id": run.name,
            "paper_id": paper_id,
            "truncated": False,
            "calls": [
                {
                    "call_id": "call-1",
                    "role": "reviewer",
                    "provider_id": "opencode",
                    "model": "deepseek-v4.1-flash",
                    "created_at": "2026-12-09T10:00:01+00:00",
                    "reasoning": "traced thought",
                    "reasoning_tokens": 7,
                    "truncated": False,
                }
            ],
        },
    )
    return path


def _build_run(root: Path, paper_id: str, *, with_reasoning: bool) -> Path:
    """Create one published run, optionally with its reasoning artifact."""
    run = root / "20261209-120000"
    _write_paper(run, paper_id)
    _write_run_log(run, paper_id)
    if with_reasoning:
        _ = _write_reasoning(run, paper_id)
    return run


def test_history_run_exposes_its_paper_reasoning(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = _build_run(root, "paper-1", with_reasoning=True)

    history = DefaultRunHistory(root=root)
    entries = history.list_runs()
    assert [entry.run_id for entry in entries] == [run.name]
    assert entries[0].has_run_log is True

    result = history.load_run(str(run))
    assert result is not None
    assert result.run_id == run.name
    assert result.out_dir == str(run.resolve())

    view = build_run_view(result)
    paper = view.paper("paper-1")
    assert paper is not None
    reasoning = paper.reasoning
    assert reasoning.available is True
    assert reasoning.note is None
    assert reasoning.path.endswith(".reasoning/papers/paper-1.json")
    assert [call.text for call in reasoning.calls] == ["traced thought"]
    assert reasoning.calls[0].role == "reviewer"
    assert reasoning.calls[0].model == "deepseek-v4.1-flash"


def test_history_run_without_the_artifact_reports_it_missing(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = _build_run(root, "paper-1", with_reasoning=False)

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    view = build_run_view(result)
    paper = view.paper("paper-1")
    assert paper is not None
    reasoning = paper.reasoning
    assert reasoning.available is False
    assert reasoning.calls == ()
    assert reasoning.note is not None
    assert "not available" in reasoning.note


def test_reasoning_from_another_run_is_not_shown(tmp_path: Path) -> None:
    root = tmp_path / "out"
    run = _build_run(root, "paper-1", with_reasoning=True)
    artifact = run / ".reasoning" / "papers" / "paper-1.json"
    payload: dict[str, Any] = json.loads(artifact.read_text(encoding="utf-8"))
    payload["run_id"] = "another-run"
    _write_json(artifact, payload)

    result = DefaultRunHistory(root=root).load_run(str(run))

    assert result is not None
    paper = build_run_view(result).paper("paper-1")
    assert paper is not None
    assert paper.reasoning.available is False
    assert paper.reasoning.note == (
        "not available: the reasoning artifact belongs to another run or paper"
    )
