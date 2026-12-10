"""Per-paper publication, failure isolation, and mock client wiring."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

import aivony.service.review_service as review_service_module
from aivony.classify import PageManifests
from aivony.inspect import InspectorOutcome
from aivony.llm import LLMClient, LLMError
from aivony.parse import ParsedDocument, parse_folder
from aivony.policy import POLICY_VERSION
from aivony.review import PolicyModule, failure_dossier
from aivony.service import (
    PreflightError,
    ReviewService,
    format_error,
)
from aivony.service.review_service import (
    CallRecorder,
    _publish,  # pyright: ignore[reportPrivateUsage]
    _RunResolver,  # pyright: ignore[reportPrivateUsage]
)
from aivony.store import SCHEMA_VERSION, Database, Repository, RunPaths
from aivony.types import (
    AppConfig,
    Caps,
    CheckStatus,
    DerivedValue,
    ExecutionRecord,
    FileRecord,
    IsolationTier,
    LLMCall,
    LLMRequest,
    LLMResponse,
    LocatorKind,
    PaperStatus,
    ProviderConfig,
    QuarantineRecord,
    Role,
    RoleConfig,
    RunManifest,
    Span,
    elapsed_ms,
)

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_REPO_ROOT = Path(__file__).resolve().parents[1]
_KEY_VAR = "AIVONY_LINT_TEST_KEY"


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


class _MissingRecommendationLLM:
    """Delegate to the fixture client but omit the reviewer recommendation."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Drop the recommendation key from the reviewer payload."""
        response = self._delegate.complete(role, request)
        if role is not Role.REVIEWER:
            return response
        payload: dict[str, Any] | None = copy.deepcopy(response.data)
        if payload is None:
            return response
        payload.pop("recommendation", None)
        return response.model_copy(
            update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
        )


class _RewriteProseLLM:
    """Delegate to the fixture client but rewrite the reviewer prose."""

    def __init__(self, delegate: LLMClient, *, summary: str, rationale: str) -> None:
        self._delegate: LLMClient = delegate
        self._summary: str = summary
        self._rationale: str = rationale

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Replace the reviewer summary and recommendation rationale."""
        response = self._delegate.complete(role, request)
        if role is not Role.REVIEWER:
            return response
        payload: dict[str, Any] | None = copy.deepcopy(response.data)
        if payload is not None:
            payload["summary"] = self._summary
            recommendation = payload.get("recommendation")
            if isinstance(recommendation, dict):
                recommendation["rationale"] = self._rationale
        return response.model_copy(
            update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
        )


class _OverclaimLLM:
    """Delegate to the fixture client but return an overclaiming reviewer."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Verify the predictive claim on a paper table and recommend Accept."""
        response = self._delegate.complete(role, request)
        if role is not Role.REVIEWER:
            return response
        payload: dict[str, Any] | None = copy.deepcopy(response.data)
        if payload is None:
            return response
        verdicts = payload.get("verdicts")
        if isinstance(verdicts, list):
            for item in cast(list[object], verdicts):
                if not isinstance(item, dict):
                    continue
                verdict = cast(dict[str, Any], item)
                if verdict.get("claim_id") != "C3":
                    continue
                verdict.update(
                    {
                        "value": "Verified",
                        "reason_code": "evidence_supports",
                        "basis_code": "out_of_sample",
                        "evidence_confidence": "high",
                        "evidence_confidence_rationale": (
                            "The abstract states the prediction directly."
                        ),
                        "evidence_span_ids": ["S4"],
                        "conflict_span_ids": [],
                    }
                )
        recommendation = payload.get("recommendation")
        if isinstance(recommendation, dict):
            recommendation["decision"] = "Accept"
            recommendation["confidence_percent"] = 85
        return response.model_copy(
            update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
        )


class _NullResolver:
    """A resolver with no stored spans or derived values."""

    def get_span(self, span_id: str) -> Span | None:
        del span_id
        return None

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        del derived_id
        return None


def _config(tmp_path: Path) -> AppConfig:
    """A configuration with a temporary data root and no providers needed."""
    return AppConfig(data_root=str(tmp_path / "data"))


def _inspector_config(tmp_path: Path) -> AppConfig:
    """A configuration whose inspector role can run tool calls."""
    return AppConfig(
        data_root=str(tmp_path / "data"),
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_tools=True,
            )
        ],
        roles={Role.INSPECTOR: RoleConfig(provider_id="local", model="test-model")},
    )


def _collection(tmp_path: Path, *names: str) -> Path:
    """Copy the fixture into a multi-paper collection."""
    collection = tmp_path / "collection"
    for name in names:
        _ = shutil.copytree(_FIXTURE, collection / name)
    return collection


def _read_debug_events(path: Path) -> list[dict[str, Any]]:
    """Parse the JSONL debug log into its event objects."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _event_names(events: list[dict[str, Any]]) -> set[str]:
    """Return the set of event names present in a debug log."""
    return {str(event["event"]) for event in events}


def _with_span_text(span: Span, text: str) -> Span:
    """Replace a span's text and recompute the hash the linter expects."""
    return span.model_copy(
        update={"text": text, "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    )


def _patch_span_texts(monkeypatch: pytest.MonkeyPatch, texts: dict[str, str]) -> None:
    """Patch the service parser so selected fixture spans carry ``texts``."""

    def patched_parse_folder(
        files: list[FileRecord],
        paper_id: str,
        folder: Path | str | None = None,
        *,
        caps: Caps | None = None,
    ) -> ParsedDocument:
        parsed = parse_folder(files, paper_id, folder, caps=caps)
        spans = [
            span if span.span_id not in texts else _with_span_text(span, texts[span.span_id])
            for span in parsed.spans
        ]
        return replace(parsed, spans=spans)

    monkeypatch.setattr(review_service_module, "parse_folder", patched_parse_folder)


def test_service_publishes_dossier_pair(tmp_path: Path, fixture_llm: LLMClient) -> None:
    out = tmp_path / "run"

    result = ReviewService(_config(tmp_path), out=out, llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    assert result.errors == []
    assert len(result.papers) == 1
    paper = result.papers[0]
    assert paper.paper_id == "mini_paper"
    assert paper.status == PaperStatus.OK.value
    assert paper.validation_status == "ok"
    assert paper.error is None
    assert Path(paper.dossier_paths["json"]).is_file()
    assert Path(paper.dossier_paths["markdown"]).is_file()
    assert not (out / "mini_paper" / "validation.json").exists()
    assert set(result.artifacts) == {"index", "collection_summary", "run_log"}
    for artifact_path in result.artifacts.values():
        assert Path(artifact_path).is_file()
    summary = (out / "collection_summary.md").read_text(encoding="utf-8")
    assert "not_assessed" in summary
    assert "fewer_than_two_dossiers" in summary
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["versions"]["policy_version"] == "2"
    assert run_log["totals"]["papers"] == 1
    assert run_log["totals"]["published"] == 1

    dossier: dict[str, Any] = json.loads(
        Path(paper.dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert dossier["paper_id"] == "mini_paper"
    assert dossier["policy_version"] == "2"
    assert len(dossier["main_claims"]) == 5
    assert dossier["recommendation"]["decision"] == "Major revision"
    assert dossier["recommendation"]["confidence"] == "medium"
    assert dossier["recommendation"]["confidence_percent"] == 55
    assert dossier["excluded_files"]
    assert dossier["metadata"]["instruction_like_count"] == 2
    assert dossier["metadata"]["warnings"]
    assert dossier["metadata"]["warnings"] == sorted(set(dossier["metadata"]["warnings"]))
    assert "synthesis" not in dossier["metadata"]

    markdown = Path(paper.dossier_paths["markdown"]).read_text(encoding="utf-8")
    assert "## Summary" in markdown
    assert "## Recommendation" in markdown
    assert "- **Confidence:** 55% \\(medium\\)" in markdown
    assert "paper.pdf" in markdown
    index = (out / "index.md").read_text(encoding="utf-8")
    assert "55% (medium)" in index
    assert "not a calibrated probability" in index

    db = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    try:
        repository = Repository(db)
        stored_paper = repository.get_paper("run", "mini_paper")
        assert stored_paper is not None
        assert stored_paper.status is PaperStatus.OK
        assert stored_paper.validation_status == "ok"
        assert len(repository.get_claims("run", "mini_paper")) == 5
        assert len(repository.get_verdicts("run", "mini_paper")) == 5
        assert repository.get_run("run") is not None
        rows = (
            db.connect()
            .execute(
                "SELECT record_json FROM events WHERE run_id = ? AND kind = ?",
                ("run", "visible_manifest"),
            )
            .fetchall()
        )
        assert len(rows) == 1
        event: dict[str, Any] = json.loads(str(rows[0]["record_json"]))
        assert event["paper_id"] == "mini_paper"
        assert event["visible_hash"]
        assert event["excluded"]
    finally:
        db.close()


def test_service_records_disabled_execution_consent(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(_config(tmp_path), out=out, llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    assert result.execution_consent == "disabled"
    assert result.isolation_tier.value == "none"
    db = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    try:
        manifest = Repository(db).get_run("run")
    finally:
        db.close()
    assert manifest is not None
    assert manifest.execution_consent == "disabled"


def test_service_allow_exec_without_inspector_falls_back(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(
        _config(tmp_path),
        out=out,
        llm=fixture_llm,
        execution_consent="allowed",
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert result.execution_consent == "allowed"
    db = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    try:
        repository = Repository(db)
        manifest = repository.get_run("run")
        executions = repository.get_executions("run", "mini_paper")
        rows = (
            db.connect()
            .execute(
                "SELECT record_json FROM events WHERE run_id = ? AND kind = ?",
                ("run", "execution_fallback"),
            )
            .fetchall()
        )
    finally:
        db.close()
    assert manifest is not None
    assert manifest.execution_consent == "allowed"
    assert executions == []
    assert len(rows) == 1
    dossier: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert dossier["metadata"]["execution_consent"] == "allowed"
    assert dossier["data_code_check"]["execution_status"] == "not_run"
    assert any("no_inspector_role" in outcome for outcome in dossier["data_code_check"]["outcomes"])
    assert "executions" not in result.papers[0].dossier_paths
    assert not (out / "mini_paper" / "executions.json").exists()


def test_service_publishes_the_execution_artifact(
    tmp_path: Path,
    fixture_llm: LLMClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper = tmp_path / "paper"
    _ = shutil.copytree(_FIXTURE, paper)
    _ = (paper / "analysis.py").write_text("print(6 * 7)\n", encoding="utf-8")
    execution = ExecutionRecord(
        execution_id="X0123456789abcdef",
        run_id="run",
        paper_id="paper",
        command="python analysis.py",
        isolation_tier=IsolationTier.PROCESS,
        exit_code=0,
        duration_ms=12,
        input_hash="input-hash",
        output_hash="output-hash",
        output_summary="42\n",
    )
    outcome = InspectorOutcome(
        executions=[execution],
        audit=[
            {
                "index": 1,
                "name": "run_code",
                "status": "ok",
                "arguments": {"file": "analysis.py"},
                "execution_id": execution.execution_id,
            }
        ],
        status=CheckStatus.OK,
        isolation_tier=IsolationTier.PROCESS,
        reason="completed",
    )

    def fake_run_inspector(*_args: Any, **_kwargs: Any) -> InspectorOutcome:
        return outcome

    monkeypatch.setattr(
        review_service_module,
        "run_inspector",
        fake_run_inspector,
    )

    result = ReviewService(
        _inspector_config(tmp_path),
        out=tmp_path / "run",
        llm=fixture_llm,
        execution_consent="allowed",
    ).start(paper)

    assert result.exit_code == 0
    artifact_path = Path(result.papers[0].dossier_paths["executions"])
    assert artifact_path == tmp_path / "run" / "paper" / "executions.json"
    payload: dict[str, Any] = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "execution-artifact-v1"
    assert payload["run_id"] == "run"
    assert payload["paper_id"] == "paper"
    assert payload["truncated"] is False
    entry = cast(dict[str, Any], payload["executions"][0])
    assert entry["execution_id"] == execution.execution_id
    assert entry["file"] == "analysis.py"
    assert entry["command"] == "python analysis.py"
    assert entry["isolation_tier"] == "process"
    assert entry["exit_code"] == 0
    assert entry["failure_class"] is None
    assert entry["outcome"] == "succeeded"
    assert entry["output"] == "42\n"
    assert entry["output_truncated"] is False
    assert entry["code"] == "print(6 * 7)\n"
    assert entry["code_truncated"] is False


def test_republish_without_executions_drops_the_previous_artifact(tmp_path: Path) -> None:
    paths = RunPaths(
        run_id="run",
        data_dir=tmp_path / "data",
        run_db=tmp_path / "data" / "run.sqlite",
        out_dir=tmp_path / "out",
        staging_dir=tmp_path / "out" / ".staging",
        lock_path=tmp_path / "run.lock",
    )
    paper_dir = paths.out_dir / "paper"
    paper_dir.mkdir(parents=True)
    _ = (paper_dir / "dossier.json").write_text("{}\n", encoding="utf-8")
    _ = (paper_dir / "dossier.md").write_text("# Previous\n", encoding="utf-8")
    artifact = paper_dir / "executions.json"
    _ = artifact.write_text(
        '{"schema_version": "execution-artifact-v1"}\n',
        encoding="utf-8",
    )
    paths.staging_dir.mkdir(parents=True)

    published = _publish(
        paths,
        "paper",
        failure_dossier("paper", "model_unavailable", POLICY_VERSION),
        _NullResolver(),
        replace_existing=True,
    )

    assert "executions" not in published
    assert not artifact.exists()
    assert Path(published["json"]).is_file()
    assert Path(published["markdown"]).is_file()


def test_service_passes_the_configured_caps_to_parse_and_extract(
    tmp_path: Path,
    fixture_llm: LLMClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caps = Caps(claims_per_paper=6, preview_rows=4, preview_chars=1500)
    seen_parse: list[Caps | None] = []
    seen_extract: list[Caps | None] = []

    def patched_parse(
        files: list[FileRecord],
        paper_id: str,
        folder: Path | str | None = None,
        *,
        caps: Caps | None = None,
    ) -> ParsedDocument:
        seen_parse.append(caps)
        return parse_folder(files, paper_id, folder, caps=caps)

    original_extract = review_service_module.extract_claims

    def patched_extract(
        parsed: ParsedDocument,
        visible_spans: list[Span],
        llm: LLMClient,
        policy: PolicyModule,
        extract_caps: Caps | None = None,
    ):
        seen_extract.append(extract_caps)
        return original_extract(parsed, visible_spans, llm, policy, extract_caps)

    monkeypatch.setattr(review_service_module, "parse_folder", patched_parse)
    monkeypatch.setattr(review_service_module, "extract_claims", patched_extract)
    config = _config(tmp_path).model_copy(update={"caps": caps})

    result = ReviewService(config, out=tmp_path / "run", llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    assert seen_parse == [caps]
    assert seen_extract == [caps]


def test_service_uses_the_reviewer_as_the_tool_model(
    tmp_path: Path,
    fixture_llm: LLMClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = AppConfig(
        data_root=str(tmp_path / "data"),
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_tools=True,
            )
        ],
        roles={
            Role.REVIEWER: RoleConfig(provider_id="local", model="test-model"),
        },
        caps=Caps(reviewer_tool_calls=3),
    )
    captured: dict[str, object] = {}

    def fake_inspector(*_args: object, **kwargs: object) -> InspectorOutcome:
        captured.update(kwargs)
        return InspectorOutcome(reason="completed")

    monkeypatch.setattr(review_service_module, "run_inspector", fake_inspector)

    result = ReviewService(
        config,
        out=tmp_path / "run",
        llm=fixture_llm,
        execution_consent="allowed",
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert captured["role"] is Role.REVIEWER
    assert captured["max_calls"] == 3


def test_service_no_exec_records_refusal(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    result = ReviewService(
        _config(tmp_path),
        out=tmp_path / "run",
        llm=fixture_llm,
        execution_consent="refused",
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert result.execution_consent == "refused"
    dossier: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert dossier["metadata"]["execution_consent"] == "refused"
    assert dossier["data_code_check"]["execution_status"] == "execution_disabled"
    assert any(
        "Execution consent: refused." in outcome
        for outcome in dossier["data_code_check"]["outcomes"]
    )


def test_service_inspector_without_tools_falls_back(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    config = AppConfig(
        data_root=str(tmp_path / "data"),
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_tools=False,
            )
        ],
        roles={
            Role.INSPECTOR: RoleConfig(provider_id="local", model="test-model"),
        },
    )

    result = ReviewService(
        config,
        out=tmp_path / "run",
        llm=fixture_llm,
        execution_consent="allowed",
    ).start(_FIXTURE)

    assert result.exit_code == 0
    dossier: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert dossier["metadata"]["inspection"]["reason"] == "provider_lacks_supports_tools"
    assert any(
        "provider_lacks_supports_tools" in outcome
        for outcome in dossier["data_code_check"]["outcomes"]
    )


def test_service_isolates_a_failed_paper(tmp_path: Path, fixture_llm: LLMClient) -> None:
    collection = _collection(tmp_path, "good", "bad")
    service = ReviewService(
        _config(tmp_path),
        out=tmp_path / "run",
        llm=_FailingLLM(fixture_llm, frozenset({"bad"})),
    )

    result = service.start(collection)

    assert result.exit_code == 3
    assert result.errors == ["bad: model_unavailable"]
    by_id = {paper.paper_id: paper for paper in result.papers}
    good = by_id["good"]
    bad = by_id["bad"]
    assert good.status == PaperStatus.OK.value
    assert good.validation_status == "ok"
    assert bad.status == PaperStatus.FAILED.value
    assert bad.validation_status == "not_run"
    assert bad.error == "model_unavailable"
    assert Path(good.dossier_paths["json"]).is_file()
    assert Path(bad.dossier_paths["json"]).is_file()
    assert not (tmp_path / "run" / "bad" / "validation.json").exists()

    failed_dossier: dict[str, Any] = json.loads(
        Path(bad.dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert failed_dossier["status"] == "failed"
    assert failed_dossier["failure_reason"] == "model_unavailable"
    assert failed_dossier["main_claims"] == []
    assert failed_dossier["recommendation"] is None


def test_service_lint_failure_writes_validation_and_exits_four(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "good", "bad")
    service = ReviewService(
        _config(tmp_path),
        out=tmp_path / "run",
        llm=_InvalidRecommendationLLM(fixture_llm, frozenset({"bad"})),
    )

    result = service.start(collection)

    assert result.exit_code == 4
    by_id = {paper.paper_id: paper for paper in result.papers}
    good = by_id["good"]
    bad = by_id["bad"]
    assert good.validation_status == "ok"
    assert Path(good.dossier_paths["json"]).is_file()
    assert bad.validation_status == "validation_failed"
    assert bad.status == PaperStatus.FAILED.value
    validation_path = Path(bad.dossier_paths["validation"])
    assert validation_path.is_file()
    report: dict[str, Any] = json.loads(validation_path.read_text(encoding="utf-8"))
    assert report["paper_id"] == "bad"
    assert any(finding["rule"] == "recommendation" for finding in report["findings"])

    failed_dossier: dict[str, Any] = json.loads(
        Path(bad.dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert failed_dossier["status"] == "failed"
    assert failed_dossier["failure_reason"] == "validation_failed"
    assert failed_dossier["main_claims"] == []

    db = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    try:
        repository = Repository(db)
        assert repository.get_claims("run", "bad") == []
        assert repository.get_verdicts("run", "bad") == {}
        assert repository.get_claims("run", "good")
        assert repository.get_verdicts("run", "good")
    finally:
        db.close()


def test_service_derives_a_missing_reviewer_recommendation(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"
    service = ReviewService(
        _config(tmp_path),
        out=out,
        debug=True,
        llm=_MissingRecommendationLLM(fixture_llm),
    )

    result = service.start(_FIXTURE)

    assert result.exit_code == 0
    paper = result.papers[0]
    assert paper.validation_status == "ok"
    dossier: dict[str, Any] = json.loads(
        Path(paper.dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert dossier["status"] == PaperStatus.OK.value
    assert dossier["metadata"]["recommendation_source"] == "policy_fallback"
    assert dossier["recommendation"]["decision"] == "Major revision"
    events = _read_debug_events(out / "debug.jsonl")
    validation = next(event for event in events if event["event"] == "validation")
    assert validation["data"]["findings"] == []


def test_service_defaults_out_under_the_configured_out_root(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out_root = tmp_path / "out"
    config = AppConfig(data_root=str(tmp_path / "data"), out_root=str(out_root))

    result = ReviewService(config, out=None, debug=True, llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    out_dir = Path(result.out_dir)
    assert out_dir.is_dir()
    assert out_dir.parent == out_root
    assert out_dir.name.startswith("mini_paper-")
    assert _REPO_ROOT not in out_dir.parents
    assert (out_dir / "debug.jsonl").is_file()
    dossier = json.loads(Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8"))
    assert dossier["paper_id"] == "mini_paper"


def test_service_resolve_out_is_cached_and_start_uses_it(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out_root = tmp_path / "out"
    config = AppConfig(data_root=str(tmp_path / "data"), out_root=str(out_root))
    service = ReviewService(config, llm=fixture_llm)

    first = service.resolve_out(_FIXTURE)
    second = service.resolve_out(_FIXTURE)

    assert first == second
    assert first.is_absolute()
    assert first.parent == out_root
    assert not first.exists()
    assert not out_root.exists()

    result = service.start(_FIXTURE)

    assert result.exit_code == 0
    assert result.out_dir == str(first)
    assert first.is_dir()


def test_service_treats_an_empty_out_as_the_default(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out_root = tmp_path / "out"
    config = AppConfig(data_root=str(tmp_path / "data"), out_root=str(out_root))

    result = ReviewService(config, out=".", llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    assert Path(result.out_dir).parent == out_root


def test_service_debug_writes_pipeline_events(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(_config(tmp_path), out=out, debug=True, llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    log_path = out / "debug.jsonl"
    assert log_path.is_file()
    events = _read_debug_events(log_path)
    names = _event_names(events)
    assert {
        "ingest",
        "parse",
        "classify",
        "claims_extracted",
        "claims_typed",
        "review_response",
        "dossier_review",
        "synthesis",
        "dossier_pre_lint",
        "validation",
    } <= names
    assert all(event["paper_id"] == "mini_paper" for event in events)
    order = [str(event["event"]) for event in events]
    assert order.index("dossier_review") < order.index("synthesis")
    assert order.index("synthesis") < order.index("dossier_pre_lint")

    review = next(event for event in events if event["event"] == "review_response")
    review_data: dict[str, Any] = review["data"]
    assert review_data["claim_types"] == []
    assert review_data["recommendation"]["decision"] == "Major revision"
    assert len(review_data["verdicts"]) == 5

    reviewed_dossier = next(event for event in events if event["event"] == "dossier_review")
    assert reviewed_dossier["data"]["paper_id"] == "mini_paper"
    assert "synthesis" not in reviewed_dossier["data"]["metadata"]

    synthesis = next(event for event in events if event["event"] == "synthesis")
    assert synthesis["data"] == {"changed": False}

    pre_lint = next(event for event in events if event["event"] == "dossier_pre_lint")
    assert pre_lint["data"]["paper_id"] == "mini_paper"
    assert len(pre_lint["data"]["main_claims"]) == 5

    validation = next(event for event in events if event["event"] == "validation")
    assert validation["data"]["paper_id"] == "mini_paper"
    assert validation["data"]["findings"] == []

    raw = log_path.read_text(encoding="utf-8")
    assert "api_key" not in raw
    assert '"messages"' not in raw
    assert _KEY_VAR not in raw


def test_service_debug_records_mock_model_calls_without_prompts(tmp_path: Path) -> None:
    out = tmp_path / "run"

    result = ReviewService(_config(tmp_path), mock=True, out=out, debug=True).start(_FIXTURE)

    assert result.exit_code == 0
    log_path = out / "debug.jsonl"
    events = _read_debug_events(log_path)
    calls = [event for event in events if event["event"] == "model_call"]
    assert sorted(str(call["data"]["role"]) for call in calls) == [
        "classifier",
        "extractor",
        "reviewer",
    ]
    assert all(call["data"]["prompt_hash"] for call in calls)
    raw = log_path.read_text(encoding="utf-8")
    assert '"messages"' not in raw
    assert '"content"' not in raw
    assert "api_key" not in raw


def test_service_lints_the_raw_record_before_repair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    _patch_span_texts(monkeypatch, {"S11": "255", "S14": "17.7"})
    summary = "The intervention mean was {{span:S11}} and the control mean {{span:S14}}."
    rationale = "The gap between {{span:S11}} and {{span:S14}} is descriptive."
    out = tmp_path / "quoted"
    service = ReviewService(
        _config(tmp_path),
        out=out,
        debug=True,
        llm=_RewriteProseLLM(fixture_llm, summary=summary, rationale=rationale),
    )

    result = service.start(_FIXTURE)

    assert result.exit_code == 0
    assert result.papers[0].validation_status == "ok"
    dossier: dict[str, Any] = json.loads(
        Path(result.papers[0].dossier_paths["json"]).read_text(encoding="utf-8")
    )
    assert dossier["summary"] == "The intervention mean was 255 and the control mean 17.7."
    assert dossier["recommendation"]["rationale"] == "The gap between 255 and 17.7 is descriptive."
    events = _read_debug_events(out / "debug.jsonl")
    pre_lint = next(event for event in events if event["event"] == "dossier_pre_lint")
    assert "{{span:S11}}" in pre_lint["data"]["summary"]
    validation = next(event for event in events if event["event"] == "validation")
    assert validation["data"]["findings"] == []

    literal_out = tmp_path / "literal"
    literal_service = ReviewService(
        _config(tmp_path),
        out=literal_out,
        debug=True,
        llm=_RewriteProseLLM(
            fixture_llm,
            summary="The intervention mean was 255 and {{span:S14}} was the control mean.",
            rationale=rationale,
        ),
    )

    literal = literal_service.start(_FIXTURE)

    assert literal.exit_code == 4
    report: dict[str, Any] = json.loads(
        (literal_out / "mini_paper" / "validation.json").read_text(encoding="utf-8")
    )
    assert any(
        finding["rule"] == "numeric_literals" and "'255'" in finding["message"]
        for finding in report["findings"]
    )


def test_service_synthesizes_an_overclaiming_review(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"
    service = ReviewService(
        _config(tmp_path),
        out=out,
        debug=True,
        llm=_OverclaimLLM(fixture_llm),
    )

    result = service.start(_FIXTURE)

    assert result.exit_code == 0
    paper = result.papers[0]
    assert paper.validation_status == "ok"
    dossier: dict[str, Any] = json.loads(
        Path(paper.dossier_paths["json"]).read_text(encoding="utf-8")
    )
    verdicts = {entry["claim_id"]: entry["verdict"] for entry in dossier["evidence_check"]}
    c3 = verdicts["C3"]
    assert c3["value"] == "Cannot be assessed"
    assert c3["reason_code"] == "inference_standard_not_met"
    assert c3["basis_code"] == "none"
    assert c3["evidence_confidence"] == "medium"
    assert [reference["span_id"] for reference in c3["evidence_refs"]] == ["S4"]

    gaps = {gap["id"]: gap for gap in dossier["reporting_gaps"]}
    assert gaps["GS1"]["gap_type"] == "missing_information"
    assert gaps["GS1"]["inference"] is False
    assert gaps["GS1"]["basis_refs"] == ["C3", "S4"]

    recommendation = dossier["recommendation"]
    assert recommendation["decision"] == "Major revision"
    assert recommendation["confidence"] == "medium"
    assert recommendation["confidence_percent"] == 69
    assert dossier["summary"].startswith("Under the review policy")
    assert "supports its descriptive claims" not in dossier["summary"]
    assert "cannot be assessed" in dossier["summary"]
    assert dossier["excluded_files"]

    synthesis = dossier["metadata"]["synthesis"]
    assert synthesis["policy_version"] == "2"
    assert synthesis["summary_regenerated"] is True
    assert synthesis["recommendation_recomputed"] is True
    changed = synthesis["changed_claims"]
    assert len(changed) == 1
    assert changed[0]["claim_id"] == "C3"
    assert changed[0]["prior_value"] == "Verified"
    assert changed[0]["new_value"] == "Cannot be assessed"
    assert changed[0]["prior_confidence"] == "high"
    assert changed[0]["new_confidence"] == "medium"

    events = _read_debug_events(out / "debug.jsonl")
    reviewed = next(event for event in events if event["event"] == "dossier_review")
    pre_lint = next(event for event in events if event["event"] == "dossier_pre_lint")
    synthesis_event = next(event for event in events if event["event"] == "synthesis")
    reviewed_c3 = next(
        entry["verdict"]
        for entry in reviewed["data"]["evidence_check"]
        if entry["claim_id"] == "C3"
    )
    pre_lint_c3 = next(
        entry["verdict"]
        for entry in pre_lint["data"]["evidence_check"]
        if entry["claim_id"] == "C3"
    )
    assert reviewed_c3["value"] == "Verified"
    assert pre_lint_c3["value"] == "Cannot be assessed"
    assert "synthesis" not in reviewed["data"]["metadata"]
    assert synthesis_event["data"] == synthesis


def test_service_debug_writes_a_pretty_json_snapshot(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(_config(tmp_path), out=out, debug=True, llm=fixture_llm).start(_FIXTURE)

    assert result.exit_code == 0
    jsonl_path = out / "debug.jsonl"
    json_path = out / "debug.json"
    assert jsonl_path.is_file()
    assert json_path.is_file()
    events = _read_debug_events(jsonl_path)
    raw = json_path.read_text(encoding="utf-8")
    payload: dict[str, Any] = json.loads(raw)
    assert payload == {"events": events}
    assert raw == json.dumps(payload, indent=4, ensure_ascii=False) + "\n"


def test_service_debug_logs_a_lint_failure(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"
    service = ReviewService(
        _config(tmp_path),
        out=out,
        debug=True,
        llm=_InvalidRecommendationLLM(fixture_llm),
    )

    result = service.start(_FIXTURE)

    assert result.exit_code == 4
    events = _read_debug_events(out / "debug.jsonl")
    assert (out / "debug.json").is_file()
    names = _event_names(events)
    assert {"dossier_pre_lint", "validation"} <= names
    validation = next(event for event in events if event["event"] == "validation")
    findings: list[dict[str, Any]] = validation["data"]["findings"]
    assert any(finding["rule"] == "recommendation" for finding in findings)


def test_service_mock_uses_make_client_without_a_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
) -> None:
    captured: dict[str, object] = {}
    responses = tmp_path / "mock.json"
    _ = responses.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(responses))

    def fake_make_client(
        config: AppConfig,
        *,
        mock: bool,
        responses_path: Path | None = None,
        call_sink: Callable[[LLMCall], None] | None = None,
        use_cache: bool = True,
    ) -> LLMClient:
        captured["mock"] = mock
        captured["responses_path"] = responses_path
        captured["call_sink"] = call_sink
        captured["use_cache"] = use_cache
        return fixture_llm

    monkeypatch.setattr(review_service_module, "make_client", fake_make_client)
    monkeypatch.delenv(_KEY_VAR, raising=False)

    result = ReviewService(_config(tmp_path), mock=True, out=tmp_path / "run").start(_FIXTURE)

    assert result.exit_code == 0
    assert captured["mock"] is True
    assert captured["responses_path"] == responses
    assert captured["call_sink"] is not None
    assert captured["use_cache"] is True


@pytest.mark.parametrize(
    ("no_cache", "expected"),
    [(False, True), (True, False)],
)
def test_service_forwards_the_cache_bypass_to_make_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_llm: LLMClient,
    no_cache: bool,
    expected: bool,
) -> None:
    captured: dict[str, object] = {}
    responses = tmp_path / "mock.json"
    _ = responses.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(responses))

    def fake_make_client(
        config: AppConfig,
        *,
        mock: bool,
        responses_path: Path | None = None,
        call_sink: Callable[[LLMCall], None] | None = None,
        use_cache: bool = True,
    ) -> LLMClient:
        captured["use_cache"] = use_cache
        return fixture_llm

    monkeypatch.setattr(review_service_module, "make_client", fake_make_client)

    result = ReviewService(
        _config(tmp_path),
        mock=True,
        out=tmp_path / "run",
        no_cache=no_cache,
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert captured["use_cache"] is expected


def test_service_mock_missing_responses_fails_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(tmp_path / "absent.json"))
    out = tmp_path / "run"

    with pytest.raises(PreflightError) as raised:
        _ = ReviewService(_config(tmp_path), mock=True, out=out).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert "not found" in raised.value.problem
    assert "AIVONY_MOCK_RESPONSES" in raised.value.fix
    assert not out.exists()


def test_service_mock_invalid_responses_fails_preflight(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = tmp_path / "mock.json"
    _ = responses.write_text("not a json mapping", encoding="utf-8")
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(responses))
    out = tmp_path / "run"

    with pytest.raises(PreflightError) as raised:
        _ = ReviewService(_config(tmp_path), mock=True, out=out).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert "cannot read mock responses" in raised.value.problem
    assert "re-record" in raised.value.fix
    assert not out.exists()


def test_service_blocks_spend_without_a_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(_KEY_VAR, raising=False)
    config = AppConfig(
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_json=True,
                max_context=8192,
            )
        ],
        roles={
            role: RoleConfig(provider_id="local", model="test-model")
            for role in (Role.EXTRACTOR, Role.CLASSIFIER, Role.REVIEWER)
        },
        data_root=str(tmp_path / "data"),
    )
    out = tmp_path / "run"

    with pytest.raises(PreflightError) as raised:
        _ = ReviewService(config, out=out).start(_FIXTURE)

    assert raised.value.exit_code == 2
    assert _KEY_VAR in raised.value.cause
    rendered = format_error(raised.value)
    assert "Problem:" in rendered
    assert "Fix:" in rendered
    assert "Traceback" not in rendered
    assert not out.exists()


class _ScopedRepositoryFixture:
    """Helpers to build a real two-paper repository for resolver tests."""

    def __init__(self, tmp_path: Path) -> None:
        self.db: Database = Database(tmp_path / "run.sqlite")
        self.db.migrate()
        self.repository: Repository = Repository(self.db)

    def close(self) -> None:
        """Close the underlying database."""
        self.db.close()


def _page_span(span_id: str, text: str) -> Span:
    """Build a minimal page span with a matching text hash."""
    return Span(
        span_id=span_id,
        file="paper.pdf",
        kind=LocatorKind.PAGE_SPAN,
        page=1,
        char_start=0,
        char_end=len(text),
        text=text,
        text_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
    )


def _empty_manifests(quarantine: list[QuarantineRecord] | None = None) -> PageManifests:
    """Build empty manifests, optionally with page-level quarantine rows."""
    return PageManifests(
        visible_spans=[],
        quarantine=[] if quarantine is None else list(quarantine),
        held=[],
        excluded_files=[],
        visible_hash="test-visible-hash",
    )


def test_run_resolver_scopes_span_and_derived_ids_by_paper(tmp_path: Path) -> None:
    fixture = _ScopedRepositoryFixture(tmp_path)
    try:
        repository = fixture.repository
        repository.insert_span("run", "paper-a", _page_span("S1", "alpha evidence"))
        repository.insert_span("run", "paper-b", _page_span("S1", "beta evidence"))
        repository.insert_derived_value(
            "run",
            "paper-a",
            DerivedValue(id="D1", operation="sum", input_span_ids=[], computed_output="1.00"),
        )
        repository.insert_derived_value(
            "run",
            "paper-b",
            DerivedValue(id="D1", operation="sum", input_span_ids=[], computed_output="2.00"),
        )
        repository.insert_quarantine(
            QuarantineRecord(
                quarantine_id="Q1",
                paper_id="paper-b",
                file="paper.pdf",
                page=1,
                span_id="S1",
                label="correction",
                reason="prohibited_type",
            )
        )
        page_quarantine = QuarantineRecord(
            quarantine_id="Q2",
            paper_id="paper-b",
            file="paper.pdf",
            page=3,
            label="correction",
            reason="prohibited_type",
        )
        resolver_a = _RunResolver(repository, _empty_manifests(), "paper-a")
        resolver_b = _RunResolver(repository, _empty_manifests([page_quarantine]), "paper-b")

        span_a = resolver_a.get_span("S1")
        span_b = resolver_b.get_span("S1")
        assert span_a is not None
        assert span_a.text == "alpha evidence"
        assert span_b is not None
        assert span_b.text == "beta evidence"

        derived_a = resolver_a.get_derived_value("D1")
        derived_b = resolver_b.get_derived_value("D1")
        assert derived_a is not None
        assert derived_a.computed_output == "1.00"
        assert derived_b is not None
        assert derived_b.computed_output == "2.00"

        assert resolver_a.is_quarantined(span_id="S1") is False
        assert resolver_b.is_quarantined(span_id="S1") is True
        assert resolver_a.is_quarantined(file="paper.pdf") is False
        assert resolver_a.is_quarantined(file="paper.pdf", page=3) is False
        assert resolver_b.is_quarantined(file="paper.pdf") is False
        assert resolver_b.is_quarantined(file="paper.pdf", page=3) is True
    finally:
        fixture.close()


def test_service_publishes_collection_artifacts_on_a_partial_run(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "good", "bad")
    out = tmp_path / "run"

    result = ReviewService(
        _config(tmp_path),
        out=out,
        llm=_FailingLLM(fixture_llm, frozenset({"bad"})),
    ).start(collection)

    assert result.exit_code == 3
    assert set(result.artifacts) == {"index", "collection_summary", "run_log"}
    index = (out / "index.md").read_text(encoding="utf-8")
    assert "good" in index
    assert "bad" in index
    assert "model_unavailable" in index
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["totals"]["papers"] == 2
    assert run_log["totals"]["published"] == 1
    assert run_log["totals"]["failed"] == 1
    by_id = {paper["paper_id"]: paper for paper in run_log["papers"]}
    assert by_id["good"]["status"] == "ok"
    assert by_id["bad"]["status"] == "failed"
    assert by_id["bad"]["validation_status"] == "not_run"
    summary = (out / "collection_summary.md").read_text(encoding="utf-8")
    assert "**Status:** not_assessed" in summary


def test_call_recorder_clears_paper_scope_for_run_level_calls(tmp_path: Path) -> None:
    db = Database(tmp_path / "run.sqlite")
    db.migrate()
    try:
        repository = Repository(db)
        repository.insert_run(
            RunManifest(
                run_id="run",
                schema_version="1",
                pipeline_version="test",
                policy_version="1",
                prompt_version="1",
                git_commit="unknown",
                config_hash="0" * 64,
                started_at="2025-01-01T00:00:00+00:00",
            )
        )
        recorder = CallRecorder(repository, "run")
        recorder.begin_paper("mini_paper")
        recorder.begin_run_scope()
        recorder(
            LLMCall(
                call_id="summary-call",
                role=Role.SUMMARIZER,
                provider_id="mock",
                prompt_hash="hash",
                created_at="2025-01-01T00:00:00+00:00",
            )
        )
        row = (
            db.connect()
            .execute("SELECT paper_id FROM model_calls WHERE call_id = ?", ("summary-call",))
            .fetchone()
        )
        assert row is not None
        assert row["paper_id"] is None
    finally:
        db.close()


def test_service_stores_and_projects_a_trimmed_run_name(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(
        _config(tmp_path),
        name="  baseline  ",
        out=out,
        llm=fixture_llm,
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert result.name == "baseline"
    assert result.elapsed_ms is not None
    assert result.elapsed_ms >= 0
    paper = result.papers[0]
    assert paper.elapsed_ms is not None
    assert paper.elapsed_ms >= 0
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["name"] == "baseline"
    assert (
        (out / "index.md").read_text(encoding="utf-8").startswith("# Paper index: baseline (run)\n")
    )
    db = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    try:
        repository = Repository(db)
        manifest = repository.get_run("run")
        assert manifest is not None
        assert manifest.name == "baseline"
        assert result.elapsed_ms == elapsed_ms(manifest.started_at, manifest.ended_at)
        stored_paper = repository.get_paper("run", "mini_paper")
        assert stored_paper is not None
        assert paper.elapsed_ms == elapsed_ms(stored_paper.started_at, stored_paper.ended_at)
    finally:
        db.close()


def test_service_blank_name_is_stored_as_no_name(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    out = tmp_path / "run"

    result = ReviewService(
        _config(tmp_path),
        name="   ",
        out=out,
        llm=fixture_llm,
    ).start(_FIXTURE)

    assert result.exit_code == 0
    assert result.name is None
    assert result.elapsed_ms is not None
    run_log: dict[str, Any] = json.loads((out / "run_log.json").read_text(encoding="utf-8"))
    assert run_log["name"] is None
    assert (out / "index.md").read_text(encoding="utf-8").startswith("# Paper index: run\n")
    db = Database(tmp_path / "data" / "runs" / "run" / "run.sqlite")
    try:
        manifest = Repository(db).get_run("run")
    finally:
        db.close()
    assert manifest is not None
    assert manifest.name is None


def test_two_runs_may_share_a_name_without_sharing_ids(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    first = ReviewService(
        _config(tmp_path),
        name="baseline",
        out=tmp_path / "first",
        llm=fixture_llm,
    ).start(_FIXTURE)
    second = ReviewService(
        _config(tmp_path),
        name="baseline",
        out=tmp_path / "second",
        llm=fixture_llm,
    ).start(_FIXTURE)

    assert first.name == second.name == "baseline"
    assert first.run_id == "first"
    assert second.run_id == "second"
    assert first.run_id != second.run_id


@pytest.mark.parametrize(
    "bad_name",
    [
        "x" * 81,
        "line\nbreak",
        "carriage\rreturn",
        "tab\tname",
        "nul\x00char",
    ],
)
def test_invalid_run_name_is_rejected_before_the_run_starts(
    tmp_path: Path,
    bad_name: str,
) -> None:
    out = tmp_path / "run"

    with pytest.raises(PreflightError) as raised:
        ReviewService(_config(tmp_path), name=bad_name, out=out)

    assert raised.value.exit_code == 2
    assert "name" in raised.value.problem
    assert raised.value.fix
    assert not out.exists()


def test_schema_v7_adds_a_nullable_name_to_a_v6_database(tmp_path: Path) -> None:
    db = Database(tmp_path / "run.sqlite")
    db.migrate()
    try:
        repository = Repository(db)
        repository.insert_run(
            RunManifest(
                run_id="run",
                name="baseline",
                schema_version="1",
                pipeline_version="test",
                policy_version="1",
                prompt_version="1",
                git_commit="unknown",
                config_hash="0" * 64,
                started_at="2025-01-01T00:00:00+00:00",
            )
        )
        assert repository.get_run("run") is not None
        connection = db.connect()
        _ = connection.execute("ALTER TABLE runs DROP COLUMN name")
        _ = connection.execute("PRAGMA user_version = 6")

        db.migrate()

        assert SCHEMA_VERSION == 7
        version = connection.execute("PRAGMA user_version").fetchone()
        assert version is not None
        assert int(version[0]) == SCHEMA_VERSION
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(runs)")}
        assert "name" in columns
        manifest = repository.get_run("run")
        assert manifest is not None
        assert manifest.name is None
    finally:
        db.close()
