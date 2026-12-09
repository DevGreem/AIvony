"""NiceGUI screens for the local browser UI.

The screens render the view models from :mod:`aivony.ui.state`; they do not
review papers, read SQLite, or call the provider. Dossier Markdown is escaped
before rendering and the raw JSON is shown read-only inside a collapsible
element.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .state import (
    Artifact,
    ConfigField,
    ConfigProviderView,
    ConfigRoleView,
    ConfigStore,
    ErrorView,
    PaperView,
    RunOptions,
    RunSession,
    RunView,
    UiState,
    build_config_summary,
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
    from aivony.types import RunHistoryEntry

    from .state import ReviewServiceLike, RunHistory, ServiceFactory

# Quasar and NiceGUI layouts disable selection on several containers. The run
# text must stay selectable, including inside the native desktop window, so the
# rule wins with !important and applies to Markdown descendants too.
_SELECTABLE_CSS = """
.aivony-selectable,
.aivony-selectable * {
  user-select: text !important;
  -webkit-user-select: text !important;
}
"""

# The clipboard API is only available in secure contexts; 127.0.0.1 qualifies,
# but the native WebView can still be older. The legacy textarea path keeps the
# fallback working and returns a result the button can report.
_COPY_SCRIPT = """
(async () => {
  const text = __AIVONY_TEXT__;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return 'copied';
    }
  } catch (error) {
    // Fall through to the legacy path below.
  }
  const area = document.createElement('textarea');
  area.value = text;
  area.setAttribute('readonly', '');
  area.style.position = 'fixed';
  area.style.top = '-1000px';
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand('copy');
  } finally {
    area.remove();
  }
  return ok ? 'copied' : 'failed';
})()
"""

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


def build_pages(
    *,
    factory: ServiceFactory,
    state: UiState,
    config_store: ConfigStore | None = None,
    history: RunHistory | None = None,
) -> None:
    """Register every page on the global NiceGUI app.

    Called once before the server starts. Page functions close over ``factory``
    and ``state``; no page reads the service store. ``config_store`` is the
    injected Settings backend; when it is ``None`` the Settings page renders an
    unavailable state and every other page keeps working. ``history`` lists and
    loads runs published under the output root; when it is ``None`` the UI still
    works with the runs started in this process.
    """
    ui.add_css(_SELECTABLE_CSS, shared=True)

    @ui.page("/")
    def runs_page() -> None:
        """List this session's runs and the runs published under out_root."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            ui.label("Runs").classes("text-2xl font-bold")
            ui.label(
                "Runs started from this browser session, plus the runs already "
                "published under the configured output root. The UI reads only "
                "the published files; it never opens the run database."
            ).classes("text-sm text-grey-7 whitespace-pre-wrap")
            live = [session for session in state.all() if not session.history]
            previous = _register_history(state, history)
            if not live and not previous:
                with ui.card().classes("w-full"):
                    if history is None:
                        ui.label("No runs in this session yet.").classes("text-lg")
                        ui.label("Start one from the New run page.").classes("text-sm text-grey-7")
                    else:
                        ui.label("No runs found.").classes("text-lg")
                        ui.label(
                            "This session has no runs and the output root has no "
                            "published run with a run log or dossier yet."
                        ).classes("text-sm text-grey-7 whitespace-pre-wrap")
                    ui.button("New run", on_click=lambda: ui.navigate.to("/new-run"))
                return
            if live:
                ui.label("Runs in this session").classes("text-lg font-semibold")
                for session in reversed(live):
                    _run_row(session)
            if history is not None:
                ui.label("Previous runs").classes("text-lg font-semibold")
                if not previous:
                    ui.label("No previous runs were found under the output root.").classes(
                        "text-sm text-grey-7"
                    )
                for entry, session in previous:
                    _run_row(session, entry)

    @ui.page("/new-run")
    def new_run_page() -> None:
        """Collect the service options and start one run in the background."""
        _header()
        with ui.column().classes("w-full max-w-3xl mx-auto p-4 gap-4"):
            ui.label("New run").classes("text-2xl font-bold")
            ui.label(
                "This form calls the same ReviewService as the CLI. Mock replays "
                "recorded responses; real mode reads the provider keys from the "
                "environment through the service. The response cache is on by "
                "default; turn it off to force a fresh provider call."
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
            use_cache = ui.switch(
                "Use response cache (reuse a recorded response instead of calling the model)",
                value=True,
            )
            use_cache.mark("ui-use-cache")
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
                    use_cache=bool(use_cache.value),
                )
                try:
                    service = factory(
                        mock=options.mock,
                        allow_in_repo=options.allow_in_repo,
                        manifest=options.manifest,
                        out=options.out,
                        debug=options.debug,
                        no_cache=not options.use_cache,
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
    async def run_page(ui_id: str) -> None:
        """Show running state, then per-paper results and optional artifacts."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            session = state.get(ui_id)
            if session is None:
                _not_found("This run is not part of this UI session.")
                return
            ui.link("← All runs", "/")
            if session.history and session.view is None and session.error is None:
                await _load_history_session(session, history)
            body = ui.column().classes("w-full gap-4")
            _render_run(body, session)
            if not session.history and session.status == "running":
                timer: Any = None

                def refresh() -> None:
                    """Re-render until the background run publishes its result."""
                    _render_run(body, session)
                    if session.status != "running" and timer is not None:
                        timer.active = False

                timer = ui.timer(0.75, refresh, immediate=False)

    @ui.page("/runs/{ui_id}/papers/{paper_id}")
    async def dossier_page(ui_id: str, paper_id: str) -> None:
        """Render one published dossier read-only with escaped Markdown."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            session = state.get(ui_id)
            if session is None:
                _not_found("This run is not part of this UI session.")
                return
            if session.history and session.view is None and session.error is None:
                await _load_history_session(session, history)
            if session.error is not None:
                _error_card(session.error, title="Run not loaded")
                return
            if session.view is None:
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
                    ui.label(paper.error).classes(
                        "text-negative whitespace-pre-wrap aivony-selectable"
                    )
                ui.label(
                    "Read-only view: the UI never edits a dossier or writes a finding."
                ).classes("text-xs text-grey-7")
            with ui.card().classes("w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Dossier (Markdown)").classes("text-lg font-semibold")
                    if paper.markdown.available:
                        _copy_dossier_button(paper)
                if paper.markdown.available:
                    ui.markdown(
                        escape_markdown(paper.markdown.text or ""),
                        sanitize=True,
                    ).classes("w-full aivony-selectable").mark("ui-dossier-markdown")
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

    @ui.page("/settings")
    def settings_page() -> None:
        """Edit, validate, save, import, export, and reset the configuration."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            ui.label("Settings").classes("text-2xl font-bold")
            ui.label(
                "Edit the effective TOML configuration. Provider keys are environment "
                "variables: this screen shows the api_key_env name only, never a value."
            ).classes("text-sm text-grey-7 whitespace-pre-wrap")
            if config_store is None:
                with ui.card().classes("w-full"):
                    ui.label("settings backend not available").classes(
                        "text-lg font-semibold"
                    ).mark("ui-config-unavailable")
                    ui.label(
                        "The server was started without a configuration store. The other "
                        "screens keep working; restart it with the service backend to edit "
                        "the configuration."
                    ).classes("text-sm text-grey-7 whitespace-pre-wrap")
                return
            _settings_body(config_store)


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


def _settings_body(config_store: ConfigStore) -> None:
    """Render the editable configuration document and its safe preview."""
    load_error: ErrorView | None = None
    try:
        initial_text = config_store.load_text()
    except Exception as error:  # noqa: BLE001 - render problem/cause/fix, never crash
        initial_text = ""
        load_error = ErrorView.from_exception(error)

    with ui.card().classes("w-full"):
        ui.label("Configuration file").classes("text-lg font-semibold")
        ui.label(config_store.path()).classes("text-xs break-all").mark("ui-config-path")
        ui.label(
            "Resolved by the CLI: AIVONY_CONFIG, then ~/.aivony/config.toml. The parent "
            "directory is created with mode 0700; the file and backups use 0600."
        ).classes("text-xs text-grey-7 whitespace-pre-wrap")
    if load_error is not None:
        _error_card(load_error, title="Configuration not loaded")

    with ui.card().classes("w-full"):
        ui.label("Document (TOML)").classes("text-lg font-semibold")
        editor = (
            ui.textarea("Configuration", value=initial_text)
            .classes("w-full font-mono")
            .props("rows=20")
        )
        editor.mark("ui-config-editor")
        ui.label(
            "Save validates with the same loader as the CLI. Invalid input changes "
            "nothing; a reset copies the current file to a timestamped backup first."
        ).classes("text-xs text-grey-7 whitespace-pre-wrap")

    with ui.card().classes("w-full"):
        ui.label("Preview (read-only)").classes("text-lg font-semibold")
        ui.label(
            "Values are read from the document above. Missing values are shown as not "
            "set and fall back to the service defaults; the provider key is only the "
            "environment variable name."
        ).classes("text-xs text-grey-7 whitespace-pre-wrap")
        preview = ui.column().classes("w-full gap-1").mark("ui-config-preview")

    status = ui.label("").classes("text-sm whitespace-pre-wrap").mark("ui-config-status")
    error_box = ui.column().classes("w-full").mark("ui-config-error")

    def refresh_preview() -> None:
        """Re-render the summary from the current editor text."""
        _render_config_preview(preview, editor.value or "")

    editor.on_value_change(refresh_preview)

    def clear_messages() -> None:
        """Clear the previous success or error before a new action."""
        status.set_text("")
        error_box.clear()

    def show_error(error: BaseException) -> None:
        """Render problem, cause, and fix without a traceback or a key."""
        error_box.clear()
        with error_box:
            _error_card(ErrorView.from_exception(error), title="Configuration error")

    def save() -> None:
        """Validate and write the editor text through the injected store."""
        clear_messages()
        try:
            config_store.save_text(editor.value or "")
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        refresh_preview()
        status.set_text("saved; the next run uses this configuration")

    def validate() -> None:
        """Validate the text without writing anything."""
        clear_messages()
        try:
            config_store.export_text(editor.value or "")
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        refresh_preview()
        status.set_text("valid")

    def export() -> None:
        """Download the canonical TOML for the current editor text."""
        clear_messages()
        try:
            canonical = config_store.export_text(editor.value or "")
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        ui.download(
            canonical.encode("utf-8"),
            filename="config.toml",
            media_type="text/plain",
        )
        status.set_text("exported; the downloaded document contains no key values")

    def load_example() -> None:
        """Fill the editor with the shipped example without writing it."""
        clear_messages()
        try:
            example = config_store.example_text()
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        editor.set_value(example)
        refresh_preview()
        status.set_text("example loaded into the editor; nothing was written")

    def confirm_reset() -> None:
        """Back up and replace the file after confirmation, then refresh the editor."""
        reset_dialog.close()
        clear_messages()
        try:
            new_text = config_store.reset()
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        editor.set_value(new_text)
        refresh_preview()
        status.set_text(
            "reset; the previous file was backed up as a timestamped sibling and the "
            "example is now active"
        )

    async def import_upload(event: Any) -> None:
        """Validate and save the uploaded TOML, then show it in the editor."""
        clear_messages()
        try:
            text = await event.file.text()
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        try:
            config_store.import_text(text)
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        editor.set_value(text)
        refresh_preview()
        status.set_text("imported; the next run uses this configuration")

    with ui.dialog() as reset_dialog, ui.card():
        ui.label("Reset the configuration?").classes("text-lg font-semibold")
        ui.label(
            "The current file is copied to a timestamped backup next to it "
            "(config.toml.bak-<UTC timestamp>), then the shipped example is restored."
        ).classes("text-sm whitespace-pre-wrap")
        with ui.row().classes("items-center gap-2"):
            ui.button("Cancel", on_click=reset_dialog.close)
            ui.button("Reset configuration", on_click=confirm_reset).mark("ui-config-reset-confirm")

    with ui.row().classes("items-center gap-2 flex-wrap"):
        ui.button("Save", on_click=save).mark("ui-config-save")
        ui.button("Validate", on_click=validate).mark("ui-config-validate")
        ui.button("Export", on_click=export).mark("ui-config-export")
        ui.button("Load example", on_click=load_example).mark("ui-config-example")
        ui.button("Reset", on_click=reset_dialog.open).mark("ui-config-reset")
    ui.upload(
        label="Import a .toml configuration",
        on_upload=import_upload,
        auto_upload=True,
    ).props("accept=.toml").classes("w-full").mark("ui-config-import")

    refresh_preview()


def _render_config_preview(container: Any, text: str) -> None:
    """Render the parsed document, or an explicit unavailable state."""
    container.clear()
    summary = build_config_summary(text)
    with container:
        if summary is None:
            ui.label("preview unavailable: the document is not valid TOML").classes("text-orange-8")
            return
        ui.label("Providers").classes("font-semibold")
        if not summary.providers:
            ui.label("none configured").classes("text-xs text-grey-7")
        for provider in summary.providers:
            _preview_provider(provider)
        ui.label("Roles").classes("font-semibold mt-2")
        if not summary.roles:
            ui.label("none configured").classes("text-xs text-grey-7")
        for role in summary.roles:
            _preview_role(role)
        _preview_fields("Caps", summary.caps)
        _preview_fields("Budget", summary.budget)
        _preview_fields("Roots", summary.roots)
        _preview_fields("Toggles", summary.toggles)


def _preview_provider(provider: ConfigProviderView) -> None:
    """Render one provider without any key value."""
    with ui.card().classes("w-full"):
        ui.label(f"{provider.provider_id} ({provider.tier})").classes("font-semibold break-all")
        ui.label(f"base_url: {provider.base_url}").classes("text-xs break-all")
        ui.label(f"api_key_env: {provider.api_key_env}").classes("text-xs break-all")
        if provider.supports:
            ui.label(f"supports: {', '.join(provider.supports)}").classes("text-xs")
        ui.label(f"max_context: {provider.max_context}").classes("text-xs")
        if provider.max_output_tokens != "not set":
            ui.label(f"max_output_tokens: {provider.max_output_tokens}").classes("text-xs")


def _preview_role(role: ConfigRoleView) -> None:
    """Render one role assignment."""
    model = role.model or "provider default model"
    ui.label(f"{role.role}: {role.provider_id} / {model}").classes("text-sm break-all")


def _preview_fields(title: str, fields: tuple[ConfigField, ...]) -> None:
    """Render one labeled group from the parsed document."""
    ui.label(title).classes("font-semibold mt-2")
    for item in fields:
        ui.label(f"{item.label}: {item.value}").classes("text-sm break-all")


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
            ui.link("Settings", "/settings").classes("text-white no-underline").mark(
                "ui-settings-link"
            )


def _run_row(session: RunSession, entry: RunHistoryEntry | None = None) -> None:
    """Render one run-list row for a live or historical session."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-start justify-between"):
            with ui.column().classes("gap-1"):
                if session.history:
                    run_name = entry.run_id if entry is not None else Path(session.out_dir).name
                    ui.label(run_name).classes("text-lg font-semibold break-all")
                    ui.label("previous run").classes("text-xs text-grey-7")
                else:
                    ui.label(session.folder or "(unknown folder)").classes(
                        "text-lg font-semibold break-all"
                    )
                ui.label(session.out_dir).classes("text-xs text-grey-7 break-all")
            _status_badge(session.status)
        with ui.row().classes("items-center gap-4"):
            ui.label(f"started {session.created_at}").classes("text-xs text-grey-7")
            paper_count = entry.paper_count if entry is not None else None
            if paper_count is None and session.view is not None:
                paper_count = len(session.view.papers)
            if paper_count is not None:
                ui.label(f"{paper_count} paper(s)").classes("text-xs")
            ui.link("Open run", f"/runs/{session.ui_id}")


def _register_history(
    state: UiState,
    history: RunHistory | None,
) -> list[tuple[RunHistoryEntry, RunSession]]:
    """Register the published runs that are not already known, in list order."""
    if history is None:
        return []
    try:
        entries = history.list_runs()
    except Exception:  # noqa: BLE001 - an unreadable root must not break the page
        return []
    registered: list[tuple[RunHistoryEntry, RunSession]] = []
    seen: set[str] = set()
    for entry in entries:
        key = _out_dir_key(entry.out_dir)
        if key in seen:
            continue
        seen.add(key)
        session = state.register_history(entry)
        if session.history:
            registered.append((entry, session))
    return registered


def _out_dir_key(path: str) -> str:
    """Normalize an output directory the same way ``UiState`` does."""
    try:
        return str(Path(path).expanduser().resolve(strict=False))
    except (OSError, RuntimeError):
        return path


async def _load_history_session(session: RunSession, history: RunHistory | None) -> None:
    """Load a published run in a worker thread and attach its view."""
    if history is None:
        session.fail(
            ErrorView(
                problem="the run history backend is not available",
                cause="the server was started without the published-run reader",
                fix="restart the UI with the service backend to open previous runs",
                exit_code=None,
            )
        )
        return
    try:
        result = await asyncio.to_thread(history.load_run, session.out_dir)
        if result is None:
            session.fail(
                ErrorView(
                    problem=f"the published run at '{session.out_dir}' could not be loaded",
                    cause=(
                        "the directory is missing, outside the output root, or has no "
                        "run log or dossier"
                    ),
                    fix="start a new run or check the configured out_root",
                    exit_code=None,
                )
            )
            return
        view = await asyncio.to_thread(build_run_view, result)
    except Exception as error:  # noqa: BLE001 - render problem/cause/fix, never crash
        session.fail(ErrorView.from_exception(error))
        return
    session.finish(view)


def _copy_dossier_button(paper: PaperView) -> None:
    """Render a Copy dossier button with copied/error feedback."""
    status = ui.label("").classes("text-xs text-grey-7").mark("ui-copy-status")

    async def copy_dossier() -> None:
        """Write the full Markdown to the clipboard and report the result."""
        text = paper.markdown.text or ""
        script = _COPY_SCRIPT.replace("__AIVONY_TEXT__", json.dumps(text))
        try:
            result = await ui.run_javascript(script, timeout=5.0)
        except Exception as error:  # noqa: BLE001 - the fallback reports the failure
            status.set_text(f"copy failed: {type(error).__name__}")
            return
        if result == "copied":
            status.set_text("copied")
        else:
            status.set_text("copy failed: the clipboard is not available")

    ui.button("Copy dossier", on_click=copy_dossier).mark("ui-copy-dossier")


def _render_run(container: Any, session: RunSession) -> None:
    """Clear and render the current state of one run."""
    container.clear()
    with container:
        with ui.card().classes("w-full"):
            with ui.row().classes("w-full items-start justify-between"):
                with ui.column().classes("gap-1"):
                    if session.history:
                        title = Path(session.out_dir).name or "(unknown run)"
                    else:
                        title = session.folder or "(unknown folder)"
                    ui.label(title).classes("text-xl font-semibold break-all")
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
    with ui.card().classes("w-full"):
        with ui.row().classes("items-center gap-6"):
            ui.label(f"Run {view.run_id}").classes("font-semibold break-all")
            _status_badge(view.status)
            ui.label(f"exit code {view.exit_code}")
            ui.label(f"{len(view.papers)} paper(s)")
        _render_cache_hits(session, view)
    if view.errors:
        with ui.card().classes("w-full border-l-4 border-red"):
            ui.label("Run errors").classes("font-semibold")
            for message in view.errors:
                ui.label(message).classes("whitespace-pre-wrap")
    ui.label("Papers").classes("text-lg font-semibold")
    for paper in view.papers:
        _paper_card(session, paper)
    _optional_artifacts_card(view)


def _render_cache_hits(session: RunSession, view: RunView) -> None:
    """Show cache hits and never invent a count for a previous run.

    A live run carries the exact ``cache_hits`` recorded by the service. A
    history run is rebuilt from published files that do not record the count,
    so it stays explicitly unknown instead of being reported as zero.
    """
    if session.history:
        hits = "cache hits: unknown (previous run)"
    elif view.cache_hits:
        hits = f"cache hits: {view.cache_hits}"
    else:
        hits = "no cache hits"
    ui.label(hits).classes("text-sm").mark("ui-cache-hits")
    ui.label(
        "A cache hit replays a recorded response: no model call and no tokens are spent."
    ).classes("text-xs text-grey-7")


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
            ui.label(paper.error).classes("text-negative whitespace-pre-wrap aivony-selectable")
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
        ui.markdown(escape_markdown(artifact.text or ""), sanitize=True).classes(
            "w-full aivony-selectable"
        )
    else:
        ui.label(artifact.note).classes("text-xs text-grey-7")


def _error_card(error: ErrorView, *, title: str = "Run failed") -> None:
    """Render problem, cause, and fix without a traceback or paper text."""
    with ui.card().classes("w-full border-l-4 border-red"):
        ui.label(title).classes("text-lg font-semibold")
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
