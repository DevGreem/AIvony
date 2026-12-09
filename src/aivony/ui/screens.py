"""NiceGUI screens for the local browser UI.

The screens render the view models from :mod:`aivony.ui.state`; they do not
review papers, read SQLite, or call the provider. Dossier Markdown is escaped
before rendering and the raw JSON is shown read-only inside a collapsible
element.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from .state import (
    Artifact,
    ErrorView,
    PaperView,
    RunOptions,
    RunSession,
    RunView,
    UiState,
    build_run_view,
    escape_markdown,
)

# NiceGUI is an optional dependency. Importing it dynamically keeps this module
# analyzable in the core environment (where the import is missing) without
# turning every framework call into a strict-mode unknown-member error. Runtime
# callers get the real module, and `aivony.ui.load_runner` turns a missing
# package into the install hint.
_nicegui: Any = __import__("nicegui")
ui: Any = _nicegui.ui

if TYPE_CHECKING:
    from .state import ReviewServiceLike, ServiceFactory

_STATUS_COLORS: dict[str, str] = {
    "complete": "green",
    "ok": "green",
    "partial": "orange",
    "failed": "red",
    "error": "red",
    "validation_failed": "red",
    "validation_ok": "green",
    "not_run": "grey",
    "running": "blue",
}


def build_pages(*, factory: ServiceFactory, state: UiState) -> None:
    """Register every page on the global NiceGUI app.

    Called once before the server starts. Page functions close over ``factory``
    and ``state``; no page reads the service store.
    """

    @ui.page("/")
    def runs_page() -> None:
        """List the runs started from this UI session."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            ui.label("Runs").classes("text-2xl font-bold")
            ui.label(
                "Runs started from this browser session. The UI does not read the "
                "run database; open a dossier from the run that produced it."
            ).classes("text-sm text-grey-7 whitespace-pre-wrap")
            sessions = state.all()
            if not sessions:
                with ui.card().classes("w-full"):
                    ui.label("No runs in this session yet.").classes("text-lg")
                    ui.label("Start one from the New run page.").classes("text-sm text-grey-7")
                    ui.button("New run", on_click=lambda: ui.navigate.to("/new-run"))
                return
            for session in reversed(sessions):
                _run_row(session)

    @ui.page("/new-run")
    def new_run_page() -> None:
        """Collect the service options and start one run in the background."""
        _header()
        with ui.column().classes("w-full max-w-3xl mx-auto p-4 gap-4"):
            ui.label("New run").classes("text-2xl font-bold")
            ui.label(
                "This form calls the same ReviewService as the CLI. Mock replays "
                "recorded responses; real mode reads the provider keys from the "
                "environment through the service."
            ).classes("text-sm text-grey-7 whitespace-pre-wrap")
            folder = ui.input(
                "Paper folder",
                placeholder="examples/mini_paper",
            ).classes("w-full")
            folder.mark("ui-folder")
            mock = ui.switch(
                "Mock (recorded responses; no API key)",
                value=True,
            )
            mock.mark("ui-mock")
            out = ui.input(
                "Output directory (optional)",
                placeholder="Leave empty for <out_root>/<folder>-<timestamp>-<hex>",
            ).classes("w-full")
            out.mark("ui-out")
            manifest = ui.input(
                "Manifest (optional)",
                placeholder="sources.csv",
            ).classes("w-full")
            manifest.mark("ui-manifest")
            with ui.row().classes("gap-6"):
                debug = ui.switch("Write debug logs", value=False)
                debug.mark("ui-debug")
                allow_in_repo = ui.switch(
                    "Allow output inside the git repository",
                    value=False,
                )
                allow_in_repo.mark("ui-allow-in-repo")
            form_error = ui.label("").classes("text-negative whitespace-pre-wrap")
            form_error.mark("ui-form-error")

            async def start_run() -> None:
                """Resolve the output and hand the blocking work to a thread."""
                form_error.set_text("")
                folder_value = str(folder.value or "").strip()
                if not folder_value:
                    form_error.set_text("Problem: enter a paper folder.")
                    return
                options = RunOptions(
                    mock=bool(mock.value),
                    out=_optional_text(out.value),
                    manifest=_optional_text(manifest.value),
                    debug=bool(debug.value),
                    allow_in_repo=bool(allow_in_repo.value),
                )
                try:
                    service = factory(
                        mock=options.mock,
                        allow_in_repo=options.allow_in_repo,
                        manifest=options.manifest,
                        out=options.out,
                        debug=options.debug,
                    )
                    resolved = await asyncio.to_thread(service.resolve_out, folder_value)
                except Exception as error:  # noqa: BLE001 - the page reports it
                    form_error.set_text(_format_error(ErrorView.from_exception(error)))
                    return
                session = state.create(
                    folder=folder_value,
                    options=options,
                    out_dir=str(resolved),
                )
                _ = asyncio.create_task(
                    _execute_run(session=session, service=service, folder=folder_value),
                    name=f"aivony-run-{session.ui_id}",
                )
                ui.navigate.to(f"/runs/{session.ui_id}")

            ui.button("Start run", on_click=start_run).mark("ui-start-run")

    @ui.page("/runs/{ui_id}")
    def run_page(ui_id: str) -> None:
        """Show running state, then per-paper results and optional artifacts."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            session = state.get(ui_id)
            if session is None:
                _not_found("This run is not part of this UI session.")
                return
            ui.link("← All runs", "/")
            body = ui.column().classes("w-full gap-4")
            _render_run(body, session)
            if session.status == "running":
                timer: Any = None

                def refresh() -> None:
                    """Re-render until the background run publishes its result."""
                    _render_run(body, session)
                    if session.status != "running" and timer is not None:
                        timer.active = False

                timer = ui.timer(0.75, refresh, immediate=False)

    @ui.page("/runs/{ui_id}/papers/{paper_id}")
    def dossier_page(ui_id: str, paper_id: str) -> None:
        """Render one published dossier read-only with escaped Markdown."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            session = state.get(ui_id)
            if session is None or session.view is None:
                _not_found("This run is not part of this UI session or has no result yet.")
                return
            paper = session.view.paper(paper_id)
            if paper is None:
                _not_found(f"No paper '{paper_id}' was returned for this run.")
                return
            ui.link(f"← Back to run {session.view.run_id}", f"/runs/{ui_id}")
            with ui.card().classes("w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label(paper.paper_id).classes("text-2xl font-bold break-all")
                    with ui.row().classes("gap-2"):
                        _status_badge(paper.status)
                        if paper.validation_status != "ok":
                            _status_badge(paper.validation_status)
                if paper.error:
                    ui.label(paper.error).classes("text-negative whitespace-pre-wrap")
                ui.label(
                    "Read-only view: the UI never edits a dossier or writes a finding."
                ).classes("text-xs text-grey-7")
            with ui.card().classes("w-full"):
                ui.label("Dossier (Markdown)").classes("text-lg font-semibold")
                if paper.markdown.available:
                    ui.markdown(
                        escape_markdown(paper.markdown.text or ""),
                        sanitize=True,
                    ).classes("w-full")
                else:
                    ui.label(paper.markdown.note).classes("text-grey-7")
            with ui.expansion("Raw dossier.json (read-only)", icon="data_object").classes("w-full"):
                if paper.json_artifact.available:
                    ui.code(paper.json_artifact.text or "", language="json").classes("w-full")
                else:
                    ui.label(paper.json_artifact.note).classes("text-grey-7")
            _checks_card(paper)
            if paper.validation.available:
                with ui.expansion("Validation report (read-only)", icon="rule").classes("w-full"):
                    ui.label(f"Path: {paper.validation.path}").classes("text-xs break-all")
                    ui.code(paper.validation.text or "", language="json").classes("w-full")


async def _execute_run(
    *,
    session: RunSession,
    service: ReviewServiceLike,
    folder: str,
) -> None:
    """Run the blocking service call in a worker thread and store the result."""
    try:
        result = await asyncio.to_thread(service.start, folder)
        view = await asyncio.to_thread(build_run_view, result)
    except Exception as error:  # noqa: BLE001 - render problem/cause/fix, never crash
        session.fail(ErrorView.from_exception(error))
        return
    session.finish(view)


def _header() -> None:
    """Render the shared header; each page renders its own content column."""
    with ui.header(elevated=True).classes(
        "items-center justify-between bg-primary text-white px-4"
    ):
        with ui.row().classes("items-center gap-4"):
            ui.label("AIvony").classes("text-xl font-bold")
            ui.label("local review console").classes("text-sm opacity-80")
        with ui.row().classes("items-center gap-4"):
            ui.link("Runs", "/").classes("text-white no-underline")
            ui.link("New run", "/new-run").classes("text-white no-underline")


def _run_row(session: RunSession) -> None:
    """Render one run-list row."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-start justify-between"):
            with ui.column().classes("gap-1"):
                ui.label(session.folder or "(unknown folder)").classes(
                    "text-lg font-semibold break-all"
                )
                ui.label(session.out_dir).classes("text-xs text-grey-7 break-all")
            _status_badge(session.status)
        with ui.row().classes("items-center gap-4"):
            ui.label(f"started {session.created_at}").classes("text-xs text-grey-7")
            if session.view is not None:
                ui.label(f"{len(session.view.papers)} paper(s)").classes("text-xs")
            ui.link("Open run", f"/runs/{session.ui_id}")


def _render_run(container: Any, session: RunSession) -> None:
    """Clear and render the current state of one run."""
    container.clear()
    with container:
        with ui.card().classes("w-full"):
            with ui.row().classes("w-full items-start justify-between"):
                with ui.column().classes("gap-1"):
                    ui.label(session.folder or "(unknown folder)").classes(
                        "text-xl font-semibold break-all"
                    )
                    ui.label(f"started {session.created_at}").classes("text-xs text-grey-7")
                _status_badge(session.status)
            ui.label(f"Output: {session.out_dir}").classes("text-xs break-all")
        if session.error is not None:
            _error_card(session.error)
            return
        if session.view is None:
            with ui.card().classes("w-full"):
                with ui.row().classes("items-center gap-3"):
                    ui.spinner()
                    ui.label("Running...")
                ui.label(
                    "The service does not stream per-paper progress yet; the papers "
                    "appear here when start() returns."
                ).classes("text-sm text-grey-7")
            return
        _render_view(session, session.view)


def _render_view(session: RunSession, view: RunView) -> None:
    """Render a completed run: summary, errors, papers, and optional artifacts."""
    with ui.card().classes("w-full"), ui.row().classes("items-center gap-6"):
        ui.label(f"Run {view.run_id}").classes("font-semibold break-all")
        _status_badge(view.status)
        ui.label(f"exit code {view.exit_code}")
        ui.label(f"{len(view.papers)} paper(s)")
    if view.errors:
        with ui.card().classes("w-full border-l-4 border-red"):
            ui.label("Run errors").classes("font-semibold")
            for message in view.errors:
                ui.label(message).classes("whitespace-pre-wrap")
    ui.label("Papers").classes("text-lg font-semibold")
    for paper in view.papers:
        _paper_card(session, paper)
    _optional_artifacts_card(view)


def _paper_card(session: RunSession, paper: PaperView) -> None:
    """Render one paper with its status and dossier links."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(paper.paper_id).classes("text-lg font-semibold break-all")
            with ui.row().classes("gap-2"):
                _status_badge(paper.status)
                if paper.validation_status != "ok":
                    _status_badge(paper.validation_status)
        if paper.error:
            ui.label(paper.error).classes("text-negative whitespace-pre-wrap")
        with ui.row().classes("items-center gap-4"):
            if paper.markdown.available:
                ui.link(
                    "Open dossier",
                    f"/runs/{session.ui_id}/papers/{paper.paper_id}",
                ).mark("ui-dossier-link")
            else:
                ui.label(paper.markdown.note).classes("text-xs text-grey-7")
            if paper.validation.available:
                ui.label(f"validation report: {paper.validation.path}").classes(
                    "text-xs text-orange-8 break-all"
                )
        with ui.row().classes("items-center gap-4"):
            ui.label(f"execution: {paper.checks.status_text}").classes("text-xs")
            ui.label(f"executed checks: {paper.checks.count_text}").classes("text-xs")
        for outcome in paper.checks.outcomes:
            ui.label(outcome).classes("text-xs text-grey-7")
        if paper.json_artifact.available:
            with ui.expansion("Raw dossier.json (read-only)", icon="data_object"):
                ui.code(paper.json_artifact.text or "", language="json").classes("w-full")
        else:
            ui.label(paper.json_artifact.note).classes("text-xs text-grey-7")


def _optional_artifacts_card(view: RunView) -> None:
    """Render optional artifacts as content or an explicit unavailable note."""
    with ui.card().classes("w-full"):
        ui.label("Optional artifacts").classes("text-lg font-semibold")
        ui.label(
            "Features that have not landed in this slice are shown as not available; "
            "the UI does not infer a value."
        ).classes("text-xs text-grey-7 whitespace-pre-wrap")
        _markdown_artifact("Collection index", view.index)
        _markdown_artifact("Collection summary", view.collection_summary)
        ui.label(f"Cost: {view.cost or 'not available'}")
        ui.label(f"Vision: {view.vision or 'not available'}")
        if view.run_log.available:
            with ui.expansion("run_log.json (read-only)", icon="data_object"):
                ui.code(view.run_log.text or "", language="json").classes("w-full")
        else:
            ui.label(view.run_log.note).classes("text-xs text-grey-7")
        if view.debug_paths:
            ui.label("Debug artifacts").classes("font-semibold")
            ui.label("Local paths only; the UI does not embed their content.").classes(
                "text-xs text-grey-7"
            )
            for path in view.debug_paths:
                ui.label(path).classes("text-xs break-all")


def _checks_card(paper: PaperView) -> None:
    """Render the recorded data/code state without inventing a result."""
    with ui.card().classes("w-full"):
        ui.label("Data and code check").classes("text-lg font-semibold")
        ui.label(f"Execution status: {paper.checks.status_text}")
        ui.label(f"Executed checks: {paper.checks.count_text}")
        if paper.checks.count_text == "none recorded":
            ui.label("No executed checks were recorded; this is not a pass or a failure.").classes(
                "text-xs text-grey-7"
            )
        for outcome in paper.checks.outcomes:
            ui.label(outcome).classes("text-xs text-grey-7")


def _markdown_artifact(title: str, artifact: Artifact) -> None:
    """Render an optional Markdown artifact or its unavailable note."""
    ui.label(title).classes("font-semibold")
    if artifact.available:
        ui.markdown(escape_markdown(artifact.text or ""), sanitize=True).classes("w-full")
    else:
        ui.label(artifact.note).classes("text-xs text-grey-7")


def _error_card(error: ErrorView) -> None:
    """Render problem, cause, and fix without a traceback or paper text."""
    with ui.card().classes("w-full border-l-4 border-red"):
        ui.label("Run failed").classes("text-lg font-semibold")
        ui.label(f"Problem: {error.problem}").classes("whitespace-pre-wrap")
        if error.cause:
            ui.label(f"Cause: {error.cause}").classes("whitespace-pre-wrap")
        if error.fix:
            ui.label(f"Fix: {error.fix}").classes("whitespace-pre-wrap")
        if error.exit_code is not None:
            ui.label(f"Exit code: {error.exit_code}").classes("text-xs text-grey-7")


def _status_badge(status: str) -> None:
    """Render a colored status badge."""
    ui.badge(status, color=_STATUS_COLORS.get(status, "grey"))


def _not_found(message: str) -> None:
    """Render a not-found card with a way back to the run list."""
    with ui.card().classes("w-full"):
        ui.label("Not found").classes("text-xl font-semibold")
        ui.label(message).classes("whitespace-pre-wrap")
        ui.link("Back to runs", "/")


def _format_error(error: ErrorView) -> str:
    """Format problem, cause, and fix the same way as the CLI."""
    lines = [f"Problem: {error.problem}"]
    if error.cause:
        lines.append(f"Cause: {error.cause}")
    if error.fix:
        lines.append(f"Fix: {error.fix}")
    return "\n".join(lines)


def _optional_text(value: str | None) -> str | None:
    """Trim a form field and turn an empty value into ``None``."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


__all__ = ["build_pages"]
