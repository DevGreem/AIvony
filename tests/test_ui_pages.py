"""NiceGUI page tests with a fake service.

The module is skipped when NiceGUI is not installed, so the offline core suite
does not need the optional extra. Pages are built in an isolated NiceGUI test
harness; runs are synchronous fakes, with no model call, database, or parser.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from aivony.service import PaperResult, RunResult
from aivony.service.history import DefaultRunHistory
from aivony.types import (
    CancelToken,
    ProgressSink,
    ReasoningArtifact,
    ReasoningCall,
    ReasoningProgress,
    RunHistoryEntry,
)
from aivony.ui.state import (
    Artifact,
    ReasoningView,
    RunOptions,
    RunView,
    UiState,
    build_run_view,
)


class FakeService:
    """A review service double that returns a prepared result or raises."""

    def __init__(
        self,
        *,
        out: Path,
        result: RunResult | None = None,
        error: BaseException | None = None,
        progress_events: tuple[ReasoningProgress, ...] = (),
    ) -> None:
        self.out: Path = out
        self.result: RunResult | None = result
        self.error: BaseException | None = error
        self.progress_events: tuple[ReasoningProgress, ...] = progress_events
        self.started_with: str | None = None
        self.progress: ProgressSink | None = None
        self.cancel: CancelToken | None = None

    def resolve_out(self, folder: str | Path) -> Path:
        """Return the prepared output directory."""
        del folder
        return self.out

    def start(
        self,
        folder: str | Path,
        *,
        progress: ProgressSink | None = None,
        cancel: CancelToken | None = None,
    ) -> RunResult:
        """Return the prepared result or raise the prepared error."""
        self.started_with = str(folder)
        self.progress = progress
        self.cancel = cancel
        if progress is not None:
            for event in self.progress_events:
                progress(event)
        if self.error is not None:
            raise self.error
        assert self.result is not None
        return self.result


class FakeFactory:
    """A service factory that records the options selected in the form."""

    def __init__(self, service: FakeService) -> None:
        self.service: FakeService = service
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        *,
        mock: bool,
        allow_in_repo: bool,
        manifest: str | Path | None,
        out: str | Path | None,
        debug: bool,
        name: str | None = None,
        no_cache: bool = False,
        execution_consent: str = "disabled",
        vision_enabled: bool = False,
        resolve_enabled: bool = False,
        too_long_policy: str = "stop",
    ) -> FakeService:
        self.calls.append(
            {
                "mock": mock,
                "allow_in_repo": allow_in_repo,
                "manifest": manifest,
                "out": out,
                "debug": debug,
                "name": name,
                "no_cache": no_cache,
                "execution_consent": execution_consent,
                "vision_enabled": vision_enabled,
                "resolve_enabled": resolve_enabled,
                "too_long_policy": too_long_policy,
            }
        )
        return self.service


class FakePreflightError(Exception):
    """A problem/cause/fix error shaped like the service's PreflightError."""

    problem = "missing API key for role 'reviewer'"
    cause = "environment variable AIVONY_TEST_KEY is not set"
    fix = "export AIVONY_TEST_KEY or run the review with --mock"
    exit_code = 2


class FakeHistory:
    """A published-run backend double backed by prepared entries and results."""

    def __init__(
        self,
        *,
        entries: list[RunHistoryEntry],
        results: dict[str, RunResult],
    ) -> None:
        self.entries: list[RunHistoryEntry] = entries
        self.results: dict[str, RunResult] = results
        self.loaded: list[str] = []

    def list_runs(self) -> list[RunHistoryEntry]:
        """Return the prepared entries."""
        return list(self.entries)

    def load_run(self, out_dir: str) -> RunResult | None:
        """Return the prepared result for one output directory."""
        self.loaded.append(out_dir)
        return self.results.get(out_dir)


@asynccontextmanager
async def _user(
    *,
    factory: Any,
    state: UiState,
    build_pages: Any,
    history: Any = None,
) -> AsyncGenerator[Any]:
    """Run an isolated NiceGUI simulation with page decorators registered."""
    nicegui: Any = __import__("nicegui")
    testing: Any = __import__("nicegui.testing", fromlist=["User"])
    general: Any = __import__(
        "nicegui.testing.general",
        fromlist=["nicegui_reset_globals", "prepare_simulation"],
    )
    httpx2: Any = __import__("httpx2")
    os.environ["NICEGUI_USER_SIMULATION"] = "true"
    try:
        with general.nicegui_reset_globals():
            general.prepare_simulation()
            build_pages(factory=factory, state=state, history=history)
            # Page decorators require script mode off; pytest already reports
            # false, but setting it keeps the harness usable outside pytest too.
            nicegui.core.script_mode = False
            nicegui.ui.run(storage_secret="simulated secret")
            async with nicegui.core.app.router.lifespan_context(nicegui.core.app):
                transport = httpx2.ASGITransport(app=nicegui.core.app)
                async with httpx2.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as client:
                    yield testing.User(client)
    finally:
        os.environ.pop("NICEGUI_USER_SIMULATION", None)


@pytest.fixture
def ui_api() -> tuple[Any, Any]:
    """Import NiceGUI and the page builder, or skip the test."""
    pytest.importorskip("nicegui")
    nicegui: Any = __import__("nicegui")
    screens: Any = __import__("aivony.ui.screens", fromlist=["build_pages"])
    return nicegui.ui, screens.build_pages


def _write_dossier(
    out: Path,
    paper_id: str,
    *,
    markdown: str = "# Dossier\n\nReadable.\n",
    data: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Write a dossier pair and return its paths."""
    paper_dir = out / paper_id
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


def _result(
    out: Path,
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
        run_id=out.name,
        out_dir=str(out),
        papers=papers,
        exit_code=exit_code,
        errors=[] if errors is None else errors,
        cache_hits=cache_hits,
        stop_reason=stop_reason,
        name=name,
        elapsed_ms=elapsed_ms,
    )


def _progress_event(
    call_id: str,
    *,
    paper_id: str | None = "paper",
    role: str = "reviewer",
    model: str | None = "model-a",
    text: str = "Live thought.",
    reasoning_tokens: int = 0,
    truncated: bool = False,
) -> ReasoningProgress:
    """Build one live reasoning event that the page can render."""
    return ReasoningProgress(
        run_id="run",
        paper_id=paper_id,
        call=ReasoningCall(
            call_id=call_id,
            role=role,
            provider_id="stub",
            model=model,
            created_at="2026-12-09T10:00:00+00:00",
            reasoning=text,
            reasoning_tokens=reasoning_tokens,
            truncated=truncated,
        ),
    )


def _live_codes(user: Any, ui: Any) -> list[Any]:
    """Return the rendered ``ui.code`` elements of one simulated page."""
    return [element for element in user.client.elements.values() if isinstance(element, ui.code)]


def _execution_entry(
    execution_id: str = "X0123456789abcdef",
    *,
    file: str | None = "analysis.py",
    command: str = "python analysis.py",
    isolation_tier: str = "process",
    exit_code: int = 0,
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


def _write_executions(
    out: Path,
    paper_id: str,
    entries: list[dict[str, Any]],
) -> str:
    """Write a synthetic executions.json and return its path."""
    paper_dir = out / paper_id
    paper_dir.mkdir(parents=True, exist_ok=True)
    path = paper_dir / "executions.json"
    document: dict[str, Any] = {
        "schema_version": "execution-artifact-v1",
        "run_id": out.name,
        "paper_id": paper_id,
        "truncated": False,
        "executions": entries,
    }
    _ = path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def test_empty_run_list_renders(ui_api: tuple[Any, Any]) -> None:
    _ui, build_pages = ui_api
    factory = FakeFactory(FakeService(out=Path("/tmp/out")))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/")
            await user.should_see("No runs in this session yet.")
            await user.should_see("Start one from the New run page.")

    asyncio.run(scenario())


def test_completed_run_list_renders(tmp_path: Path, ui_api: tuple[Any, Any]) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/")
            await user.should_see(str(tmp_path / "collection"))
            await user.should_see("complete")
            await user.should_see("Open run")

    asyncio.run(scenario())


def test_new_run_flow_and_escaped_dossier(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "run"
    script = "<script>alert('paper-supplied')</script>"
    dossier = _write_dossier(
        out,
        "paper",
        markdown=f"# Dossier\n\n## Summary\n\n{script}\n\n**Readable Markdown.**\n",
    )
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()
    before = (out / "paper" / "dossier.md").read_text(encoding="utf-8")

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)
            await user.should_see("execution: not available")
            await user.should_see("Cost: not available")
            user.find(marker="ui-dossier-button").click()
            await user.should_see("Dossier (Markdown)", retries=40)
            markdowns = [
                element
                for element in user.client.elements.values()
                if isinstance(element, ui.markdown)
            ]
            rendered = [str(element._props.get("innerHTML", "")) for element in markdowns]
            dossier_html = next(html for html in rendered if "Readable Markdown" in html)
            assert "<script>" not in dossier_html.lower()
            assert "&lt;script&gt;" in dossier_html
            assert "Readable Markdown" in dossier_html

    asyncio.run(scenario())

    assert factory.calls
    assert factory.calls[0]["mock"] is False
    assert (out / "paper" / "dossier.md").read_text(encoding="utf-8") == before


def test_new_run_name_is_trimmed_and_empty_means_none(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            await user.should_see("Run name (optional)")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-run-name").type("  baseline run  ")
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

    asyncio.run(scenario())

    assert [call["name"] for call in factory.calls] == ["baseline run", None]


def test_new_run_rejects_an_overlong_name_before_building_the_service(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    factory = FakeFactory(FakeService(out=out))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-run-name").type("x" * 81)
            user.find(marker="ui-start-run").click()
            await user.should_see("at most 80 characters", retries=20)
            assert not factory.calls

    asyncio.run(scenario())


def test_run_page_shows_the_name_and_both_durations(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(
        out,
        [
            _paper("paper", dossier_paths=dossier, elapsed_ms=842),
            _paper("unfinished", elapsed_ms=None),
        ],
        name="baseline no vision",
        elapsed_ms=62_000,
    )
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(name="baseline no vision"),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("baseline no vision", retries=40)
            await user.should_see("run_id: run")
            await user.should_see("run time: 1m 02s")
            await user.should_see("842 ms")
            await user.should_see("unavailable")

    asyncio.run(scenario())

    assert session.view is not None
    assert session.view.elapsed_ms == 62_000


def test_history_row_shows_the_name_and_the_human_duration(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    named_out = tmp_path / "named-run"
    legacy_out = tmp_path / "legacy-run"
    _write_dossier(named_out, "paper")
    _write_dossier(legacy_out, "paper")
    named = _history_entry(named_out, name="baseline", elapsed_ms=12_300)
    legacy = _history_entry(legacy_out)
    history = FakeHistory(
        entries=[named, legacy],
        results={
            str(named_out): _result(named_out, [_paper("paper")]),
            str(legacy_out): _result(legacy_out, [_paper("paper")]),
        },
    )
    factory = FakeFactory(FakeService(out=named_out))
    state = UiState()

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open("/")
            await user.should_see("baseline")
            await user.should_see("run id: named-run")
            await user.should_see("time: 12.3 s")
            await user.should_see("legacy-run")
            await user.should_see("time: unavailable")

    asyncio.run(scenario())


def test_new_run_cache_switch_defaults_off_and_forwards_the_bypass(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            await user.should_see("Use response cache")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-use-cache").click()
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

    asyncio.run(scenario())

    # The cache is off by default, so a normal run calls the model; turning the
    # switch on stops forwarding --no-cache.
    assert [call["no_cache"] for call in factory.calls] == [True, False]


def test_new_run_execution_vision_and_resolution_switches_forward(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            await user.should_see("Allow code execution")
            await user.should_see("not a security boundary")
            await user.should_see("Enable vision (requires a vision-capable provider)")
            await user.should_see("Resolve cited resources (network; allowlisted)")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-allow-execution").click()
            user.find(marker="ui-vision-enabled").click()
            user.find(marker="ui-resolve-enabled").click()
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

    asyncio.run(scenario())

    assert factory.calls[0]["execution_consent"] == "disabled"
    assert factory.calls[0]["vision_enabled"] is False
    assert factory.calls[0]["resolve_enabled"] is False
    assert factory.calls[1]["execution_consent"] == "allowed"
    assert factory.calls[1]["vision_enabled"] is True
    assert factory.calls[1]["resolve_enabled"] is True


def test_new_run_too_long_policy_defaults_to_stop_and_forwards_both_choices(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            await user.should_see("If a paper exceeds the model context")
            policy: Any = next(iter(user.find(marker="ui-too-long-policy").elements))
            assert policy.value == "stop"
            assert list(policy.options) == ["stop", "summarize"]
            assert "ask" not in list(policy.options)
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

            await user.open("/new-run")
            with user.client:
                policy = next(iter(user.find(marker="ui-too-long-policy").elements))
                policy.value = "summarize"
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("Open Dossier", retries=80)

    asyncio.run(scenario())

    assert [call["too_long_policy"] for call in factory.calls] == ["stop", "summarize"]


def test_too_long_paper_is_rendered_with_its_unassessed_sections(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(
        out,
        "paper-05",
        data={"sections_not_assessed": ["Methods", "Results"]},
    )
    result = _result(
        out,
        [_paper("paper-05", status="too_long", dossier_paths=dossier)],
        exit_code=3,
    )
    factory = FakeFactory(FakeService(out=out, result=result))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("too_long", retries=80)
            await user.should_see("Sections not assessed: Methods, Results", retries=20)
            await user.should_see("exit code 3", retries=20)

    asyncio.run(scenario())


def test_run_page_shows_the_recorded_cache_hits(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    cached = _result(out, [_paper("paper", dossier_paths=dossier)], cache_hits=2)
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(cached))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("cache hits: 2")
            await user.should_see("no model call")

    asyncio.run(scenario())

    second = state.create(
        folder=str(tmp_path / "fresh"),
        options=RunOptions(use_cache=False),
        out_dir=str(out),
    )
    second.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))

    async def fresh_scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{second.ui_id}")
            await user.should_see("no cache hits")

    asyncio.run(fresh_scenario())


def test_run_page_execution_results_dialog_lists_collapsed_entries(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "run"
    script = "<script>alert('paper-supplied')</script>"
    dossier = _write_dossier(out, "paper")
    dossier["executions"] = _write_executions(
        out,
        "paper",
        [
            _execution_entry(code=f'print("{script}")\n', output="42\n"),
            _execution_entry(
                execution_id="Xfedcba9876543210",
                file="model.r",
                command="Rscript model.r",
                outcome="failed",
                exit_code=1,
                duration_ms=250,
                failure_class="nonzero_exit",
                output="boom\n",
                code="stop('boom')\n",
            ),
        ],
    )
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            _ = user.find(marker="ui-execution-results-button")
            user.find(marker="ui-execution-results-button").click()
            await user.should_see("Resultados de ejecución — paper")
            await user.should_see("analysis.py — succeeded · exit 0 · 123 ms")
            await user.should_see("model.r — failed · nonzero_exit · 250 ms")
            await user.should_not_see(marker="ui-execution-code")
            await user.should_not_see(marker="ui-execution-output")
            await user.should_not_see("paper-supplied")

            entries = sorted(
                user.find(marker="ui-execution-entry").elements,
                key=lambda element: element.id,
            )
            assert len(entries) == 2
            assert all(entry.value is False for entry in entries)

            entries[0].open()
            await user.should_see("paper-supplied")
            await user.should_see("Output (up to 20 lines)")
            code = user.find(marker="ui-execution-code").elements
            assert len(code) == 1
            code_element = next(iter(code))
            assert isinstance(code_element, ui.code)
            assert script in code_element.content
            rendered = [
                str(element._props.get("innerHTML", ""))
                for element in user.client.elements.values()
                if isinstance(element, ui.markdown)
            ]
            literal = next(html for html in rendered if "&lt;script&gt;" in html)
            assert "<script>" not in literal.lower()
            assert "paper-supplied" in literal
            output = user.find(marker="ui-execution-output").elements
            assert len(output) == 1
            assert next(iter(output)).content == "42"

    asyncio.run(scenario())


def test_execution_results_dialog_reports_a_missing_artifact(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            user.find(marker="ui-execution-results-button").click()
            await user.should_see("Resultados de ejecución — paper")
            await user.should_see("no executions dossier path was published")
            await user.should_not_see(marker="ui-execution-entry")

    asyncio.run(scenario())


def test_execution_results_dialog_reports_no_executions(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    dossier["executions"] = _write_executions(out, "paper", [])
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            user.find(marker="ui-execution-results-button").click()
            await user.should_see("Resultados de ejecución — paper")
            await user.should_see("No code executions were recorded for this paper.")
            await user.should_not_see(marker="ui-execution-entry")

    asyncio.run(scenario())


def test_dossier_page_data_and_code_card_opens_the_same_dialog(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    dossier["executions"] = _write_executions(
        out,
        "paper",
        [_execution_entry(code="print(7 * 6)\n", output="42\n")],
    )
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}/papers/paper")
            await user.should_see("Data and code check")
            user.find(marker="ui-execution-results-button").click()
            await user.should_see("Resultados de ejecución — paper")
            entry = next(iter(user.find(marker="ui-execution-entry").elements))
            entry.open()
            await user.should_see("print(7 * 6)")

    asyncio.run(scenario())


def test_history_run_reports_cache_hits_as_unknown(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "previous-run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)], cache_hits=2)
    entry = _history_entry(out)
    history = FakeHistory(entries=[entry], results={str(out): result})
    factory = FakeFactory(FakeService(out=out))
    state = UiState()
    session = state.register_history(entry)

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("cache hits: unknown (previous run)", retries=40)
            await user.should_not_see("cache hits: 2")

    asyncio.run(scenario())


def test_empty_folder_shows_a_form_error(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    factory = FakeFactory(FakeService(out=tmp_path / "run"))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            user.find(marker="ui-start-run").click()
            await user.should_see("Problem: enter a paper folder.")

    asyncio.run(scenario())

    assert not factory.calls


def test_missing_key_error_shows_problem_cause_and_fix(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    out.mkdir()
    factory = FakeFactory(FakeService(out=out, error=FakePreflightError()))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/new-run")
            user.find(marker="ui-folder").type(str(tmp_path / "collection"))
            user.find(marker="ui-start-run").click()
            await user.should_see("missing API key", retries=80)
            await user.should_see("AIVONY_TEST_KEY")
            await user.should_see("--mock")
            await user.should_not_see("Traceback")

    asyncio.run(scenario())


def test_partial_run_shows_the_failure_and_keeps_the_good_dossier(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    good = _write_dossier(out, "good", markdown="# Good paper\n\nReadable.\n")
    bad = _write_dossier(out, "bad", markdown="# Failed paper\n")
    result = _result(
        out,
        [
            _paper("good", dossier_paths=good),
            _paper(
                "bad",
                status="failed",
                validation_status="not_run",
                dossier_paths=bad,
                error="model_unavailable",
            ),
        ],
        exit_code=3,
        errors=["bad: model_unavailable"],
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("partial")
            await user.should_see("model_unavailable")
            await user.should_see("2 paper(s)")
            user.find(marker="ui-dossier-button").click()
            await user.should_see("Readable.", retries=40)
            await user.should_see("Good paper")

    asyncio.run(scenario())


def test_stopped_run_shows_the_stopped_badge_and_message(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    result = _result(
        out,
        [_paper("paper", dossier_paths=dossier)],
        exit_code=3,
        errors=["run stopped: stopped_by_user: the user stopped the run"],
        stop_reason="stopped_by_user",
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Stopped by the user.")
            await user.should_see("stopped")
            await user.should_see("run stopped: stopped_by_user")
            user.find(marker="ui-dossier-button").click()
            await user.should_see("Readable.", retries=40)

    asyncio.run(scenario())


def test_validation_failure_shows_the_report_path(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper", markdown="# Validation failed\n")
    validation = out / "paper" / "validation.json"
    _ = validation.write_text('{"ok": false, "findings": []}', encoding="utf-8")
    dossier["validation"] = str(validation)
    result = _result(
        out,
        [
            _paper(
                "paper",
                status="failed",
                validation_status="validation_failed",
                dossier_paths=dossier,
                error="validation_failed",
            )
        ],
        exit_code=4,
        errors=["paper: validation_failed"],
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(),
        out_dir=str(out),
    )
    session.finish(build_run_view(result))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("validation_failed")
            await user.should_see(str(validation))
            user.find(marker="ui-dossier-button").click()
            await user.should_see("Validation report (read-only)", retries=40)
            await user.should_see(f"Path: {validation}")

    asyncio.run(scenario())


def test_unknown_run_is_not_found(tmp_path: Path, ui_api: tuple[Any, Any]) -> None:
    _ui, build_pages = ui_api
    factory = FakeFactory(FakeService(out=tmp_path / "run"))
    state = UiState()

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open("/runs/does-not-exist")
            await user.should_see("Not found")

    asyncio.run(scenario())


def _history_entry(
    out: Path,
    *,
    status: str = "complete",
    has_run_log: bool = True,
    name: str | None = None,
    elapsed_ms: int | None = None,
) -> RunHistoryEntry:
    """Build a published-run entry for the page tests."""
    return RunHistoryEntry(
        run_id=out.name,
        name=name,
        out_dir=str(out),
        status=status,
        paper_count=1,
        created_at="2026-12-09T10:00:00+00:00",
        elapsed_ms=elapsed_ms,
        has_run_log=has_run_log,
    )


def test_runs_page_lists_previous_runs_from_history(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "previous-run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    entry = _history_entry(out)
    history = FakeHistory(entries=[entry], results={str(out): result})
    factory = FakeFactory(FakeService(out=out))
    state = UiState()

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open("/")
            await user.should_see("Previous runs")
            await user.should_see("previous-run")
            await user.should_see("1 paper(s)")
            await user.should_see("Open run")
            assert state.history()
            assert state.history()[0].status_hint == "complete"

    asyncio.run(scenario())


def test_legacy_history_run_is_labelled_without_a_run_log(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "legacy-run"
    _write_dossier(out, "paper")
    entry = _history_entry(out, status="published", has_run_log=False)
    history = FakeHistory(entries=[entry], results={str(out): _result(out, [_paper("paper")])})
    factory = FakeFactory(FakeService(out=out))
    state = UiState()

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open("/")
            await user.should_see("legacy-run")
            await user.should_see("published (legacy, no run log)")

    asyncio.run(scenario())


def test_opening_a_history_run_loads_the_view_and_the_dossier(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "previous-run"
    dossier = _write_dossier(
        out,
        "paper",
        markdown="# Dossier\n\nSelectable dossier text.\n",
    )
    _ = (out / "index.md").write_text("# Index\n\nSelectable index text.\n", encoding="utf-8")
    _ = (out / "collection_summary.md").write_text(
        "# Summary\n\nSelectable summary text.\n",
        encoding="utf-8",
    )
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    entry = _history_entry(out)
    history = FakeHistory(entries=[entry], results={str(out): result})
    factory = FakeFactory(FakeService(out=out))
    state = UiState()
    session = state.register_history(entry)

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Selectable index text.", retries=40)
            await user.should_see("1 paper(s)")
            markdowns = [
                element
                for element in user.client.elements.values()
                if isinstance(element, ui.markdown)
            ]
            rendered = {
                "index": next(
                    element
                    for element in markdowns
                    if "Selectable index text" in str(element._props.get("innerHTML", ""))
                ),
                "summary": next(
                    element
                    for element in markdowns
                    if "Selectable summary text" in str(element._props.get("innerHTML", ""))
                ),
            }
            assert all("aivony-selectable" in element._classes for element in rendered.values())
            assert all("aivony-scroll" in element._classes for element in rendered.values())
            user.find(marker="ui-dossier-button").click()
            await user.should_see("Dossier (Markdown)", retries=40)
            await user.should_see("Selectable dossier text.")
            dossier_markdown = next(
                element
                for element in user.client.elements.values()
                if isinstance(element, ui.markdown)
                and "Selectable dossier text" in str(element._props.get("innerHTML", ""))
            )
            assert "aivony-selectable" in dossier_markdown._classes
            assert "aivony-scroll" in dossier_markdown._classes
            _ = user.find(marker="ui-dossier-markdown")
            _ = user.find(marker="ui-copy-dossier")
            _ = user.find(marker="ui-copy-status")

    asyncio.run(scenario())

    assert history.loaded == [str(out)]
    assert session.view is not None
    assert session.status == "complete"


def test_history_does_not_duplicate_a_live_run(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "live-run"
    dossier = _write_dossier(out, "paper")
    result = _result(out, [_paper("paper", dossier_paths=dossier)])
    state = UiState()
    live = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    live.finish(build_run_view(result))
    history = FakeHistory(entries=[_history_entry(out)], results={str(out): result})
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open("/")
            await user.should_see("Runs in this session")
            await user.should_see("No previous runs were found under the output root.")
            assert len(state.all()) == 1
            assert state.history() == ()

    asyncio.run(scenario())


def test_history_load_failure_shows_an_error(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "missing-run"
    entry = _history_entry(out)
    history = FakeHistory(entries=[entry], results={})
    factory = FakeFactory(FakeService(out=out))
    state = UiState()
    session = state.register_history(entry)

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("could not be loaded", retries=40)
            await user.should_see("Problem:")
            await user.should_see("check the configured out_root")

    asyncio.run(scenario())


def test_the_real_history_reader_backs_the_runs_and_dossier_pages(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    root = tmp_path / "out"
    out = root / "stored-run"
    dossier = _write_dossier(out, "paper", markdown="# Stored\n\nStored dossier text.\n")
    _ = (out / "run_log.json").write_text(
        json.dumps(
            {
                "run_id": "stored-run",
                "status": "complete",
                "started_at": "2026-12-09T10:00:00+00:00",
                "papers": [
                    {
                        "paper_id": "paper",
                        "status": "ok",
                        "failure_reason": None,
                        "validation_status": "ok",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    history = DefaultRunHistory(root=root)
    factory = FakeFactory(FakeService(out=out))
    state = UiState()

    async def scenario() -> None:
        async with _user(
            factory=factory,
            state=state,
            build_pages=build_pages,
            history=history,
        ) as user:
            await user.open("/")
            await user.should_see("stored-run")
            await user.should_see("1 paper(s)")
            sessions = state.history()
            assert len(sessions) == 1
            await user.open(f"/runs/{sessions[0].ui_id}")
            await user.should_see("1 paper(s)", retries=40)
            user.find(marker="ui-dossier-button").click()
            await user.should_see("Stored dossier text.", retries=40)
            assert dossier["markdown"].endswith("dossier.md")

    asyncio.run(scenario())


def _reasoning_call(
    *,
    call_id: str = "call-1",
    role: str = "reviewer",
    model: str | None = "stub-model",
    text: str = "Checked the table and the claim.",
    reasoning_tokens: int = 12,
    truncated: bool = False,
) -> dict[str, Any]:
    """Build one reasoning call entry that ``ReasoningArtifact`` accepts."""
    return {
        "call_id": call_id,
        "role": role,
        "provider_id": "stub",
        "model": model,
        "created_at": "2026-12-09T10:00:00+00:00",
        "reasoning": text,
        "reasoning_tokens": reasoning_tokens,
        "truncated": truncated,
    }


def _write_reasoning(
    out: Path,
    paper_id: str | None,
    calls: list[dict[str, Any]],
    *,
    truncated: bool = False,
) -> Path:
    """Write a reasoning artifact under ``.reasoning/`` and return the path."""
    artifact = ReasoningArtifact.model_validate(
        {
            "run_id": out.name,
            "paper_id": paper_id,
            "truncated": truncated,
            "calls": calls,
        }
    )
    if paper_id is None:
        path = out / ".reasoning" / "collection.json"
    else:
        path = out / ".reasoning" / "papers" / f"{paper_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(artifact.model_dump_json(), encoding="utf-8")
    return path


def test_dossier_reasoning_panel_shows_the_captured_call(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "paper",
        [_reasoning_call(role="reviewer", model="stub-model")],
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}/papers/paper")
            await user.should_see("Model reasoning (not evidence)")
            user.find(marker="ui-reasoning").click()
            await user.should_see("reviewer")
            await user.should_see("stub-model")
            await user.should_see("Checked the table and the claim.")

    asyncio.run(scenario())


def test_dossier_reasoning_panel_reports_not_available(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}/papers/paper")
            user.find(marker="ui-reasoning").click()
            await user.should_see("Model reasoning (not evidence)")
            await user.should_see("not available: paper.json was not published")
            await user.should_see("Dossier (Markdown)")
            await user.should_see("Readable.")

    asyncio.run(scenario())


def test_reasoning_text_is_rendered_as_escaped_plain_text(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    script = "<script>alert('x')</script>"
    text = f"Checked `the` table.\n{script}\nInvestigated **not bold**."
    _ = _write_reasoning(out, "paper", [_reasoning_call(text=text)])
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}/papers/paper")
            user.find(marker="ui-reasoning").click()
            await user.should_see(script)
            await user.should_see("Checked `the` table.")
            codes = [
                element for element in user.client.elements.values() if isinstance(element, ui.code)
            ]
            code = next(element for element in codes if script in element.content)
            markdown = code.markdown
            assert isinstance(markdown, ui.markdown)
            rendered = str(markdown._props.get("innerHTML", ""))
            assert "&lt;script&gt;" in rendered
            assert "<script>" not in rendered.lower()
            fenced = code.markdown.content
            assert fenced.lstrip().startswith("```")
            assert script in fenced

    asyncio.run(scenario())


def test_reasoning_panel_reports_both_truncation_notices(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        "paper",
        [
            _reasoning_call(
                text="The reasoning stops here.",
                reasoning_tokens=64000,
                truncated=True,
            )
        ],
        truncated=True,
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}/papers/paper")
            user.find(marker="ui-reasoning").click()
            await user.should_see("The artifact reached its size cap; later reasoning was omitted.")
            await user.should_see("64000 reasoning tokens")
            await user.should_see("reviewer · stub-model · 64000 reasoning tokens · truncated")

    asyncio.run(scenario())


def test_run_page_shows_the_collection_reasoning_panel(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    _ = _write_reasoning(
        out,
        None,
        [
            _reasoning_call(
                role="summarizer",
                model="stub-model",
                text="Collection reasoning text.",
            )
        ],
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Collection summary reasoning (not evidence)")
            user.find(marker="ui-collection-reasoning").click()
            await user.should_see("Collection reasoning text.")

    asyncio.run(scenario())


def test_run_page_collection_reasoning_reports_not_available(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            user.find(marker="ui-collection-reasoning").click()
            await user.should_see("not available: collection.json was not published")

    asyncio.run(scenario())


def test_run_page_streams_the_live_reasoning_panel(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "run"
    out.mkdir()
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.push_progress(
        _progress_event(
            "call-1",
            paper_id="paper-1",
            role="reviewer",
            model="model-a",
            text="First live thought.",
            reasoning_tokens=11,
        )
    )
    session.push_progress(
        _progress_event(
            "call-2",
            paper_id=None,
            role="summarizer",
            model=None,
            text="Collection live thought.",
            reasoning_tokens=7,
            truncated=True,
        )
    )
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Live model reasoning (not evidence)")
            await user.should_see(
                "The model's own narration. It is not evidence and did not decide any verdict."
            )
            await user.should_see("paper-1")
            await user.should_see("Collection summary")
            await user.should_see("reviewer · model-a · 11 tokens")
            await user.should_see("summarizer · 7 tokens · truncated")
            await user.should_see("First live thought.")
            await user.should_see("Collection live thought.")
            await user.should_not_see("Waiting for the first model call…")
            _ = user.find(marker="ui-live-reasoning")
            _ = user.find(marker="ui-live-reasoning-call-0")
            _ = user.find(marker="ui-live-reasoning-call-1")
            codes = _live_codes(user, ui)
            # Chronological order: the first event stays first and is not rebuilt.
            assert len(codes) == 2
            assert "First live thought." in codes[0].content
            assert "Collection live thought." in codes[1].content
            assert "aivony-wrap" in codes[0]._classes

    asyncio.run(scenario())


def test_run_page_appends_only_new_live_events(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "run"
    out.mkdir()
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.push_progress(_progress_event("call-1", text="First live thought."))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("First live thought.")
            first = next(iter(user.find(marker="ui-live-reasoning-call-0").elements))

            session.push_progress(_progress_event("call-2", text="Second live thought."))
            await user.should_see("Second live thought.", retries=40)
            await user.should_see("First live thought.")

            # The first element survived at least one tick: it was appended to,
            # not rebuilt, which is what keeps the browser scroll position.
            survivor = next(iter(user.find(marker="ui-live-reasoning-call-0").elements))
            assert survivor.id == first.id

            # A replayed call id is not appended twice.
            session.push_progress(_progress_event("call-2", text="Replayed thought."))
            await asyncio.sleep(0.9)
            assert len(_live_codes(user, ui)) == 2
            await user.should_not_see("Replayed thought.")

    asyncio.run(scenario())


def test_run_page_stop_button_requests_a_cooperative_cancel(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    out.mkdir()
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Running...")
            assert not session.cancel_requested
            assert not session.cancel_event.is_set()
            user.find(marker="ui-stop-run").click()
            await user.should_see("Stopping after the current model call…")
            assert session.cancel_requested
            assert session.cancel_event.is_set()
            assert all(not element.enabled for element in user.find(marker="ui-stop-run").elements)

    asyncio.run(scenario())


def test_run_page_switches_to_the_final_view_after_the_last_event(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.push_progress(_progress_event("call-1", text="Last live thought."))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Last live thought.")
            session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
            await user.should_see("Open Dossier", retries=40)
            await user.should_not_see("Live model reasoning (not evidence)")
            await user.should_not_see("Last live thought.")

    asyncio.run(scenario())


def test_run_page_waits_for_the_first_model_call(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    out.mkdir()
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Running...")
            await user.should_see("Waiting for the first model call…")
            await user.should_see("Live model reasoning (not evidence)")
            _ = user.find(marker="ui-stop-run")

    asyncio.run(scenario())


def test_finished_run_hides_the_live_panel_and_shows_the_final_view(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    out = tmp_path / "run"
    dossier = _write_dossier(out, "paper")
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.push_progress(_progress_event("call-1", text="Late live thought."))
    session.finish(build_run_view(_result(out, [_paper("paper", dossier_paths=dossier)])))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see("Papers")
            await user.should_see("Open Dossier")
            await user.should_not_see("Live model reasoning (not evidence)")
            await user.should_not_see("Late live thought.")

    asyncio.run(scenario())


def test_live_reasoning_text_is_escaped_plain_text(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    ui, build_pages = ui_api
    out = tmp_path / "run"
    out.mkdir()
    script = "<script>alert('x')</script>"
    text = f"Checked `the` table.\n{script}\nInvestigated **not bold**."
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    session.push_progress(_progress_event("call-1", text=text))
    factory = FakeFactory(FakeService(out=out))

    async def scenario() -> None:
        async with _user(factory=factory, state=state, build_pages=build_pages) as user:
            await user.open(f"/runs/{session.ui_id}")
            await user.should_see(script)
            await user.should_see("Checked `the` table.")
            codes = _live_codes(user, ui)
            code = next(element for element in codes if script in element.content)
            rendered = str(code.markdown._props.get("innerHTML", ""))
            assert "&lt;script&gt;" in rendered
            assert "<script>" not in rendered.lower()

    asyncio.run(scenario())


def test_execute_run_forwards_the_progress_sink(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ui, _build_pages = ui_api
    screens: Any = __import__("aivony.ui.screens", fromlist=["_execute_run"])
    out = tmp_path / "run"
    out.mkdir()
    event = _progress_event("call-1", text="Live wiring thought.")
    service = FakeService(
        out=out,
        result=_result(out, []),
        progress_events=(event,),
    )
    state = UiState()
    session = state.create(
        folder=str(tmp_path / "collection"),
        options=RunOptions(mock=True),
        out_dir=str(out),
    )
    view = RunView(
        run_id="run",
        out_dir=str(out),
        exit_code=0,
        stop_reason=None,
        status="complete",
        errors=(),
        papers=(),
        index=Artifact.unavailable("Collection index"),
        collection_summary=Artifact.unavailable("Collection summary"),
        run_log=Artifact.unavailable("Run log"),
        cost=None,
        vision=None,
        cache_hits=0,
        debug_paths=(),
        collection_reasoning=ReasoningView(
            available=False,
            calls=(),
            truncated=False,
            note="not available",
            path="",
        ),
    )

    def fake_build_run_view(result: RunResult) -> RunView:
        del result
        return view

    monkeypatch.setattr(screens, "build_run_view", fake_build_run_view)

    asyncio.run(
        screens._execute_run(
            session=session,
            service=service,
            folder=str(tmp_path / "collection"),
        )
    )

    assert service.started_with == str(tmp_path / "collection")
    assert service.progress is not None
    assert service.cancel is session.cancel_event
    assert session.view is view
    assert session.status == "complete"
    session.drain_progress()
    assert [item.call.call_id for item in session.live] == ["call-1"]
