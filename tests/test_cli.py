"""CLI commands, JSON stdout cleanliness, and exit codes."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import aivony.cli.main as main_module
from aivony.cli.main import app
from aivony.cli.output import format_elapsed_ms
from aivony.llm import LLMClient, LLMError
from aivony.service import ReviewService
from aivony.store import Database, Repository
from aivony.types import AppConfig, LLMRequest, LLMResponse, Role

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_REPO_ROOT = Path(__file__).resolve().parents[1]
_KEY_VAR = "AIVONY_CLI_TEST_KEY"
_REAL_REVIEW_SERVICE = main_module.ReviewService


class _FailingLLM:
    """Delegate to the fixture client but fail the selected papers."""

    def __init__(self, delegate: LLMClient, papers: frozenset[str] = frozenset()) -> None:
        self._delegate: LLMClient = delegate
        self._papers: frozenset[str] = papers

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Fail a target paper; an empty target set fails every paper."""
        if not self._papers or (request.paper_id is not None and request.paper_id in self._papers):
            raise LLMError("model_unavailable", "simulated provider failure")
        return self._delegate.complete(role, request)


class _InvalidRecommendationLLM:
    """Delegate to the fixture client but return a wrong recommendation."""

    def __init__(self, delegate: LLMClient, papers: frozenset[str] = frozenset()) -> None:
        self._delegate: LLMClient = delegate
        self._papers: frozenset[str] = papers

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Override the reviewer decision for a target paper."""
        response = self._delegate.complete(role, request)
        targeted = not self._papers or (
            request.paper_id is not None and request.paper_id in self._papers
        )
        if role is not Role.REVIEWER or not targeted:
            return response
        payload: dict[str, Any] | None = copy.deepcopy(response.data)
        if payload is not None:
            recommendation = payload.get("recommendation")
            if isinstance(recommendation, dict):
                recommendation["decision"] = "Minor revision"
        return response.model_copy(
            update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
        )


def _write_config(
    tmp_path: Path,
    *,
    with_provider: bool = False,
    max_context: int = 8192,
) -> Path:
    """Write an isolated configuration and return its path."""
    data_root = (tmp_path / "data").as_posix()
    out_root = (tmp_path / "out").as_posix()
    lines = [f'data_root = "{data_root}"', f'out_root = "{out_root}"', ""]
    if with_provider:
        lines.extend(
            [
                "[[providers]]",
                'id = "local"',
                'base_url = "http://127.0.0.1:9/v1"',
                f'api_key_env = "{_KEY_VAR}"',
                "supports_json = true",
                f"max_context = {max_context}",
                "",
                "[roles.extractor]",
                'provider_id = "local"',
                'model = "test-model"',
                "",
                "[roles.classifier]",
                'provider_id = "local"',
                'model = "test-model"',
                "",
                "[roles.reviewer]",
                'provider_id = "local"',
                'model = "test-model"',
            ]
        )
    path = tmp_path / "config.toml"
    _ = path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _invoke(args: list[str]) -> Any:
    """Run the CLI with the given arguments."""
    return CliRunner().invoke(app, args)


def _patch_service(monkeypatch: pytest.MonkeyPatch, llm: LLMClient) -> None:
    """Inject the fixture client into the real service used by the CLI."""
    real_service = _REAL_REVIEW_SERVICE

    def factory(
        config: AppConfig,
        *,
        mock: bool,
        allow_in_repo: bool,
        manifest: str | Path | None,
        out: str | Path | None,
        debug: bool,
        resume: str | Path | None = None,
        too_long_policy: str | None = None,
        max_requests: int | None = None,
        budget_usd: float | None = None,
        execution_consent: str | None = None,
        vision_enabled: bool | None = None,
        resolve_enabled: bool | None = None,
        no_cache: bool = False,
        name: str | None = None,
    ) -> ReviewService:
        return real_service(
            config,
            mock=mock,
            allow_in_repo=allow_in_repo,
            manifest=manifest,
            out=out,
            debug=debug,
            llm=llm,
            resume=resume,
            too_long_policy=too_long_policy,
            max_requests=max_requests,
            budget_usd=budget_usd,
            execution_consent=execution_consent,
            vision_enabled=vision_enabled,
            resolve_enabled=resolve_enabled,
            no_cache=no_cache,
            name=name,
        )

    monkeypatch.setattr(main_module, "ReviewService", factory)


def test_help_lists_every_command() -> None:
    result = _invoke(["--help"])

    assert result.exit_code == 0
    for command in ("doctor", "plan", "review"):
        assert command in result.stdout


def test_module_invocation_exposes_the_same_commands() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "aivony", "--help"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    for command in ("doctor", "plan", "review"):
        assert command in completed.stdout


def test_doctor_json_mock_exits_zero(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    responses = tmp_path / "mock.json"
    _ = responses.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(responses))

    result = _invoke(["doctor", "--mock", "--no-probe", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is True
    names = {check["name"] for check in payload["checks"]}
    assert {"python", "imports", "output", "mock_responses"} <= names
    assert "probe" not in names


def test_doctor_missing_key_exits_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path, with_provider=True)))
    monkeypatch.delenv(_KEY_VAR, raising=False)

    result = _invoke(["doctor", "--no-probe", "--json"])

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is False
    keys = next(check for check in payload["checks"] if check["name"] == "keys")
    assert keys["ok"] is False
    assert _KEY_VAR in keys["detail"]


def test_plan_json_reports_inventory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))

    result = _invoke(["plan", str(_FIXTURE), "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["papers"][0]["paper_id"] == "mini_paper"
    assert payload["papers"][0]["pages_by_file"] == {"paper.pdf": 3}
    assert payload["papers"][0]["estimated_cost_usd"] is None
    assert payload["estimated_calls"] == 3
    assert payload["estimated_cost_usd"] is None
    assert "cost unavailable" in payload["cost_note"]


def test_plan_json_uses_an_explicit_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    paper_dir = tmp_path / "paper"
    _ = shutil.copytree(_FIXTURE, paper_dir)
    manifest = paper_dir / "sources.csv"
    _ = manifest.write_text("file,material_type\npaper.pdf,Article PDF\n", encoding="utf-8")

    result = _invoke(["plan", str(paper_dir), "--manifest", str(manifest), "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["papers"][0]["paper_id"] == "paper"


def test_plan_resolve_previews_in_scope_identifiers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    paper_dir = tmp_path / "paper"
    _ = shutil.copytree(_FIXTURE, paper_dir)
    _ = (paper_dir / "supplements" / "notes.py").write_text(
        "# Data: doi:10.5281/zenodo.12345 and GSE12345.\n", encoding="utf-8"
    )
    manifest = paper_dir / "sources.csv"
    _ = manifest.write_text(
        "file,material_type\npaper.pdf,Article PDF\nsupplements/notes.py,Supplement PDF\n",
        encoding="utf-8",
    )

    result = _invoke(["plan", str(paper_dir), "--manifest", str(manifest), "--resolve", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["resolve_enabled"] is True
    identifiers = payload["papers"][0]["resource_identifiers"]
    assert "10.5281/zenodo.12345" in identifiers
    assert "GSE12345" in identifiers


def test_review_json_publishes_dossiers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(["review", str(_FIXTURE), "--out", str(out), "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert payload["papers"][0]["status"] == "ok"
    assert Path(payload["papers"][0]["dossier_paths"]["json"]).is_file()
    artifacts = payload["artifacts"]
    assert set(artifacts) == {"index", "collection_summary", "run_log"}
    for artifact_path in artifacts.values():
        assert Path(artifact_path).is_file()
    assert "reviewing" in result.stderr


def test_review_json_reports_the_run_name_and_elapsed_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(
        ["review", str(_FIXTURE), "--out", str(out), "--name", "  baseline  ", "--json"]
    )

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["name"] == "baseline"
    assert isinstance(payload["elapsed_ms"], int)
    assert payload["elapsed_ms"] >= 0
    paper = payload["papers"][0]
    assert isinstance(paper["elapsed_ms"], int)
    assert paper["elapsed_ms"] >= 0
    run_log: dict[str, Any] = json.loads(
        Path(payload["artifacts"]["run_log"]).read_text(encoding="utf-8")
    )
    assert run_log["name"] == "baseline"
    index = (out / "index.md").read_text(encoding="utf-8")
    assert index.startswith("# Paper index: baseline (run)\n")


def test_review_json_without_name_reports_null(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    result = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "run"), "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["name"] is None
    assert isinstance(payload["elapsed_ms"], int)
    assert (
        (tmp_path / "run" / "index.md")
        .read_text(encoding="utf-8")
        .startswith("# Paper index: run\n")
    )


def test_review_allows_the_same_name_on_two_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    first = _invoke(
        ["review", str(_FIXTURE), "--out", str(tmp_path / "first"), "--name", "baseline", "--json"]
    )
    second = _invoke(
        ["review", str(_FIXTURE), "--out", str(tmp_path / "second"), "--name", "baseline", "--json"]
    )

    assert first.exit_code == 0
    assert second.exit_code == 0
    first_payload: dict[str, Any] = json.loads(first.stdout)
    second_payload: dict[str, Any] = json.loads(second.stdout)
    assert first_payload["name"] == second_payload["name"] == "baseline"
    assert first_payload["run_id"] == "first"
    assert second_payload["run_id"] == "second"
    assert first_payload["run_id"] != second_payload["run_id"]


def test_review_text_reports_name_paper_time_and_run_time(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    result = _invoke(
        ["review", str(_FIXTURE), "--out", str(tmp_path / "run"), "--name", "baseline"]
    )

    assert result.exit_code == 0
    assert "run: baseline (run)" in result.stdout
    paper_line = next(
        line for line in result.stdout.splitlines() if line.startswith("paper mini_paper:")
    )
    assert re.search(
        r", (time unavailable|\d+ ms|\d+\.\d s|\d+m \d{2}s)$",
        paper_line,
    )
    assert re.search(
        r"^run time: (unavailable|\d+ ms|\d+\.\d s|\d+m \d{2}s)$",
        result.stdout,
        re.MULTILINE,
    )


def test_review_rejects_an_invalid_run_name_before_creating_the_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    out = tmp_path / "run"

    result = _invoke(
        [
            "review",
            str(_FIXTURE),
            "--mock",
            "--out",
            str(out),
            "--name",
            "line\nbreak",
            "--json",
        ]
    )

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["error"]["exit_code"] == 2
    assert "name" in payload["error"]["problem"]
    assert not out.exists()


def test_format_elapsed_ms_matches_the_documented_shapes() -> None:
    assert format_elapsed_ms(None) == "unavailable"
    assert format_elapsed_ms(0) == "0 ms"
    assert format_elapsed_ms(842) == "842 ms"
    assert format_elapsed_ms(12_345) == "12.3 s"
    assert format_elapsed_ms(60_000) == "1m 00s"
    assert format_elapsed_ms(62_000) == "1m 02s"


def test_review_records_the_resolution_toggle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    default = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "default"), "--json"])
    enabled = _invoke(
        ["review", str(_FIXTURE), "--out", str(tmp_path / "enabled"), "--resolve", "--json"]
    )
    disabled = _invoke(
        ["review", str(_FIXTURE), "--out", str(tmp_path / "disabled"), "--no-resolve", "--json"]
    )

    assert default.exit_code == 0
    assert enabled.exit_code == 0
    assert disabled.exit_code == 0
    assert json.loads(default.stdout)["resolve_enabled"] is False
    assert json.loads(enabled.stdout)["resolve_enabled"] is True
    assert json.loads(disabled.stdout)["resolve_enabled"] is False


def test_review_help_documents_the_cache_bypass() -> None:
    result = _invoke(["review", "--help"])

    assert result.exit_code == 0
    assert "--no-cache" in result.stdout
    assert "cache" in result.stdout.lower()


def test_review_forwards_the_cache_bypass_to_the_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    captured: list[bool] = []
    real_service = _REAL_REVIEW_SERVICE

    def factory(
        config: AppConfig,
        *,
        mock: bool,
        allow_in_repo: bool,
        manifest: str | Path | None,
        out: str | Path | None,
        debug: bool,
        vision_enabled: bool | None = None,
        resolve_enabled: bool | None = None,
        no_cache: bool = False,
    ) -> ReviewService:
        captured.append(no_cache)
        return real_service(
            config,
            mock=mock,
            allow_in_repo=allow_in_repo,
            manifest=manifest,
            out=out,
            debug=debug,
            llm=fixture_llm,
            vision_enabled=vision_enabled,
            resolve_enabled=resolve_enabled,
            no_cache=no_cache,
        )

    monkeypatch.setattr(main_module, "ReviewService", factory)

    default = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "default"), "--json"])
    bypassed = _invoke(
        ["review", str(_FIXTURE), "--out", str(tmp_path / "bypassed"), "--no-cache", "--json"]
    )

    assert default.exit_code == 0
    assert bypassed.exit_code == 0
    assert captured == [False, True]
    assert json.loads(bypassed.stdout)["cache_hits"] == 0


def test_review_refuses_conflicting_resolution_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))

    result = _invoke(
        [
            "review",
            str(_FIXTURE),
            "--out",
            str(tmp_path / "run"),
            "--resolve",
            "--no-resolve",
            "--json",
        ]
    )

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert "--resolve" in payload["error"]["problem"]


def test_review_reports_default_execution_consent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    result = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "run"), "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["execution_consent"] == "disabled"
    assert payload["isolation_tier"] == "none"


def test_review_allow_exec_without_inspector_falls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(["review", str(_FIXTURE), "--out", str(out), "--allow-exec", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["execution_consent"] == "allowed"
    assert payload["isolation_tier"] == "none"
    dossier: dict[str, Any] = json.loads(
        Path(payload["papers"][0]["dossier_paths"]["json"]).read_text(encoding="utf-8")
    )
    assert dossier["metadata"]["execution_consent"] == "allowed"
    assert dossier["data_code_check"]["execution_status"] == "not_run"
    assert any("no_inspector_role" in outcome for outcome in dossier["data_code_check"]["outcomes"])
    database = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    manifest = Repository(database).get_run("run")
    database.close()
    assert manifest is not None
    assert manifest.execution_consent == "allowed"


def test_review_no_exec_records_refusal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(["review", str(_FIXTURE), "--out", str(out), "--no-exec", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["execution_consent"] == "refused"
    dossier: dict[str, Any] = json.loads(
        Path(payload["papers"][0]["dossier_paths"]["json"]).read_text(encoding="utf-8")
    )
    assert dossier["metadata"]["execution_consent"] == "refused"
    assert dossier["data_code_check"]["execution_status"] == "execution_disabled"
    assert any(
        "Execution consent: refused." in outcome
        for outcome in dossier["data_code_check"]["outcomes"]
    )


def test_review_rejects_both_execution_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    result = _invoke(
        [
            "review",
            str(_FIXTURE),
            "--allow-exec",
            "--no-exec",
            "--out",
            str(tmp_path / "run"),
            "--json",
        ]
    )

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert "cannot be combined" in payload["error"]["problem"]


def test_review_without_out_uses_the_configured_out_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    result = _invoke(["review", str(_FIXTURE), "--mock", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is True
    out_dir = Path(payload["out_dir"])
    assert out_dir.parent == tmp_path / "out"
    assert out_dir.name.startswith("mini_paper-")
    assert Path(payload["papers"][0]["dossier_paths"]["json"]).is_file()
    assert f"reviewing {_FIXTURE} -> {out_dir}" in result.stderr
    assert "default output directory" not in result.stderr
    assert payload["out_dir"] == str(out_dir)


def test_review_prints_an_explicit_relative_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    monkeypatch.chdir(tmp_path)
    _patch_service(monkeypatch, fixture_llm)
    expected = (tmp_path / "run").resolve()

    result = _invoke(["review", str(_FIXTURE), "--out", "./run", "--mock", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert f"reviewing {_FIXTURE} -> {expected}" in result.stderr
    assert payload["out_dir"] == str(expected)


def test_review_empty_out_falls_back_to_the_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)

    result = _invoke(["review", str(_FIXTURE), "--out", "", "--mock", "--json"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert Path(payload["out_dir"]).parent == tmp_path / "out"
    assert Path(payload["papers"][0]["dossier_paths"]["json"]).is_file()


def test_review_json_reports_a_failed_paper(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, _FailingLLM(fixture_llm))

    result = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "run"), "--json"])

    assert result.exit_code == 3
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["exit_code"] == 3
    assert payload["papers"][0]["status"] == "failed"
    assert payload["errors"] == ["mini_paper: model_unavailable"]
    assert set(payload["artifacts"]) == {"index", "collection_summary", "run_log"}


def test_review_json_reports_a_validation_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, _InvalidRecommendationLLM(fixture_llm))

    result = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "run"), "--json"])

    assert result.exit_code == 4
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["exit_code"] == 4
    paper = payload["papers"][0]
    assert paper["validation_status"] == "validation_failed"
    assert Path(paper["dossier_paths"]["validation"]).is_file()


def test_review_debug_writes_log_and_keeps_json_stdout_clean(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(["review", str(_FIXTURE), "--out", str(out), "--json", "--debug"])

    assert result.exit_code == 0
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is True
    assert payload["exit_code"] == 0
    assert f"debug log: {out / 'debug.jsonl'}" in result.stderr
    assert f"debug json: {out / 'debug.json'}" in result.stderr
    jsonl_path = out / "debug.jsonl"
    json_path = out / "debug.json"
    assert jsonl_path.is_file()
    assert json_path.is_file()
    raw = json_path.read_text(encoding="utf-8")
    snapshot: dict[str, Any] = json.loads(raw)
    assert snapshot["events"]
    assert raw == json.dumps(snapshot, indent=4, ensure_ascii=False) + "\n"


def test_review_mock_missing_responses_exits_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(tmp_path / "absent.json"))

    result = _invoke(["review", str(_FIXTURE), "--out", str(tmp_path / "run"), "--mock", "--json"])

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["exit_code"] == 2
    assert "mock" in payload["error"]["problem"].lower()
    assert payload["error"]["fix"]


def test_review_json_refuses_a_non_empty_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"
    out.mkdir()
    _ = (out / "existing.txt").write_text("occupied", encoding="utf-8")

    result = _invoke(["review", str(_FIXTURE), "--out", str(out), "--json"])

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["ok"] is False
    assert payload["error"]["exit_code"] == 2
    assert "--allow-in-repo" in payload["error"]["fix"] or "empty" in payload["error"]["fix"]


def test_review_text_names_the_collection_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(["review", str(_FIXTURE), "--out", str(out)])

    assert result.exit_code == 0
    assert f"index: {out / 'index.md'}" in result.stdout
    assert f"collection summary: {out / 'collection_summary.md'}" in result.stdout
    assert f"run log: {out / 'run_log.json'}" in result.stdout
    assert (out / "index.md").is_file()
    assert (out / "collection_summary.md").is_file()
    assert (out / "run_log.json").is_file()


def test_review_on_too_long_stop_records_the_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv(
        "AIVONY_CONFIG",
        str(_write_config(tmp_path, with_provider=True, max_context=1000)),
    )
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(
        ["review", str(_FIXTURE), "--out", str(out), "--on-too-long", "stop", "--json"]
    )

    assert result.exit_code == 3
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["too_long_policy"] == "stop"
    assert payload["exit_code"] == 3
    assert payload["papers"][0]["status"] == "too_long"
    assert payload["papers"][0]["validation_status"] == "ok"


def test_review_budget_stop_prints_resume_to_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"

    result = _invoke(["review", str(_FIXTURE), "--out", str(out), "--max-requests", "1", "--json"])

    assert result.exit_code == 3
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["stop_reason"] == "stopped_by_budget"
    assert payload["resume_command"] is not None
    assert "--resume" in payload["resume_command"]
    assert "resume:" in result.stderr
    assert payload["papers"][0]["status"] == "not_reviewed"


def test_review_resume_continues_without_a_new_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    out = tmp_path / "run"
    _patch_service(monkeypatch, _FailingLLM(fixture_llm))
    first = _invoke(["review", str(_FIXTURE), "--out", str(out), "--json"])
    assert first.exit_code == 3

    _patch_service(monkeypatch, fixture_llm)
    second = _invoke(["review", "--resume", str(out), "--json"])

    assert second.exit_code == 0
    payload: dict[str, Any] = json.loads(second.stdout)
    assert payload["run_id"] == "run"
    assert payload["papers"][0]["status"] == "ok"
    assert payload["exit_code"] == 0


def test_review_resume_rejects_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_config(tmp_path)))
    _patch_service(monkeypatch, fixture_llm)
    out = tmp_path / "run"
    _ = _invoke(["review", str(_FIXTURE), "--out", str(out), "--json"])

    result = _invoke(
        [
            "review",
            str(_FIXTURE),
            "--resume",
            str(out),
            "--out",
            str(tmp_path / "other"),
            "--json",
        ]
    )

    assert result.exit_code == 2
    payload: dict[str, Any] = json.loads(result.stdout)
    assert "cannot be combined" in payload["error"]["problem"]
