"""NiceGUI screens for the local browser UI.

The screens render the view models from :mod:`aivony.ui.state`; they do not
review papers, read SQLite, or call the provider. Dossier Markdown is escaped
before rendering and the raw JSON is shown read-only inside a collapsible
element.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from .state import (
    STOPPED_BY_USER,
    Artifact,
    ConfigStore,
    ErrorView,
    ExecutionEntryView,
    PaperView,
    ReasoningView,
    RunOptions,
    RunSession,
    RunView,
    UiState,
    build_run_view,
    escape_markdown,
    format_elapsed_ms,
    run_display_name,
    vision_configuration_problem,
)

# NiceGUI is an optional dependency. Importing it dynamically keeps this module
# analyzable in the core environment (where the import is missing) without
# turning every framework call into a strict-mode unknown-member error. Runtime
# callers get the real module, and `aivony.ui.load_runner` turns a missing
# package into the install hint.
_nicegui: Any = __import__("nicegui")
ui: Any = _nicegui.ui

if TYPE_CHECKING:
    from aivony.types import ReasoningProgress, RunHistoryEntry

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
.aivony-scroll {
  overflow-x: auto;
  max-width: 100%;
}
.aivony-scroll table {
  display: block;
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  -webkit-overflow-scrolling: touch;
  overscroll-behavior-x: contain;
  scrollbar-width: thin;
}
.aivony-scroll h1,
.aivony-scroll h2,
.aivony-scroll h3,
.aivony-scroll h4,
.aivony-scroll h5,
.aivony-scroll h6,
.aivony-scroll p,
.aivony-scroll li {
  overflow-wrap: break-word;
  overflow-wrap: anywhere;
}
.aivony-wrap,
.aivony-wrap pre,
.aivony-wrap code {
  white-space: pre-wrap !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  max-width: 100% !important;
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
    "stopped": "orange",
    "too_long": "orange",
    "failed": "red",
    "error": "red",
    "validation_failed": "red",
    "validation_ok": "green",
    "not_run": "grey",
    "running": "blue",
}

# Form defaults mirror the documented AppConfig/Caps defaults. They are only
# used to prefill a missing value; a saved document always carries the value.
# Every cap stays editable: they are upper bounds, so the pipeline may use fewer.
_CAP_FIELDS: tuple[tuple[str, int], ...] = (
    ("claims_per_paper", 12),
    ("vision_calls_per_paper", 3),
    ("reviewer_tool_calls", 4),
    ("inspector_tool_calls", 12),
    ("data_checks_per_paper", 2),
    ("preview_rows", 5),
    ("preview_chars", 2000),
)
_CAPS_NOTE = "These are maximums; the pipeline may use fewer."
_BUDGET_FIELDS: tuple[tuple[str, str], ...] = (
    ("max_requests", "Max requests"),
    ("budget_usd", "Budget (USD)"),
    ("deadline_seconds", "Deadline (seconds)"),
)
_REQUIRED_ROLES: tuple[str, ...] = ("classifier", "extractor", "reviewer")
_OPTIONAL_ROLES: tuple[str, ...] = ("summarizer", "inspector", "vision")
_ROLE_NAMES: tuple[str, ...] = (*_REQUIRED_ROLES, *_OPTIONAL_ROLES)
_OPTIONAL_ROLE_NOTES: dict[str, str] = {
    "summarizer": "collection summary prose; deterministic prose is used when absent",
    "inspector": "tool loop with --allow-exec; requires a provider with supports_tools",
    "vision": "figure transcription with --vision; requires a provider with supports_vision",
}
# The browser offers only the two non-interactive policies; ``ask`` belongs to
# the CLI, where a terminal can actually answer the prompt.
_TOO_LONG_OPTIONS: dict[str, str] = {
    "stop": "Stop (default)",
    "summarize": "Deterministic summary",
}
_PROVIDER_TIERS: tuple[str, ...] = ("free", "paid")
# The wire format selected per provider. ``openai`` is the documented default
# and keeps every existing configuration unchanged.
_PROVIDER_API_FORMATS: tuple[str, ...] = ("openai", "anthropic")
_ANTHROPIC_FORMAT_NOTE = (
    "Anthropic-compatible endpoints use POST {base_url}/messages with x-api-key. "
    "Tools and strict json_schema are not supported; vision requires supports_vision."
)
_RUN_NAME_MAX_CHARS = 80
# ``(long key written to TOML, short alias read from older files, label, marker)``
_PROVIDER_LIMIT_FIELDS: tuple[tuple[str, str, str, str], ...] = (
    ("requests_per_minute", "rpm", "Requests per minute", "rpm"),
    ("tokens_per_minute", "tpm", "Tokens per minute", "tpm"),
    ("requests_per_day", "rpd", "Requests per day", "rpd"),
)
_DEFAULT_MAX_CONTEXT = 128000
_DEFAULT_THRESHOLD = 0.9

# The live panel appends events without rebuilding, but one event's text is
# still capped so a single long narration cannot freeze the running page.
LIVE_DISPLAY_CHARS = 20_000


class _ConfigFormError(Exception):
    """A form-level validation error rendered with problem, cause, and fix."""

    problem: str
    cause: str
    fix: str
    exit_code: int | None = None

    def __init__(self, problem: str, *, cause: str, fix: str) -> None:
        super().__init__(problem)
        self.problem = problem
        self.cause = cause
        self.fix = fix


@dataclass(slots=True)
class _ProviderCard:
    """The widgets of one editable provider card."""

    index: int
    container: Any
    provider_id: Any
    base_url: Any
    api_key_env: Any
    tier: Any
    max_context: Any
    max_output_tokens: Any
    supports_json: Any
    supports_json_schema: Any
    supports_vision: Any
    supports_tools: Any
    api_format: Any
    limits: dict[str, Any]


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
                "environment through the service. The response cache is off by "
                "default so a normal run calls the model; turn it on to reuse a "
                "recorded response."
            ).classes("text-sm text-grey-7 whitespace-pre-wrap")
            folder = ui.input(
                "Paper folder",
                placeholder="examples/mini_paper",
            ).classes("w-full")
            folder.mark("ui-folder")
            run_name = (
                ui.input(
                    "Run name (optional)",
                    placeholder="baseline no vision",
                )
                .props(f"maxlength={_RUN_NAME_MAX_CHARS}")
                .classes("w-full")
                .mark("ui-run-name")
            )
            ui.label(
                "A label for this run, stored with the results. It never changes the "
                "run ID or the output directory; leave it empty to show the run ID."
            ).classes("text-xs text-grey-7 whitespace-pre-wrap")
            mock = ui.switch(
                "Mock (recorded responses; no API key)",
                value=False,
            )
            mock.mark("ui-mock")
            use_cache = ui.switch(
                "Use response cache (reuse a recorded response instead of calling the model)",
                value=False,
            )
            use_cache.mark("ui-use-cache")
            with ui.column().classes("w-full gap-1"):
                allow_execution = ui.switch(
                    "Allow code execution (sandbox; process tier is not a security boundary)",
                    value=False,
                )
                allow_execution.mark("ui-allow-execution")
                ui.label(
                    "Warning: enabling code execution runs extracted commands inside the "
                    "sandbox. The process isolation tier is not a security boundary; leave "
                    "it off unless the sandbox is configured for the paper."
                ).classes("text-xs text-orange-8 whitespace-pre-wrap")
            with ui.column().classes("w-full gap-1"):
                vision = ui.switch(
                    "Enable vision (requires a vision-capable provider)",
                    value=False,
                )
                vision.mark("ui-vision-enabled")
                vision_warning = (
                    ui.label("")
                    .classes("text-xs text-orange-8 whitespace-pre-wrap")
                    .mark("ui-vision-warning")
                )
                ui.label(
                    "The check reads the saved configuration; the real preflight "
                    "still decides before an image is sent."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")

                def update_vision_warning() -> None:
                    """Warn immediately when vision is on without a usable role."""
                    if not bool(vision.value):
                        vision_warning.set_text("")
                        return
                    vision_warning.set_text(_vision_warning_text(config_store))

                vision.on_value_change(update_vision_warning)
            resolve = ui.switch(
                "Resolve cited resources (network; allowlisted)",
                value=False,
            )
            resolve.mark("ui-resolve-enabled")
            too_long_policy = (
                ui.select(
                    _TOO_LONG_OPTIONS,
                    label="If a paper exceeds the model context",
                    value="stop",
                )
                .classes("w-full")
                .mark("ui-too-long-policy")
            )
            ui.label(
                "Stop (the default) publishes the too-long record and exits 3. "
                "Deterministic summary uses the no-model fallback. The browser never "
                "uses the CLI's interactive ask prompt."
            ).classes("text-xs text-grey-7 whitespace-pre-wrap")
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
                name_value = _optional_text(run_name.value)
                if name_value is not None and (
                    len(name_value) > _RUN_NAME_MAX_CHARS
                    or any(ord(character) < 32 for character in name_value)
                ):
                    form_error.set_text(
                        "Problem: the run name must be one line of at most "
                        f"{_RUN_NAME_MAX_CHARS} characters without control characters."
                    )
                    return
                options = RunOptions(
                    mock=bool(mock.value),
                    out=_optional_text(out.value),
                    manifest=_optional_text(manifest.value),
                    debug=bool(debug.value),
                    allow_in_repo=bool(allow_in_repo.value),
                    use_cache=bool(use_cache.value),
                    execution_consent=("allowed" if bool(allow_execution.value) else "disabled"),
                    vision_enabled=bool(vision.value),
                    resolve_enabled=bool(resolve.value),
                    too_long_policy=_ui_too_long_policy(too_long_policy.value),
                    name=name_value,
                )
                try:
                    service = factory(
                        mock=options.mock,
                        allow_in_repo=options.allow_in_repo,
                        manifest=options.manifest,
                        out=options.out,
                        debug=options.debug,
                        name=options.name,
                        no_cache=not options.use_cache,
                        execution_consent=options.execution_consent,
                        vision_enabled=options.vision_enabled,
                        resolve_enabled=options.resolve_enabled,
                        too_long_policy=options.too_long_policy,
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
        """Show running state, then per-paper results and optional artifacts.

        The page is built once: the timer appends only new live events to the
        existing panel instead of clearing the body, so the browser keeps its
        scroll position. The body is rebuilt only when the run ends, and the
        timer stops right after.
        """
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
            with body:
                _run_summary_card(session)
                if session.error is not None:
                    _error_card(session.error)
                    return
                if session.view is not None:
                    _render_view(session, session.view)
                    return
                with ui.card().classes("w-full"):
                    with ui.row().classes("items-center gap-3"):
                        ui.spinner()
                        ui.label("Running...")
                    stop_label = ui.label("").classes("text-sm text-grey-7")

                    def request_stop() -> None:
                        """Ask the worker to stop at the next safe point."""
                        session.request_cancel()
                        stop_button.disable()
                        stop_label.set_text("Stopping after the current model call…")

                    stop_button = ui.button("Stop run", on_click=request_stop)
                    stop_button.mark("ui-stop-run")
                with ui.card().classes("w-full"):
                    ui.label("Live model reasoning (not evidence)").classes("text-lg font-semibold")
                    ui.label(
                        "The model's own narration. It is not evidence and did not decide "
                        "any verdict."
                    ).classes("text-xs text-grey-7")
                    live_container = (
                        ui.column()
                        .classes("w-full max-h-96 overflow-y-auto gap-2")
                        .mark("ui-live-reasoning")
                    )
                    with live_container:
                        placeholder = ui.label("Waiting for the first model call…").classes(
                            "text-sm text-grey-7"
                        )
            if session.history:
                return

            rendered: set[str] = set()
            rendered_count = 0
            placeholder_visible = True

            def append_live_events() -> None:
                """Append only the events this page has not rendered yet."""
                nonlocal rendered_count, placeholder_visible
                for event in session.live:
                    call_id = event.call.call_id
                    if call_id in rendered:
                        continue
                    rendered.add(call_id)
                    with live_container:
                        _render_live_event(event, rendered_count)
                    rendered_count += 1
                if rendered and placeholder_visible:
                    placeholder.set_visibility(False)
                    placeholder_visible = False

            def sync_stop_controls() -> None:
                """Reflect a stop requested here or by another browser tab."""
                if not session.cancel_requested:
                    return
                stop_button.disable()
                stop_label.set_text("Stopping after the current model call…")

            session.drain_progress()
            append_live_events()
            sync_stop_controls()

            timer: Any = None

            def refresh() -> None:
                """Append new events, then switch to the final view exactly once."""
                session.drain_progress()
                sync_stop_controls()
                if session.error is not None or session.view is not None:
                    _render_run_final(body, session)
                    if timer is not None:
                        timer.active = False
                    return
                append_live_events()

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
                        "text-negative whitespace-pre-wrap aivony-selectable aivony-wrap"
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
                    ).classes("w-full aivony-selectable aivony-scroll").mark("ui-dossier-markdown")
                else:
                    ui.label(paper.markdown.note).classes("text-grey-7 aivony-wrap")
            with ui.expansion("Raw dossier.json (read-only)", icon="data_object").classes("w-full"):
                if paper.json_artifact.available:
                    ui.code(paper.json_artifact.text or "", language="json").classes("w-full")
                else:
                    ui.label(paper.json_artifact.note).classes("text-grey-7 aivony-wrap")
            _reasoning_card(paper.reasoning, title="Model reasoning", marker="ui-reasoning")
            _checks_card(paper)
            if paper.validation.available:
                with ui.expansion("Validation report (read-only)", icon="rule").classes("w-full"):
                    ui.label(f"Path: {paper.validation.path}").classes("text-xs aivony-wrap")
                    ui.code(paper.validation.text or "", language="json").classes("w-full")

    @ui.page("/settings")
    def settings_page() -> None:
        """Edit, validate, save, import, export, and reset the configuration."""
        _header()
        with ui.column().classes("w-full max-w-5xl mx-auto p-4 gap-4"):
            ui.label("Settings").classes("text-2xl font-bold")
            ui.label(
                "Edit the effective configuration with a structured form, or switch to the "
                "advanced TOML view for fields the form does not expose. Provider keys are "
                "environment variables: this screen shows the api_key_env name only, never a "
                "value."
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
        result = await asyncio.to_thread(
            service.start,
            folder,
            progress=session.push_progress,
            cancel=session.cancel_event,
        )
        view = await asyncio.to_thread(build_run_view, result)
    except Exception as error:  # noqa: BLE001 - render problem/cause/fix, never crash
        session.fail(ErrorView.from_exception(error))
        return
    session.finish(view)


def _document_table(document: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Copy one nested table from a parsed document."""
    raw = document.get(key)
    if not isinstance(raw, dict):
        return {}
    return dict(cast(dict[str, Any], raw))


def _document_providers(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Copy the provider entries that the form can render."""
    raw = document.get("providers")
    if not isinstance(raw, list):
        return []
    providers: list[dict[str, Any]] = []
    for item in cast(list[object], raw):
        if isinstance(item, dict):
            providers.append(dict(cast(dict[str, Any], item)))
    return providers


def _document_text(document: Mapping[str, Any], key: str) -> str:
    """Read an optional string field, returning an empty string when absent."""
    value = document.get(key)
    return value if isinstance(value, str) else ""


def _document_bool(document: Mapping[str, Any], key: str, *, default: bool) -> bool:
    """Read a boolean field, falling back to the documented default."""
    value = document.get(key)
    return value if isinstance(value, bool) else default


def _document_int(document: Mapping[str, Any], key: str, *, default: int) -> int:
    """Read an integer field, falling back to the documented default."""
    value = document.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return default


def _document_float(document: Mapping[str, Any], key: str, *, default: float) -> float:
    """Read a numeric field, falling back to the documented default."""
    value = document.get(key)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _provider_optional_int(provider: Mapping[str, Any], *keys: str) -> int | None:
    """Read the first integer value among the accepted provider limit keys."""
    for key in keys:
        value = provider.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def _widget_text(widget: Any) -> str:
    """Read and trim the current value of a text widget."""
    value = getattr(widget, "value", None)
    return value.strip() if isinstance(value, str) else ""


def _widget_number(widget: Any) -> float | None:
    """Read the current value of a number widget."""
    value = getattr(widget, "value", None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _widget_bool(widget: Any) -> bool:
    """Read the current value of a switch."""
    return bool(getattr(widget, "value", False))


def _whole_number(
    widget: Any,
    *,
    field: str,
    default: int,
    minimum: int | None,
) -> int:
    """Convert a number widget to an integer or raise a form error."""
    number = _widget_number(widget)
    if number is None:
        return default
    if number != int(number):
        raise _ConfigFormError(
            f"{field} must be a whole number",
            cause=f"the form contains the fractional value {number}",
            fix=f"enter an integer for {field}",
        )
    value = int(number)
    if minimum is not None and value < minimum:
        raise _ConfigFormError(
            f"{field} must be at least {minimum}",
            cause=f"the value is {value}",
            fix=f"enter {minimum} or more for {field}",
        )
    return value


def _optional_whole_number(widget: Any, *, field: str, minimum: int | None) -> int | None:
    """Convert an optional number widget to an integer or ``None``."""
    if _widget_number(widget) is None:
        return None
    return _whole_number(widget, field=field, default=0, minimum=minimum)


def _optional_float(widget: Any, *, field: str) -> float | None:
    """Convert an optional number widget to a non-negative float or ``None``."""
    number = _widget_number(widget)
    if number is None:
        return None
    if number < 0.0:
        raise _ConfigFormError(
            f"{field} must not be negative",
            cause=f"the form contains {number}",
            fix=f"enter zero or a positive number for {field}",
        )
    return number


def _threshold_value(widget: Any) -> float:
    """Read the too-long threshold and keep it in its allowed interval."""
    number = _widget_number(widget)
    if number is None:
        return _DEFAULT_THRESHOLD
    if not 0.0 < number <= 1.0:
        raise _ConfigFormError(
            "too_long_threshold must be greater than 0 and at most 1",
            cause=f"the form contains {number}",
            fix="enter a fraction such as 0.9 for 90% of the provider context",
        )
    return number


def _provider_options(provider_ids: list[str], current: str) -> list[str]:
    """Build select options while keeping a value that is no longer listed."""
    options = [provider_id for provider_id in provider_ids if provider_id]
    if current and current not in options:
        options.append(current)
    return list(dict.fromkeys(options))


def _settings_body(config_store: ConfigStore) -> None:
    """Render the structured configuration form and the advanced TOML view."""
    load_error: ErrorView | None = None
    try:
        document = config_store.load_document()
    except Exception as error:  # noqa: BLE001 - render problem/cause/fix, never crash
        document = {}
        load_error = ErrorView.from_exception(error)
    try:
        initial_text = config_store.load_text()
    except Exception as error:  # noqa: BLE001 - render problem/cause/fix, never crash
        initial_text = ""
        if load_error is None:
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

    provider_cards: list[_ProviderCard] = []
    widgets: dict[str, Any] = {}
    has_resolve_enabled = "resolve_enabled" in document

    with ui.tabs() as tabs:
        form_tab = ui.tab("Form").mark("ui-config-tab-form")
        advanced_tab = ui.tab("Advanced TOML").mark("ui-config-tab-advanced")
    panels = ui.tab_panels(tabs, value=form_tab).classes("w-full")
    with panels:
        with ui.tab_panel(form_tab):
            with ui.card().classes("w-full"):
                ui.label("Live validation").classes("text-lg font-semibold")
                live_status = (
                    ui.label("")
                    .classes("text-sm whitespace-pre-wrap")
                    .mark("ui-config-live-status")
                )
                live_issues = ui.column().classes("w-full gap-1").mark("ui-config-live-issues")
                ui.label(
                    "Checks the current form with the same loader and validator as the "
                    "CLI. Warnings never block editing; Save refuses an invalid document."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")
            timer_holder = ui.column().classes("hidden")
            form_holder = ui.column().classes("w-full gap-4")
        with ui.tab_panel(advanced_tab), ui.card().classes("w-full"):
            ui.label("Document (TOML)").classes("text-lg font-semibold")
            editor = (
                ui.textarea("Configuration", value=initial_text)
                .classes("w-full font-mono")
                .props("rows=20")
            )
            editor.mark("ui-config-editor")
            ui.label(
                "Advanced view over the same document. Save validates with the same "
                "loader as the CLI; invalid input changes nothing. Switch back to Form "
                "to see a saved document as structured fields."
            ).classes("text-xs text-grey-7 whitespace-pre-wrap")

    def active_view() -> str:
        """Return which tab the toolbar acts on."""
        value = tabs.value
        if value is advanced_tab:
            return "advanced"
        if isinstance(value, str) and value == "Advanced TOML":
            return "advanced"
        return "form"

    role_warnings: dict[str, Any] = {}
    role_values: dict[str, str] = {}
    live_pending: dict[str, bool] = {"pending": False}
    live_timer: Any = None
    refresh_state: dict[str, bool] = {"active": False}

    def current_provider_ids() -> list[str]:
        """Return the provider ids currently typed in the form, in card order."""
        ids = [_widget_text(card.provider_id) for card in provider_cards]
        return list(dict.fromkeys(provider_id for provider_id in ids if provider_id))

    def role_provider_id(role: str) -> str:
        """Return the role value, including one the select had to drop from its options."""
        return _widget_text(widgets[f"role_provider_{role}"]) or role_values.get(role, "")

    def refresh_role_warnings() -> None:
        """Flag every role whose provider is no longer in the form, without deleting it."""
        known = set(current_provider_ids())
        for role, warning in role_warnings.items():
            provider_id = role_provider_id(role)
            if provider_id and provider_id not in known:
                warning.set_text(f"provider '{provider_id}' no longer exists; choose another")
                warning.set_visibility(True)
            else:
                warning.set_text("")
                warning.set_visibility(False)

    def refresh_provider_choices() -> None:
        """Apply the live provider ids to every combobox, keeping stale role values."""
        ids = current_provider_ids()
        default_widget = widgets["default_provider"]
        default_widget.set_options(_provider_options(ids, _widget_text(default_widget)))
        refresh_state["active"] = True
        try:
            for role in _ROLE_NAMES:
                # NiceGUI clears a value that is no longer an option, so the role's
                # intended provider is kept in ``role_values`` until the user picks
                # another one; the warning row and live validation report it.
                widgets[f"role_provider_{role}"].set_options(ids)
        finally:
            refresh_state["active"] = False
        refresh_role_warnings()

    def cancel_live_validation() -> None:
        """Drop a pending check without deleting the shared timer.

        NiceGUI removes a one-shot timer element by itself after it runs, so
        calling ``delete()`` on a stored reference raises ``ValueError``. The
        page keeps one recurring timer for its whole lifetime and only toggles
        its active flag and pending marker.
        """
        live_pending["pending"] = False
        if live_timer is not None:
            live_timer.deactivate()

    def run_live_validation() -> None:
        """Validate the current form through the injected store, without writing."""
        live_pending["pending"] = False
        if live_timer is not None:
            live_timer.deactivate()
        live_issues.clear()
        try:
            problems = config_store.validate_document(collect_document())
        except _ConfigFormError as error:
            problems = [error.problem]
        except Exception as error:  # noqa: BLE001 - the live panel reports it
            problems = [ErrorView.from_exception(error).problem]
        if not problems:
            live_status.set_text("The current form is valid.")
            live_status.classes(remove="text-negative", add="text-positive")
            return
        live_status.set_text("Fix these before saving:")
        live_status.classes(remove="text-positive", add="text-negative")
        with live_issues:
            for problem in problems:
                ui.label(problem).classes("text-sm text-negative whitespace-pre-wrap")

    def on_live_tick() -> None:
        """Run one scheduled validation, or idle until the next edit."""
        if live_pending["pending"]:
            run_live_validation()
        elif live_timer is not None:
            live_timer.deactivate()

    def schedule_live_validation() -> None:
        """Mark the form dirty and let the shared timer validate after a pause."""
        live_pending["pending"] = True
        if live_timer is not None:
            # Reactivate the persistent timer; never create or delete one per
            # keystroke, because NiceGUI manages timer element lifetimes.
            live_timer.deactivate()
            live_timer.activate()

    def on_provider_change() -> None:
        """Refresh the dependent role options before scheduling the live check."""
        refresh_provider_choices()
        schedule_live_validation()

    def on_role_change(role: str) -> None:
        """Update the per-role warning and schedule the live check."""
        if not refresh_state["active"]:
            role_values[role] = _widget_text(widgets[f"role_provider_{role}"])
        refresh_role_warnings()
        schedule_live_validation()

    def render_form() -> None:
        """Rebuild the form from the current document mapping."""
        nonlocal provider_cards, widgets
        cancel_live_validation()
        role_warnings.clear()
        role_values.clear()
        form_holder.clear()
        provider_cards = []
        widgets = {}
        provider_ids = [
            provider_id
            for provider in _document_providers(document)
            if (provider_id := _document_text(provider, "id"))
        ]

        def add_provider() -> None:
            """Append a blank provider card without touching the file."""
            _add_provider_card(
                providers_container,
                {},
                provider_cards,
                on_change=on_provider_change,
                on_edit=schedule_live_validation,
            )

        def add_role_rows(roles: tuple[str, ...]) -> None:
            """Render one role row per name, including its live provider warning."""
            roles_table = _document_table(document, "roles")
            for role in roles:
                raw_role = roles_table.get(role)
                role_table = cast(dict[str, Any], raw_role) if isinstance(raw_role, dict) else {}
                current_provider = _document_text(role_table, "provider_id")
                current_model = _document_text(role_table, "model")
                role_values[role] = current_provider
                with ui.row().classes("w-full items-center gap-3 flex-wrap"):
                    ui.label(role).classes("w-24 font-medium")
                    role_select = (
                        ui.select(
                            _provider_options(provider_ids, current_provider),
                            label="provider",
                            value=current_provider or None,
                            clearable=True,
                            with_input=True,
                            new_value_mode="add-unique",
                        )
                        .classes("min-w-48")
                        .mark(f"ui-config-role-provider-{role}")
                    )
                    widgets[f"role_provider_{role}"] = role_select
                    widgets[f"role_model_{role}"] = (
                        ui.input("model", value=current_model)
                        .classes("min-w-48")
                        .mark(f"ui-config-role-model-{role}")
                    )
                    role_warnings[role] = (
                        ui.label("")
                        .classes("text-xs text-negative whitespace-pre-wrap")
                        .mark(f"ui-config-role-warning-{role}")
                    )
                role_select.on_value_change(partial(on_role_change, role))
                if role in _OPTIONAL_ROLE_NOTES:
                    ui.label(_OPTIONAL_ROLE_NOTES[role]).classes(
                        "text-xs text-grey-7 whitespace-pre-wrap"
                    )

        with form_holder:
            with ui.card().classes("w-full"):
                ui.label("Root").classes("text-lg font-semibold")
                ui.label(
                    "Paths and deployment defaults. Keys stay environment variables; the "
                    "screen shows only api_key_env names."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")
                current_default = _document_text(document, "default_provider")
                widgets["default_provider"] = (
                    ui.select(
                        _provider_options(provider_ids, current_default),
                        label="Default provider",
                        value=current_default or None,
                        clearable=True,
                        with_input=True,
                        new_value_mode="add-unique",
                    )
                    .classes("w-full")
                    .mark("ui-config-default-provider")
                )
                widgets["data_root"] = (
                    ui.input(
                        "data_root",
                        value=_document_text(document, "data_root"),
                    )
                    .classes("w-full")
                    .mark("ui-config-data-root")
                )
                widgets["out_root"] = (
                    ui.input(
                        "out_root",
                        value=_document_text(document, "out_root"),
                    )
                    .classes("w-full")
                    .mark("ui-config-out-root")
                )
                widgets["manifest_path"] = (
                    ui.input(
                        "manifest_path (optional)",
                        value=_document_text(document, "manifest_path"),
                    )
                    .classes("w-full")
                    .mark("ui-config-manifest-path")
                )
                with ui.row().classes("w-full gap-3 flex-wrap"):
                    widgets["too_long_threshold"] = (
                        ui.number(
                            "too_long_threshold (0-1)",
                            value=_document_float(
                                document,
                                "too_long_threshold",
                                default=_DEFAULT_THRESHOLD,
                            ),
                            min=0.0,
                            max=1.0,
                            step=0.01,
                            precision=3,
                        )
                        .classes("min-w-48")
                        .mark("ui-config-too-long-threshold")
                    )
                ui.label(
                    "execution_policy lives in Advanced TOML and only feeds the plan "
                    "display. The real consent is the New run switch (--allow-exec / "
                    "--no-exec)."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap").mark(
                    "ui-config-execution-note"
                )
                with ui.row().classes("items-center gap-6"):
                    widgets["vision_enabled"] = ui.switch(
                        "vision_enabled",
                        value=_document_bool(document, "vision_enabled", default=False),
                    ).mark("ui-config-vision-enabled")
                    if has_resolve_enabled:
                        widgets["resolve_enabled"] = ui.switch(
                            "resolve_enabled",
                            value=_document_bool(document, "resolve_enabled", default=False),
                        ).mark("ui-config-resolve-enabled")

            with ui.card().classes("w-full"):
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Providers").classes("text-lg font-semibold")
                    ui.button("Add provider", on_click=add_provider).mark("ui-config-provider-add")
                ui.label(
                    "Add one card per OpenAI-compatible endpoint. Remove a card to drop it "
                    "from the document; a role that still references it is reported as invalid."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")
                providers_container = ui.column().classes("w-full gap-2")
            for provider in _document_providers(document):
                _add_provider_card(
                    providers_container,
                    provider,
                    provider_cards,
                    on_change=on_provider_change,
                    on_edit=schedule_live_validation,
                )

            with ui.card().classes("w-full"):
                ui.label("Roles").classes("text-lg font-semibold")
                ui.label(
                    "Pick a provider and an optional model. An empty provider leaves the role "
                    "unassigned; the form never invents a provider. Removing a provider keeps "
                    "the existing role value and flags it until you choose another."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")
                ui.label("Required roles").classes("font-semibold").mark("ui-config-roles-required")
                ui.label(
                    "Every run resolves these three roles; missing or unknown assignments "
                    "are rejected before any spend."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")
                add_role_rows(_REQUIRED_ROLES)
                ui.label("Optional roles").classes("font-semibold mt-2").mark(
                    "ui-config-roles-optional"
                )
                ui.label(
                    "These add a stage only when its flag is on; when absent, the pipeline "
                    "degrades honestly instead of inventing a result."
                ).classes("text-xs text-grey-7 whitespace-pre-wrap")
                add_role_rows(_OPTIONAL_ROLES)

            with ui.card().classes("w-full"):
                ui.label("Caps").classes("text-lg font-semibold")
                ui.label("Every cap must be a positive integer.").classes("text-xs text-grey-7")
                ui.label(_CAPS_NOTE).classes("text-xs text-grey-7").mark("ui-config-caps-note")
                caps_table = _document_table(document, "caps")
                with ui.row().classes("w-full gap-3 flex-wrap"):
                    for name, default in _CAP_FIELDS:
                        widgets[f"cap_{name}"] = (
                            ui.number(
                                name,
                                value=_document_int(caps_table, name, default=default),
                                min=1,
                                step=1,
                                precision=0,
                            )
                            .classes("min-w-40")
                            .mark(f"ui-config-cap-{name}")
                        )

            with ui.card().classes("w-full"):
                ui.label("Budget").classes("text-lg font-semibold")
                ui.label("Optional guards: leave a field empty to omit it.").classes(
                    "text-xs text-grey-7"
                )
                budget_table = _document_table(document, "budget")
                with ui.row().classes("w-full gap-3 flex-wrap"):
                    for name, label in _BUDGET_FIELDS:
                        raw_budget = budget_table.get(name)
                        numeric = (
                            float(raw_budget)
                            if isinstance(raw_budget, (int, float))
                            and not isinstance(raw_budget, bool)
                            else None
                        )
                        widgets[f"budget_{name}"] = (
                            ui.number(label, value=numeric)
                            .classes("min-w-40")
                            .mark(f"ui-config-budget-{name}")
                        )

        # Every other widget revalidates after a short debounce; provider and role
        # comboboxes also refresh the dependent option lists and row warnings.
        for name, widget in widgets.items():
            if name.startswith("role_provider_"):
                continue
            widget.on_value_change(schedule_live_validation)
        refresh_provider_choices()
        run_live_validation()

    def collect_document() -> dict[str, Any]:
        """Build a typed document mapping from the current form widgets."""
        providers = [_read_provider_card(card) for card in provider_cards]

        roles: dict[str, Any] = {}
        for role in _ROLE_NAMES:
            provider_id = role_provider_id(role)
            model = _widget_text(widgets[f"role_model_{role}"])
            if provider_id:
                role_entry: dict[str, Any] = {"provider_id": provider_id}
                if model:
                    role_entry["model"] = model
                roles[role] = role_entry
            else:
                roles[role] = None

        caps = {
            name: _whole_number(
                widgets[f"cap_{name}"],
                field=f"caps.{name}",
                default=default,
                minimum=1,
            )
            for name, default in _CAP_FIELDS
        }
        budget: dict[str, Any] = {
            "max_requests": _optional_whole_number(
                widgets["budget_max_requests"],
                field="budget.max_requests",
                minimum=1,
            ),
            "budget_usd": _optional_float(
                widgets["budget_budget_usd"],
                field="budget.budget_usd",
            ),
            "deadline_seconds": _optional_whole_number(
                widgets["budget_deadline_seconds"],
                field="budget.deadline_seconds",
                minimum=1,
            ),
        }

        collected: dict[str, Any] = {
            "default_provider": _widget_text(widgets["default_provider"]) or None,
            "data_root": _widget_text(widgets["data_root"]) or None,
            "out_root": _widget_text(widgets["out_root"]) or None,
            "manifest_path": _widget_text(widgets["manifest_path"]) or None,
            "vision_enabled": _widget_bool(widgets["vision_enabled"]),
            "too_long_threshold": _threshold_value(widgets["too_long_threshold"]),
            "providers": providers,
            "roles": roles,
            "caps": caps,
            "budget": budget,
        }
        # The form does not expose execution_policy; keep the saved value instead
        # of resetting or dropping it when the document is exported or saved.
        if "execution_policy" in document:
            collected["execution_policy"] = document["execution_policy"]
        if has_resolve_enabled:
            collected["resolve_enabled"] = _widget_bool(widgets["resolve_enabled"])
        return collected

    def reload_document() -> None:
        """Read the saved document back and rebuild the form from it."""
        nonlocal document, has_resolve_enabled
        document = config_store.load_document()
        has_resolve_enabled = "resolve_enabled" in document
        render_form()

    status = ui.label("").classes("text-sm whitespace-pre-wrap").mark("ui-config-status")
    error_box = ui.column().classes("w-full").mark("ui-config-error")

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
        """Validate and write the active view, then refresh the other view."""
        clear_messages()
        try:
            if active_view() == "advanced":
                config_store.save_text(editor.value or "")
            else:
                config_store.save_document(collect_document())
            reload_document()
            editor.set_value(config_store.load_text())
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        status.set_text("saved; the next run uses this configuration")

    def validate() -> None:
        """Validate the active view without writing anything."""
        clear_messages()
        try:
            if active_view() == "advanced":
                _ = config_store.export_text(editor.value or "")
            else:
                _ = config_store.export_document(collect_document())
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        status.set_text("valid")

    def export() -> None:
        """Download canonical TOML for the active view."""
        clear_messages()
        try:
            if active_view() == "advanced":
                canonical = config_store.export_text(editor.value or "")
            else:
                canonical = config_store.export_document(collect_document())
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
        """Fill the form and the editor with the shipped example without writing."""
        nonlocal document, has_resolve_enabled
        clear_messages()
        try:
            document = config_store.example_document()
            example_text = config_store.example_text()
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        has_resolve_enabled = "resolve_enabled" in document
        render_form()
        editor.set_value(example_text)
        status.set_text("example loaded into the form and editor; nothing was written")

    def confirm_reset() -> None:
        """Back up and replace the file after confirmation, then reload both views."""
        reset_dialog.close()
        clear_messages()
        try:
            new_text = config_store.reset()
            reload_document()
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        editor.set_value(new_text)
        status.set_text(
            "reset; the previous file was backed up as a timestamped sibling and the "
            "example is now active"
        )

    async def import_upload(event: Any) -> None:
        """Validate and save the uploaded TOML, then show it in both views."""
        clear_messages()
        try:
            text = await event.file.text()
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
        try:
            config_store.import_text(text)
            reload_document()
            editor.set_value(config_store.load_text())
        except Exception as error:  # noqa: BLE001 - render problem/cause/fix
            show_error(error)
            return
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

    # One recurring timer per Settings page. It lives in the stable holder and
    # is only activated or deactivated; NiceGUI owns its element lifetime, so
    # no handler ever deletes it.
    with timer_holder:
        live_timer = ui.timer(0.3, on_live_tick, active=False)
    render_form()


def _add_provider_card(
    container: Any,
    provider: Mapping[str, Any],
    cards: list[_ProviderCard],
    *,
    on_change: Callable[[], None] | None = None,
    on_edit: Callable[[], None] | None = None,
) -> None:
    """Append one editable provider card to the providers container.

    ``on_change`` runs when the id changes (it refreshes the role comboboxes);
    ``on_edit`` schedules the live validation for every other field that feeds
    the document.
    """
    index = max((card.index for card in cards), default=-1) + 1
    provider_id = _document_text(provider, "id")
    tier = _document_text(provider, "tier") or "free"
    api_format_value = _document_text(provider, "api_format") or "openai"
    max_output = _provider_optional_int(provider, "max_output_tokens")
    card_holder: list[_ProviderCard] = []

    def remove() -> None:
        """Drop this card from the form without writing the file."""
        card = card_holder[0]
        cards.remove(card)
        if on_change is not None:
            # Refresh dependent widgets while this card's slot is still alive;
            # the handler schedules the shared live-validation timer.
            on_change()
        card.container.delete()

    with container, ui.card().classes("w-full") as card_container:
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(f"Provider {index + 1}").classes("font-semibold")
            ui.button("Remove", on_click=remove).mark(f"ui-config-provider-remove-{index}")
        with ui.row().classes("w-full gap-3 flex-wrap"):
            id_input = (
                ui.input("id", value=provider_id, placeholder="openrouter")
                .classes("min-w-40")
                .mark(f"ui-config-provider-id-{index}")
            )
            base_url = (
                ui.input(
                    "base_url",
                    value=_document_text(provider, "base_url"),
                    placeholder="https://openrouter.ai/api/v1",
                )
                .classes("min-w-64")
                .mark(f"ui-config-provider-base-url-{index}")
            )
            api_key_env = (
                ui.input(
                    "api_key_env",
                    value=_document_text(provider, "api_key_env"),
                    placeholder="AIVONY_OPENROUTER_KEY",
                )
                .classes("min-w-48")
                .mark(f"ui-config-provider-api-key-env-{index}")
            )
            tier_select = (
                ui.select(
                    list(dict.fromkeys([*_PROVIDER_TIERS, tier])),
                    label="tier",
                    value=tier,
                )
                .classes("min-w-32")
                .mark(f"ui-config-provider-tier-{index}")
            )
        with ui.row().classes("w-full gap-3 flex-wrap"):
            max_context = (
                ui.number(
                    "max_context",
                    value=_document_int(
                        provider,
                        "max_context",
                        default=_DEFAULT_MAX_CONTEXT,
                    ),
                    min=1,
                    step=1,
                    precision=0,
                )
                .classes("min-w-36")
                .mark(f"ui-config-provider-max-context-{index}")
            )
            max_output_tokens = (
                ui.number(
                    "max_output_tokens (optional)",
                    value=max_output,
                    min=1,
                    step=1,
                    precision=0,
                )
                .classes("min-w-44")
                .mark(f"ui-config-provider-max-output-tokens-{index}")
            )
            api_format_select = (
                ui.select(
                    list(dict.fromkeys([*_PROVIDER_API_FORMATS, api_format_value])),
                    label="API format",
                    value=api_format_value,
                )
                .classes("min-w-40")
                .mark(f"ui-config-provider-api-format-{index}")
            )
        api_format_note = (
            ui.label("")
            .classes("text-xs text-orange-8 whitespace-pre-wrap")
            .mark(f"ui-config-provider-api-format-note-{index}")
        )
        with ui.row().classes("w-full items-center gap-4 flex-wrap"):
            supports_json = ui.switch(
                "supports_json",
                value=_document_bool(provider, "supports_json", default=True),
            ).mark(f"ui-config-provider-supports-json-{index}")
            supports_json_schema = ui.switch(
                "supports_json_schema",
                value=_document_bool(provider, "supports_json_schema", default=False),
            ).mark(f"ui-config-provider-supports-json-schema-{index}")
            supports_vision = ui.switch(
                "supports_vision",
                value=_document_bool(provider, "supports_vision", default=False),
            ).mark(f"ui-config-provider-supports-vision-{index}")
            supports_tools = ui.switch(
                "supports_tools",
                value=_document_bool(provider, "supports_tools", default=False),
            ).mark(f"ui-config-provider-supports-tools-{index}")
        with ui.row().classes("w-full gap-3 flex-wrap"):
            limits: dict[str, Any] = {}
            for long_key, short_key, label, marker in _PROVIDER_LIMIT_FIELDS:
                limits[long_key] = (
                    ui.number(
                        f"{label} (optional)",
                        value=_provider_optional_int(provider, long_key, short_key),
                        min=1,
                        step=1,
                        precision=0,
                    )
                    .classes("min-w-44")
                    .mark(f"ui-config-provider-{marker}-{index}")
                )

    card = _ProviderCard(
        index=index,
        container=card_container,
        provider_id=id_input,
        base_url=base_url,
        api_key_env=api_key_env,
        tier=tier_select,
        max_context=max_context,
        max_output_tokens=max_output_tokens,
        supports_json=supports_json,
        supports_json_schema=supports_json_schema,
        supports_vision=supports_vision,
        supports_tools=supports_tools,
        api_format=api_format_select,
        limits=limits,
    )
    card_holder.append(card)
    cards.append(card)

    def update_api_format_note() -> None:
        """Warn about the Anthropic format's unsupported features."""
        anthropic = _widget_text(api_format_select) == "anthropic"
        api_format_note.set_text(_ANTHROPIC_FORMAT_NOTE if anthropic else "")
        api_format_note.set_visibility(anthropic)

    update_api_format_note()
    api_format_select.on_value_change(update_api_format_note)
    if on_change is not None:
        id_input.on_value_change(on_change)
    if on_edit is not None:
        # Every provider field feeds collect_document(); without these handlers
        # the live panel keeps the result from when the card was empty.
        for widget in (
            base_url,
            api_key_env,
            tier_select,
            max_context,
            max_output_tokens,
            supports_json,
            supports_json_schema,
            supports_vision,
            supports_tools,
            api_format_select,
            *limits.values(),
        ):
            widget.on_value_change(on_edit)


def _read_provider_card(card: _ProviderCard) -> dict[str, Any]:
    """Read one provider card into a typed mapping or raise a form error."""
    provider_id = _widget_text(card.provider_id)
    if not provider_id:
        raise _ConfigFormError(
            "a provider is missing its id",
            cause=f"provider card {card.index + 1} has an empty id",
            fix='enter an id such as "openrouter" or remove the card',
        )
    base_url = _widget_text(card.base_url)
    if not base_url:
        raise _ConfigFormError(
            f"provider '{provider_id}' is missing its base_url",
            cause="a provider must name an OpenAI-compatible endpoint",
            fix="enter a URL such as https://openrouter.ai/api/v1 or remove the card",
        )
    api_key_env = _widget_text(card.api_key_env)
    if not api_key_env:
        raise _ConfigFormError(
            f"provider '{provider_id}' is missing its api_key_env",
            cause="the configuration names the environment variable, never the key value",
            fix="enter the variable name such as AIVONY_OPENROUTER_KEY or remove the card",
        )

    provider: dict[str, Any] = {
        "id": provider_id,
        "base_url": base_url,
        "api_key_env": api_key_env,
        "tier": _widget_text(card.tier) or "free",
        "api_format": _widget_text(card.api_format) or "openai",
        "supports_json": _widget_bool(card.supports_json),
        "supports_json_schema": _widget_bool(card.supports_json_schema),
        "supports_vision": _widget_bool(card.supports_vision),
        "supports_tools": _widget_bool(card.supports_tools),
        "max_context": _whole_number(
            card.max_context,
            field=f"provider '{provider_id}' max_context",
            default=_DEFAULT_MAX_CONTEXT,
            minimum=1,
        ),
    }
    max_output = _optional_whole_number(
        card.max_output_tokens,
        field=f"provider '{provider_id}' max_output_tokens",
        minimum=1,
    )
    if max_output is not None:
        provider["max_output_tokens"] = max_output
    for long_key, _short_key, _label, _marker in _PROVIDER_LIMIT_FIELDS:
        limit = _optional_whole_number(
            card.limits[long_key],
            field=f"provider '{provider_id}' {long_key}",
            minimum=1,
        )
        if limit is not None:
            provider[long_key] = limit
    return provider


def _header() -> None:
    """Render the shared header; each page renders its own content column."""
    with ui.header(elevated=True).classes(
        "items-center justify-between bg-primary text-white px-4"
    ):
        with ui.row().classes("items-center gap-4"):
            ui.link("AIvony", "/").classes("text-xl font-bold text-white no-underline").mark(
                "ui-home-link"
            )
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
                duration: int | None = None
                if session.history:
                    run_id = entry.run_id if entry is not None else Path(session.out_dir).name
                    ui.label(
                        run_display_name(entry.name if entry is not None else None, run_id)
                    ).classes("text-lg font-semibold aivony-wrap")
                    ui.label("previous run").classes("text-xs text-grey-7")
                    if entry is not None and entry.name:
                        ui.label(f"run id: {entry.run_id}").classes("text-xs text-grey-7 break-all")
                    duration = entry.elapsed_ms if entry is not None else None
                else:
                    raw_name = (
                        session.view.name if session.view is not None else session.options.name
                    )
                    display_name = raw_name.strip() if isinstance(raw_name, str) else ""
                    if display_name:
                        ui.label(display_name).classes("text-lg font-semibold aivony-wrap")
                        ui.label(session.folder or "(unknown folder)").classes(
                            "text-xs text-grey-7 aivony-wrap"
                        )
                    else:
                        ui.label(session.folder or "(unknown folder)").classes(
                            "text-lg font-semibold aivony-wrap"
                        )
                    if session.view is not None:
                        duration = session.view.elapsed_ms
                ui.label(session.out_dir).classes("text-xs text-grey-7 aivony-wrap")
            _run_status_badge(session, entry)
        with ui.row().classes("items-center gap-4"):
            ui.label(f"started {session.created_at}").classes("text-xs text-grey-7")
            paper_count = entry.paper_count if entry is not None else None
            if paper_count is None and session.view is not None:
                paper_count = len(session.view.papers)
            if paper_count is not None:
                ui.label(f"{paper_count} paper(s)").classes("text-xs")
            if session.history or session.view is not None:
                ui.label(f"time: {format_elapsed_ms(duration)}").classes("text-xs").mark(
                    "ui-run-row-elapsed"
                )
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


def _run_summary_card(session: RunSession) -> None:
    """Render the run title, name, start time, status badge, and output path."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-start justify-between"):
            with ui.column().classes("gap-1"):
                run_id: str | None = None
                if session.view is not None:
                    title = run_display_name(session.view.name, session.view.run_id)
                    if session.view.name:
                        run_id = session.view.run_id
                elif session.history:
                    title = Path(session.out_dir).name or "(unknown run)"
                else:
                    raw_name = session.options.name
                    typed_name = raw_name.strip() if isinstance(raw_name, str) else ""
                    title = typed_name or session.folder or "(unknown folder)"
                ui.label(title).classes("text-xl font-semibold aivony-wrap")
                if run_id is not None:
                    ui.label(f"run_id: {run_id}").classes("text-xs text-grey-7 aivony-wrap").mark(
                        "ui-run-id"
                    )
                if not session.history and session.folder and session.folder != title:
                    ui.label(session.folder).classes("text-xs text-grey-7 aivony-wrap")
                ui.label(f"started {session.created_at}").classes("text-xs text-grey-7")
            _status_badge(session.status)
        ui.label(f"Output: {session.out_dir}").classes("text-xs aivony-wrap")


def _render_run_final(container: Any, session: RunSession) -> None:
    """Replace the running page with the final error or completed view once."""
    container.clear()
    with container:
        _run_summary_card(session)
        if session.error is not None:
            _error_card(session.error)
            return
        if session.view is not None:
            _render_view(session, session.view)


def _render_live_event(event: ReasoningProgress, index: int) -> None:
    """Append one live event as capped, wrapped plain text, never as evidence."""
    metadata = [event.paper_id or "Collection summary", event.call.role]
    if event.call.model is not None:
        metadata.append(event.call.model)
    metadata.append(f"{event.call.reasoning_tokens} tokens")
    if event.call.truncated:
        metadata.append("truncated")
    ui.label(" · ".join(metadata)).classes("text-xs text-grey-7 aivony-wrap")
    ui.code(_live_text(event), language="text").classes("w-full aivony-wrap").mark(
        f"ui-live-reasoning-call-{index}"
    )


def _live_text(event: ReasoningProgress) -> str:
    """Cap one live event's text and mark the displayed truncation."""
    text = event.call.reasoning
    if len(text) > LIVE_DISPLAY_CHARS:
        return text[:LIVE_DISPLAY_CHARS] + "\n[truncated for display]"
    return text


def _render_view(session: RunSession, view: RunView) -> None:
    """Render a completed run: summary, errors, papers, and optional artifacts."""
    with ui.card().classes("w-full"):
        with ui.row().classes("w-full items-start justify-between"):
            with ui.column().classes("gap-1"):
                if view.name:
                    ui.label(view.name).classes("font-semibold break-all").mark("ui-run-name")
                    ui.label(f"run_id: {view.run_id}").classes("text-xs text-grey-7 break-all")
                else:
                    ui.label(f"Run {view.run_id}").classes("font-semibold break-all")
            _status_badge(view.status)
        with ui.row().classes("items-center gap-6 flex-wrap"):
            ui.label(f"exit code {view.exit_code}")
            ui.label(f"{len(view.papers)} paper(s)")
            ui.label(f"run time: {format_elapsed_ms(view.elapsed_ms)}").mark("ui-run-elapsed")
        if view.stop_reason == STOPPED_BY_USER:
            ui.label("Stopped by the user.").classes("text-orange-8").mark("ui-run-stopped")
        _render_cache_hits(session, view)
    if view.errors:
        with ui.card().classes("w-full border-l-4 border-red"):
            ui.label("Run errors").classes("font-semibold")
            for message in view.errors:
                ui.label(message).classes("whitespace-pre-wrap aivony-wrap")
    ui.label("Papers").classes("text-lg font-semibold")
    for paper in view.papers:
        _paper_card(session, paper)
    _optional_artifacts_card(view)
    _reasoning_card(
        view.collection_reasoning,
        title="Collection summary reasoning",
        marker="ui-collection-reasoning",
    )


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
            with ui.row().classes("gap-2 items-center"):
                _status_badge(paper.status)
                if paper.validation_status != "ok":
                    _status_badge(paper.validation_status)
                ui.label(format_elapsed_ms(paper.elapsed_ms)).classes("text-sm text-grey-7").mark(
                    f"ui-paper-elapsed-{paper.paper_id}"
                )
        if paper.error:
            ui.label(paper.error).classes(
                "text-negative whitespace-pre-wrap aivony-selectable aivony-wrap"
            )
        if paper.sections_not_assessed:
            ui.label("Sections not assessed: " + ", ".join(paper.sections_not_assessed)).classes(
                "text-xs text-orange-8 whitespace-pre-wrap aivony-wrap"
            ).mark(f"ui-paper-sections-{paper.paper_id}")
        with ui.row().classes("items-center gap-4 flex-wrap"):
            if paper.markdown.available:
                ui.button(
                    "Open Dossier",
                    on_click=lambda: ui.navigate.to(
                        f"/runs/{session.ui_id}/papers/{paper.paper_id}"
                    ),
                ).props("color=primary").mark("ui-dossier-button")
            else:
                ui.label(paper.markdown.note).classes("text-xs text-grey-7 aivony-wrap")
            _execution_results_button(paper)
            if paper.validation.available:
                ui.label(f"validation report: {paper.validation.path}").classes(
                    "text-xs text-orange-8 aivony-wrap"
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
            ui.label(paper.json_artifact.note).classes("text-xs text-grey-7 aivony-wrap")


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
            ui.label(view.run_log.note).classes("text-xs text-grey-7 aivony-wrap")
        if view.debug_paths:
            ui.label("Debug artifacts").classes("font-semibold")
            ui.label("Local paths only; the UI does not embed their content.").classes(
                "text-xs text-grey-7"
            )
            for path in view.debug_paths:
                ui.label(path).classes("text-xs aivony-wrap")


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
        _execution_results_button(paper)


def _execution_results_button(paper: PaperView) -> None:
    """Render the action that opens the read-only execution results dialog."""
    ui.button(
        "Ver resultados de ejecución",
        on_click=lambda: _open_executions_dialog(paper),
    ).props("outline").mark("ui-execution-results-button")


def _open_executions_dialog(paper: PaperView) -> None:
    """Open a modal, read-only dialog listing the paper's executions."""
    executions = paper.executions
    with (
        ui.dialog() as dialog,
        ui.card()
        .classes("w-full max-w-4xl max-h-[85vh] overflow-y-auto")
        .mark("ui-executions-dialog"),
    ):
        ui.label(f"Resultados de ejecución — {paper.paper_id}").classes(
            "text-lg font-semibold break-all"
        )
        ui.label(
            "Read-only view: no command is executed and no file is written. "
            "Code and output are shown as bounded text."
        ).classes("text-xs text-grey-7 whitespace-pre-wrap")
        if not executions.available:
            ui.label(executions.note).classes("text-grey-7 whitespace-pre-wrap")
        elif not executions.entries:
            ui.label("No code executions were recorded for this paper.").classes(
                "text-grey-7 whitespace-pre-wrap"
            )
        else:
            if executions.truncated:
                ui.label(
                    "Only the first 100 executions were recorded; older entries are not shown."
                ).classes("text-xs text-orange-8 whitespace-pre-wrap")
            for entry in executions.entries:
                _execution_expansion(entry)
        ui.button("Close", on_click=dialog.close)
    dialog.open()


def _execution_expansion(entry: ExecutionEntryView) -> None:
    """Render one collapsed execution and build its body when expanded.

    Deferring the body keeps a long execution list light: a collapsed entry
    renders only its name and one-line result, never the code or output.
    """
    with (
        ui.expansion(
            f"{entry.name} — {entry.result_text}",
            icon="terminal",
        )
        .classes("w-full")
        .mark("ui-execution-entry") as expansion
    ):
        body = ui.column().classes("w-full gap-2")
    built: list[bool] = []

    def fill(event: Any) -> None:
        """Render the entry body the first time it is expanded."""
        if not bool(event.value) or built:
            return
        built.append(True)
        with body:
            _execution_body(entry)

    expansion.on_value_change(fill)


def _execution_body(entry: ExecutionEntryView) -> None:
    """Render the executed code first, then the bounded output."""
    if entry.code is not None:
        ui.label("Code").classes("text-sm font-semibold")
        ui.code(entry.code, language=entry.language).classes("w-full aivony-wrap").mark(
            "ui-execution-code"
        )
        if entry.code_truncated:
            ui.label("Code truncated to the first 20,000 characters.").classes(
                "text-xs text-orange-8 aivony-wrap"
            )
    else:
        ui.label(
            "Code not available: the executed source was not published in the artifact."
        ).classes("text-xs text-grey-7 whitespace-pre-wrap aivony-wrap")
    if entry.output:
        ui.label("Output (up to 20 lines)").classes("text-sm font-semibold")
        ui.code(entry.output, language="text").classes("w-full aivony-wrap").mark(
            "ui-execution-output"
        )
        if entry.output_truncated:
            ui.label("Output truncated; only the first 20 lines are shown.").classes(
                "text-xs text-orange-8 aivony-wrap"
            )
    else:
        ui.label("No output was recorded.").classes("text-xs text-grey-7")
    with ui.row().classes("items-center gap-3 flex-wrap"):
        ui.label(f"command: {entry.command}").classes("text-xs aivony-wrap")
        ui.label(f"isolation: {entry.isolation_tier}").classes("text-xs")
        if entry.failure_class:
            ui.label(f"failure: {entry.failure_class}").classes("text-xs")


def _reasoning_card(reasoning: ReasoningView, *, title: str, marker: str) -> None:
    """Render captured model narration as escaped plain text, never as evidence."""
    with (
        ui.card().classes("w-full"),
        ui.expansion(f"{title} (not evidence)", icon="psychology").mark(marker),
    ):
        if not reasoning.available:
            ui.label(reasoning.note or "not available").classes("text-sm text-grey-7")
            return
        ui.label(
            "The model's own narration. It is not evidence and did not decide any verdict."
        ).classes("text-xs text-grey-7")
        if reasoning.truncated:
            ui.label("The artifact reached its size cap; later reasoning was omitted.").classes(
                "text-xs text-orange-8"
            )
        for index, call in enumerate(reasoning.calls):
            metadata = [call.role]
            if call.model is not None:
                metadata.append(call.model)
            metadata.append(f"{call.reasoning_tokens} reasoning tokens")
            if call.truncated:
                metadata.append("truncated")
            ui.label(" · ".join(metadata)).classes("text-xs text-grey-7 aivony-wrap")
            ui.code(call.text, language="text").classes(
                "w-full max-h-96 overflow-auto aivony-wrap"
            ).mark(f"{marker}-call-{index}")


def _markdown_artifact(title: str, artifact: Artifact) -> None:
    """Render an optional Markdown artifact or its unavailable note."""
    ui.label(title).classes("font-semibold")
    if artifact.available:
        ui.markdown(escape_markdown(artifact.text or ""), sanitize=True).classes(
            "w-full aivony-selectable aivony-scroll"
        )
    else:
        ui.label(artifact.note).classes("text-xs text-grey-7 aivony-wrap")


def _error_card(error: ErrorView, *, title: str = "Run failed") -> None:
    """Render problem, cause, and fix without a traceback or paper text."""
    with ui.card().classes("w-full border-l-4 border-red"):
        ui.label(title).classes("text-lg font-semibold")
        ui.label(f"Problem: {error.problem}").classes("whitespace-pre-wrap aivony-wrap")
        if error.cause:
            ui.label(f"Cause: {error.cause}").classes("whitespace-pre-wrap aivony-wrap")
        if error.fix:
            ui.label(f"Fix: {error.fix}").classes("whitespace-pre-wrap aivony-wrap")
        if error.exit_code is not None:
            ui.label(f"Exit code: {error.exit_code}").classes("text-xs text-grey-7")


def _status_badge(status: str, label: str | None = None) -> None:
    """Render a colored status badge."""
    ui.badge(status if label is None else label, color=_STATUS_COLORS.get(status, "grey"))


def _run_status_badge(session: RunSession, entry: RunHistoryEntry | None) -> None:
    """Render a run status, clarifying older runs that have no run log.

    ``published`` is the history reader's honest fallback when a run predates
    ``run_log.json``. The badge keeps that state but spells out why it is not a
    modern status such as ``complete`` or ``partial``.
    """
    legacy = session.status == "published" or (
        session.history and entry is not None and not entry.has_run_log
    )
    if legacy:
        _status_badge("published", label="published (legacy, no run log)")
        return
    _status_badge(session.status)


def _not_found(message: str) -> None:
    """Render a not-found card with a way back to the run list."""
    with ui.card().classes("w-full"):
        ui.label("Not found").classes("text-xl font-semibold")
        ui.label(message).classes("whitespace-pre-wrap aivony-wrap")
        ui.link("Back to runs", "/")


def _format_error(error: ErrorView) -> str:
    """Format problem, cause, and fix the same way as the CLI."""
    lines = [f"Problem: {error.problem}"]
    if error.cause:
        lines.append(f"Cause: {error.cause}")
    if error.fix:
        lines.append(f"Fix: {error.fix}")
    return "\n".join(lines)


_VISION_WARNING = (
    "Vision is enabled but no vision role/provider is configured; "
    "configure it in Settings or disable vision."
)


def _vision_warning_text(config_store: ConfigStore | None) -> str:
    """Describe why the saved configuration cannot serve vision, if it cannot.

    The switch is never blocked: this only surfaces the saved document, and the
    real ``ReviewService`` preflight keeps the final decision. Without a store
    the page cannot read the document, so it says so instead of guessing.
    """
    if config_store is None:
        return (
            "Vision is enabled; cannot verify vision configuration without a "
            "settings backend. The preflight will decide."
        )
    try:
        document = config_store.load_document()
    except Exception as error:  # noqa: BLE001 - the label reports the problem
        problem = ErrorView.from_exception(error).problem
        return f"{_VISION_WARNING} (cannot read the saved configuration: {problem})"
    problem = vision_configuration_problem(document)
    if problem is None:
        return ""
    return f"{_VISION_WARNING} ({problem})"


def _optional_text(value: str | None) -> str | None:
    """Trim a form field and turn an empty value into ``None``."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _ui_too_long_policy(value: object) -> str:
    """Map the New run select to a non-interactive service policy.

    ``ask`` is never offered or forwarded from the browser: the service would
    read stdin and the page would look stuck. Any unknown value falls back to
    the safe default instead of being passed through.
    """
    return "summarize" if value == "summarize" else "stop"


__all__ = ["build_pages"]
