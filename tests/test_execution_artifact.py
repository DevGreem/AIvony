"""Unit tests for the per-paper execution artifact builder.

The tests never run code or call a provider: they feed synthetic execution
records and audit entries to the builder and inspect the frozen JSON contract.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aivony.service.executions import build_execution_artifact, execution_artifact_json
from aivony.types import (
    EXECUTION_ARTIFACT_SCHEMA_VERSION,
    MAX_EXECUTION_CODE_CHARS,
    MAX_EXECUTION_ENTRIES,
    MAX_EXECUTION_OUTPUT_CHARS,
    MAX_EXECUTION_OUTPUT_LINES,
    ExecutionArtifact,
    ExecutionRecord,
    IsolationTier,
)


def _record(
    execution_id: str = "X0123456789abcdef",
    *,
    command: str = "python analysis.py",
    exit_code: int | None = 0,
    failure_class: str | None = None,
    output_summary: str = "42\n",
) -> ExecutionRecord:
    """Build one deterministic execution record."""
    return ExecutionRecord(
        execution_id=execution_id,
        run_id="run",
        paper_id="paper",
        command=command,
        isolation_tier=IsolationTier.PROCESS,
        exit_code=exit_code,
        duration_ms=123,
        input_hash="input-hash",
        output_hash="output-hash",
        failure_class=failure_class,
        output_summary=output_summary,
    )


def _audit(execution_id: str, file: str | None = "analysis.py") -> dict[str, Any]:
    """Build one audit entry as the inspector records it."""
    arguments: dict[str, Any] = {} if file is None else {"file": file}
    return {
        "index": 1,
        "name": "run_code",
        "status": "ok",
        "arguments": arguments,
        "execution_id": execution_id,
    }


def _build(
    paper: Path,
    executions: list[ExecutionRecord],
    audit: list[dict[str, Any]],
) -> ExecutionArtifact | None:
    """Call the builder with the fixed run and paper identifiers."""
    return build_execution_artifact(
        run_id="run",
        paper_id="paper",
        paper_dir=paper,
        executions=executions,
        audit=audit,
    )


def test_builds_an_artifact_with_the_contract_fields(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    _ = (paper / "analysis.py").write_text("print(6 * 7)\n", encoding="utf-8")
    execution = _record()

    artifact = _build(paper, [execution], [_audit(execution.execution_id)])

    assert artifact is not None
    assert artifact.schema_version == EXECUTION_ARTIFACT_SCHEMA_VERSION
    assert artifact.run_id == "run"
    assert artifact.paper_id == "paper"
    assert artifact.truncated is False
    assert len(artifact.executions) == 1
    entry = artifact.executions[0]
    assert entry.execution_id == execution.execution_id
    assert entry.file == "analysis.py"
    assert entry.command == "python analysis.py"
    assert entry.isolation_tier == "process"
    assert entry.exit_code == 0
    assert entry.duration_ms == 123
    assert entry.failure_class is None
    assert entry.outcome == "succeeded"
    assert entry.output == "42\n"
    assert entry.output_truncated is False
    assert entry.code == "print(6 * 7)\n"
    assert entry.code_truncated is False


def test_artifact_json_matches_the_frozen_contract(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    _ = (paper / "analysis.py").write_text("print(6 * 7)\n", encoding="utf-8")
    execution = _record()

    artifact = _build(paper, [execution], [_audit(execution.execution_id)])
    assert artifact is not None
    raw = execution_artifact_json(artifact)

    assert raw.endswith("\n")
    assert json.loads(raw) == {
        "schema_version": "execution-artifact-v1",
        "run_id": "run",
        "paper_id": "paper",
        "truncated": False,
        "executions": [
            {
                "execution_id": "X0123456789abcdef",
                "file": "analysis.py",
                "command": "python analysis.py",
                "isolation_tier": "process",
                "exit_code": 0,
                "duration_ms": 123,
                "failure_class": None,
                "outcome": "succeeded",
                "output": "42\n",
                "output_truncated": False,
                "code": "print(6 * 7)\n",
                "code_truncated": False,
            }
        ],
    }


def test_output_is_clipped_to_twenty_lines(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    summary = "\n".join(f"line {index}" for index in range(1, 26)) + "\n"
    execution = _record(output_summary=summary)

    artifact = _build(paper, [execution], [_audit(execution.execution_id, file=None)])

    assert artifact is not None
    entry = artifact.executions[0]
    assert entry.output == "\n".join(f"line {index}" for index in range(1, 21)) + "\n"
    assert len(entry.output.splitlines()) == MAX_EXECUTION_OUTPUT_LINES
    assert entry.output_truncated is True
    assert entry.file == "analysis.py"


def test_output_is_clipped_to_the_character_cap(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    execution = _record(output_summary="x" * (MAX_EXECUTION_OUTPUT_CHARS + 500))

    artifact = _build(paper, [execution], [_audit(execution.execution_id)])

    assert artifact is not None
    entry = artifact.executions[0]
    assert entry.output == "x" * MAX_EXECUTION_OUTPUT_CHARS
    assert entry.output_truncated is True


def test_code_is_clipped_to_the_character_cap(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    source = "y" * (MAX_EXECUTION_CODE_CHARS + 50)
    _ = (paper / "analysis.py").write_text(source, encoding="utf-8")
    execution = _record()

    artifact = _build(paper, [execution], [_audit(execution.execution_id)])

    assert artifact is not None
    entry = artifact.executions[0]
    assert entry.code == "y" * MAX_EXECUTION_CODE_CHARS
    assert entry.code_truncated is True


def test_missing_and_unsafe_files_leave_code_null(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    _ = (tmp_path / "outside.py").write_text("secret = 1\n", encoding="utf-8")
    missing = _record("Xmissing")
    unsafe = _record("Xunsafe")

    artifact = _build(
        paper,
        [missing, unsafe],
        [_audit(missing.execution_id, "missing.py"), _audit(unsafe.execution_id, "../outside.py")],
    )

    assert artifact is not None
    missing_entry, unsafe_entry = artifact.executions
    assert missing_entry.file == "missing.py"
    assert missing_entry.code is None
    assert missing_entry.code_truncated is False
    assert unsafe_entry.file == "../outside.py"
    assert unsafe_entry.code is None
    assert unsafe_entry.code_truncated is False


def test_a_symlink_escaping_the_paper_folder_is_not_read(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    outside = tmp_path / "outside.py"
    _ = outside.write_text("secret = 1\n", encoding="utf-8")
    try:
        (paper / "linked.py").symlink_to(outside)
    except OSError:
        return
    execution = _record()

    artifact = _build(paper, [execution], [_audit(execution.execution_id, "linked.py")])

    assert artifact is not None
    assert artifact.executions[0].code is None


def test_no_executions_returns_none(tmp_path: Path) -> None:
    assert _build(tmp_path, [], []) is None


def test_outcome_follows_failure_class_and_exit_code(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    failure = _record("Xfailure", exit_code=1)
    nonzero = _record("Xnonzero", exit_code=2)
    failed_class = _record("Xclass", exit_code=0, failure_class="timeout")
    quiet = _record("Xquiet", output_summary="")

    artifact = _build(
        paper,
        [failure, nonzero, failed_class, quiet],
        [
            _audit(failure.execution_id, file=None),
            _audit(nonzero.execution_id, file=None),
            _audit(failed_class.execution_id, file=None),
            _audit(quiet.execution_id, file=None),
        ],
    )

    assert artifact is not None
    assert [entry.outcome for entry in artifact.executions] == [
        "failed",
        "failed",
        "failed",
        "succeeded",
    ]
    assert artifact.executions[3].output == ""
    assert artifact.executions[3].output_truncated is False


def test_audit_file_is_preferred_and_command_is_the_fallback(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    _ = (paper / "analysis.py").write_text("print(42)\n", encoding="utf-8")
    _ = (paper / "other.py").write_text("print(0)\n", encoding="utf-8")
    audited = _record("Xaudited", command="python other.py")
    fallback = _record("Xfallback", command="python analysis.py")
    scriptless = _record("Xscriptless", command="python -c 'print(1)'")

    artifact = _build(
        paper,
        [audited, fallback, scriptless],
        [
            _audit(audited.execution_id, "analysis.py"),
            _audit(fallback.execution_id, file=None),
            _audit(scriptless.execution_id, file=None),
        ],
    )

    assert artifact is not None
    audited_entry, fallback_entry, scriptless_entry = artifact.executions
    assert audited_entry.file == "analysis.py"
    assert audited_entry.code == "print(42)\n"
    assert fallback_entry.file == "analysis.py"
    assert fallback_entry.code == "print(42)\n"
    assert scriptless_entry.file is None
    assert scriptless_entry.code is None


def test_more_than_one_hundred_executions_are_truncated(tmp_path: Path) -> None:
    paper = tmp_path / "paper"
    paper.mkdir()
    executions = [_record(f"X{index:04d}", output_summary="") for index in range(101)]
    audit = [_audit(record.execution_id, file=None) for record in executions]

    artifact = _build(paper, executions, audit)

    assert artifact is not None
    assert len(artifact.executions) == MAX_EXECUTION_ENTRIES
    assert artifact.executions[0].execution_id == "X0000"
    assert artifact.executions[-1].execution_id == "X0099"
    assert artifact.truncated is True
