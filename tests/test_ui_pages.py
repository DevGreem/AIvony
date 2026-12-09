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
from aivony.ui.state import RunOptions, UiState, build_run_view


class FakeService:
    """A review service double that returns a prepared result or raises."""

    def __init__(
        self,
        *,
        out: Path,
        result: RunResult | None = None,
        error: BaseException | None = None,
    ) -> None:
        self.out: Path = out
        self.result: RunResult | None = result
        self.error: BaseException | None = error
        self.started_with: str | None = None

    def resolve_out(self, folder: str | Path) -> Path:
        """Return the prepared output directory."""
        del folder
        return self.out

    def start(self, folder: str | Path) -> RunResult:
        """Return the prepared result or raise the prepared error."""
        self.started_with = str(folder)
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
    ) -> FakeService:
        self.calls.append(
            {
                "mock": mock,
                "allow_in_repo": allow_in_repo,
                "manifest": manifest,
                "out": out,
                "debug": debug,
            }
        )
        return self.service


class FakePreflightError(Exception):
    """A problem/cause/fix error shaped like the service's PreflightError."""

    problem = "missing API key for role 'reviewer'"
    cause = "environment variable AIVONY_TEST_KEY is not set"
    fix = "export AIVONY_TEST_KEY or run the review with --mock"
    exit_code = 2


@asynccontextmanager
async def _user(
    *,
    factory: Any,
    state: UiState,
    build_pages: Any,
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
            build_pages(factory=factory, state=state)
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
) -> PaperResult:
    """Build one paper result."""
    return PaperResult(
        paper_id=paper_id,
        status=status,
        validation_status=validation_status,
        dossier_paths={} if dossier_paths is None else dossier_paths,
        error=error,
    )


def _result(
    out: Path,
    papers: list[PaperResult],
    *,
    exit_code: int = 0,
    errors: list[str] | None = None,
) -> RunResult:
    """Build one run result."""
    return RunResult(
        run_id=out.name,
        out_dir=str(out),
        papers=papers,
        exit_code=exit_code,
        errors=[] if errors is None else errors,
    )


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
            await user.should_see("Open dossier", retries=80)
            await user.should_see("execution: not available")
            await user.should_see("Cost: not available")
            user.find(marker="ui-dossier-link").click()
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
    assert factory.calls[0]["mock"] is True
    assert (out / "paper" / "dossier.md").read_text(encoding="utf-8") == before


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
            user.find(marker="ui-dossier-link").click()
            await user.should_see("Readable.", retries=40)
            await user.should_see("Good paper")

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
            user.find(marker="ui-dossier-link").click()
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
