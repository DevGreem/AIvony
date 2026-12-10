"""Read-only view models and injected boundaries for the browser UI.

The module is a boundary: it consumes the public ``RunResult``/``PaperResult``
types and the published files under the run directory. It never imports the
store, the parser, the reviewer, the validator, or the service that edits the
configuration, never opens SQLite, and never imports NiceGUI. Keeping it
dependency-free lets the offline test suite exercise the view models without
the optional ``ui`` extra.
"""

from __future__ import annotations

import html
import json
import threading
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from queue import Empty, SimpleQueue
from typing import TYPE_CHECKING, Any, Final, Protocol, TypeGuard, cast
from uuid import uuid4

from pydantic import ValidationError

from aivony.types import (
    CancelToken,
    ProgressSink,
    ReasoningArtifact,
    ReasoningProgress,
    RunHistoryEntry,
)

if TYPE_CHECKING:
    from aivony.service import PaperResult, RunResult

# A dossier with a very large citation table is still readable; the cap only
# stops one pathological artifact from freezing the browser.
_MAX_ARTIFACT_CHARS = 2_000_000
# The service's stable stop reason for a user-requested stop. The UI boundary
# keeps its own copy instead of importing the service package.
STOPPED_BY_USER: Final[str] = "stopped_by_user"
# Mirrors ``aivony.service.preflight.VISION_MIN_CONTEXT``. The UI boundary
# stays dependency-free, so the bound is duplicated instead of imported.
VISION_MIN_CONTEXT: Final[int] = 4096
_DEFAULT_PROVIDER_MAX_CONTEXT: Final[int] = 128000

# The run session keeps at most this many live reasoning events so a long run
# cannot grow the UI memory without bound. Older events are dropped in favour
# of the newest ones.
LIVE_EVENT_CAP = 200

# The published execution artifact is frozen at this schema version. An
# unknown version is rendered as unavailable instead of guessed.
_EXECUTIONS_SCHEMA_VERSION = "execution-artifact-v1"
_EXECUTION_OUTCOMES: tuple[str, ...] = ("succeeded", "failed")
# Defense in depth: the artifact already clips its output, but the UI clips it
# again so a hand-edited or older file can never flood the dialog.
_MAX_EXECUTION_OUTPUT_LINES = 20


class ReviewServiceLike(Protocol):
    """The two public service methods the UI needs."""

    def resolve_out(self, folder: str | Path) -> Path: ...

    def start(
        self,
        folder: str | Path,
        *,
        progress: ProgressSink | None = None,
        cancel: CancelToken | None = None,
    ) -> RunResult: ...


class ServiceFactory(Protocol):
    """Build a service for one run, mirroring the CLI construction."""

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
    ) -> ReviewServiceLike: ...


class ConfigStore(Protocol):
    """The configuration backend injected into the Settings screen.

    The UI never imports the service that implements this protocol. Text
    methods edit the advanced TOML view; document methods edit the structured
    form with typed values. A failure is an exception whose optional
    ``problem``/``cause``/``fix`` attributes are rendered by ``ErrorView``.
    """

    def path(self) -> str: ...

    def load_text(self) -> str: ...

    def example_text(self) -> str: ...

    def save_text(self, text: str) -> None: ...

    def import_text(self, text: str) -> None: ...

    def export_text(self, text: str) -> str: ...

    def reset(self) -> str: ...

    def load_document(self) -> dict[str, Any]: ...

    def validate_document(self, document: dict[str, Any]) -> list[str]: ...

    def example_document(self) -> dict[str, Any]: ...

    def save_document(self, document: dict[str, Any]) -> None: ...

    def export_document(self, document: dict[str, Any]) -> str: ...


class RunHistory(Protocol):
    """The published-run backend injected into the Runs and dossier screens.

    The implementation scans the output tree and never opens SQLite. The UI
    only consumes the shared ``RunHistoryEntry`` and public ``RunResult``; a
    missing or unreadable run returns ``None`` instead of raising.
    """

    def list_runs(self) -> list[RunHistoryEntry]: ...

    def load_run(self, out_dir: str) -> RunResult | None: ...


@dataclass(frozen=True, slots=True)
class ConfigField:
    """One label/value pair in the read-only configuration preview."""

    label: str
    value: str


@dataclass(frozen=True, slots=True)
class ConfigProviderView:
    """The non-secret fields of one provider in the Settings preview."""

    provider_id: str
    base_url: str
    api_key_env: str
    tier: str
    supports: tuple[str, ...]
    max_context: str
    max_output_tokens: str
    api_format: str = "openai"


@dataclass(frozen=True, slots=True)
class ConfigRoleView:
    """One role assignment in the Settings preview."""

    role: str
    provider_id: str
    model: str | None


@dataclass(frozen=True, slots=True)
class ConfigSummary:
    """The parsed document shown under the TOML editor.

    ``None`` from :func:`build_config_summary` means the text is not TOML, so
    the screen shows "preview unavailable" instead of guessing values. The
    summary never carries a key value; providers expose ``api_key_env`` only.
    """

    providers: tuple[ConfigProviderView, ...]
    roles: tuple[ConfigRoleView, ...]
    caps: tuple[ConfigField, ...]
    budget: tuple[ConfigField, ...]
    roots: tuple[ConfigField, ...]
    toggles: tuple[ConfigField, ...]


_CAP_KEYS: tuple[str, ...] = (
    "claims_per_paper",
    "vision_calls_per_paper",
    "reviewer_tool_calls",
    "inspector_tool_calls",
    "data_checks_per_paper",
    "preview_rows",
    "preview_chars",
)
_BUDGET_KEYS: tuple[str, ...] = ("max_requests", "budget_usd", "deadline_seconds")
_ROOT_KEYS: tuple[str, ...] = ("default_provider", "data_root", "out_root", "manifest_path")
_TOGGLE_KEYS: tuple[str, ...] = ("execution_policy", "vision_enabled", "too_long_threshold")


@dataclass(frozen=True, slots=True)
class Artifact:
    """One published file, or an explicit unavailable marker.

    ``text`` is ``None`` when the artifact is missing; screens must render the
    ``note`` instead of inventing content. An empty published file is still
    available (``text == ""``).
    """

    label: str
    path: str | None
    text: str | None
    note: str

    @property
    def available(self) -> bool:
        """Whether the file was read successfully."""
        return self.text is not None

    @classmethod
    def unavailable(
        cls,
        label: str,
        note: str = "not available",
        *,
        path: str | None = None,
    ) -> Artifact:
        """Build the marker shown when a feature or file is absent."""
        return cls(label=label, path=path, text=None, note=note)


@dataclass(frozen=True, slots=True)
class ChecksView:
    """The recorded data/code execution status without inferring success."""

    execution_status: str | None
    check_count: int | None
    outcomes: tuple[str, ...]

    @property
    def status_text(self) -> str:
        """The recorded execution status, never a fabricated one."""
        return "not available" if self.execution_status is None else self.execution_status

    @property
    def count_text(self) -> str:
        """Describe how many checks were recorded, without claiming they passed."""
        if self.check_count is None:
            return "not available"
        if self.check_count == 0:
            return "none recorded"
        return f"{self.check_count} recorded"


@dataclass(frozen=True, slots=True)
class ReasoningCallView:
    """One captured reasoning trace, rendered as plain text by the screen.

    ``model`` is optional because a provider may omit it; the screen decides
    how to display a missing model.
    """

    role: str
    model: str | None
    text: str
    reasoning_tokens: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class ReasoningView:
    """The reasoning traces published for one paper or the whole run.

    ``available`` is ``False`` when no artifact was published, the file is
    malformed, or no call was recorded; the screen then renders ``note``
    instead of inventing content.
    """

    available: bool
    calls: tuple[ReasoningCallView, ...]
    truncated: bool
    note: str | None
    path: str


@dataclass(frozen=True, slots=True)
class ExecutionEntryView:
    """One recorded paper-code execution, bounded for display.

    ``code`` and ``output`` are already clipped by the artifact; the UI clips
    the output again and marks it truncated when either cap fired. The fields
    are plain strings copied from the JSON artifact, never executed or parsed.
    """

    execution_id: str
    name: str
    language: str
    outcome: str
    result_text: str
    command: str
    isolation_tier: str
    exit_code: int | None
    duration_ms: int
    failure_class: str | None
    output: str
    output_truncated: bool
    code: str | None
    code_truncated: bool


@dataclass(frozen=True, slots=True)
class ExecutionsView:
    """The execution results published for one paper.

    ``available`` is true when the artifact was read and parsed; it may still
    contain zero entries. When it is false, ``note`` explains why and no entry
    is invented.
    """

    available: bool
    note: str
    entries: tuple[ExecutionEntryView, ...]
    truncated: bool


@dataclass(frozen=True, slots=True)
class PaperView:
    """Display data for one paper and its published dossier files."""

    paper_id: str
    status: str
    validation_status: str
    error: str | None
    dossier_paths: Mapping[str, str]
    markdown: Artifact
    json_artifact: Artifact
    validation: Artifact
    checks: ChecksView
    reasoning: ReasoningView
    executions: ExecutionsView
    sections_not_assessed: tuple[str, ...] = ()
    elapsed_ms: int | None = None


@dataclass(frozen=True, slots=True)
class RunView:
    """Display data for one completed run."""

    run_id: str
    out_dir: str
    exit_code: int
    stop_reason: str | None
    status: str
    errors: tuple[str, ...]
    papers: tuple[PaperView, ...]
    index: Artifact
    collection_summary: Artifact
    run_log: Artifact
    cost: str | None
    vision: str | None
    cache_hits: int
    debug_paths: tuple[str, ...]
    collection_reasoning: ReasoningView
    name: str | None = None
    elapsed_ms: int | None = None

    def paper(self, paper_id: str) -> PaperView | None:
        """Return the view for ``paper_id`` or ``None`` when it is unknown."""
        for paper in self.papers:
            if paper.paper_id == paper_id:
                return paper
        return None


@dataclass(frozen=True, slots=True)
class ErrorView:
    """A user-facing error rendered as problem, cause, and fix.

    The service composes these strings and never includes a key, a provider
    payload, or paper body text. No traceback is stored or rendered here.
    """

    problem: str
    cause: str
    fix: str
    exit_code: int | None

    @classmethod
    def from_exception(cls, error: BaseException) -> ErrorView:
        """Build a safe error view from an application or unexpected exception."""
        problem = _text_attribute(error, "problem") or str(error).strip() or type(error).__name__
        exit_code = getattr(error, "exit_code", None)
        return cls(
            problem=problem,
            cause=_text_attribute(error, "cause"),
            fix=_text_attribute(error, "fix"),
            exit_code=exit_code if isinstance(exit_code, int) else None,
        )


@dataclass(frozen=True, slots=True)
class RunOptions:
    """Options selected in the new-run form and forwarded to the service.

    Mock and the response cache are opt-in: a normal run calls the configured
    provider. Code execution, vision, and resource resolution are also opt-in,
    and each one has a visible warning or requirement on the form.
    """

    mock: bool = False
    out: str | None = None
    manifest: str | None = None
    debug: bool = False
    allow_in_repo: bool = False
    use_cache: bool = False
    execution_consent: str = "disabled"
    vision_enabled: bool = False
    resolve_enabled: bool = False
    # The browser never inherits the CLI's interactive ``ask`` policy: the
    # run would block on a stdin prompt nobody can answer.
    too_long_policy: str = "stop"
    # Optional human label; empty means the run has no name and the UI shows
    # its run ID instead.
    name: str | None = None


def _empty_progress_queue() -> SimpleQueue[ReasoningProgress]:
    """Typed factory for the thread-safe live event queue."""
    return SimpleQueue()


def _empty_live_events() -> list[ReasoningProgress]:
    """Typed factory for the UI-side live event history."""
    return []


@dataclass(slots=True)
class RunSession:
    """One run known to this UI process.

    A live session is created by the new-run form and owned by this process. A
    history session is a published run discovered under the output root; it has
    no in-memory result until the run page loads it, so ``status_hint`` carries
    the status recorded in ``run_log.json`` (or ``published`` for older runs).

    ``progress`` is the thread-safe queue the worker writes to through
    ``push_progress``; ``live`` is the UI-side bounded history filled by
    ``drain_progress`` on the browser thread. ``cancel_event`` is the
    cooperative stop flag handed to the service: setting it only asks the
    worker to stop at its next safe point, so a run that has already finished
    is unaffected.
    """

    ui_id: str
    folder: str
    out_dir: str
    options: RunOptions
    created_at: str
    view: RunView | None = None
    error: ErrorView | None = None
    history: bool = False
    status_hint: str | None = None
    progress: SimpleQueue[ReasoningProgress] = field(default_factory=_empty_progress_queue)
    live: list[ReasoningProgress] = field(default_factory=_empty_live_events)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    cancel_requested: bool = False

    @property
    def status(self) -> str:
        """Return error, the loaded status, the recorded hint, or running."""
        if self.error is not None:
            return "error"
        if self.view is not None:
            return self.view.status
        if self.status_hint is not None:
            return self.status_hint
        if self.history:
            return "published"
        return "running"

    def finish(self, view: RunView) -> None:
        """Attach the completed view and clear an earlier error."""
        self.view = view
        self.error = None

    def fail(self, error: ErrorView) -> None:
        """Attach a start or load failure; the run never produced a view."""
        self.error = error

    def push_progress(self, event: ReasoningProgress) -> None:
        """Queue one live event from the run thread; the UI drains it later."""
        self.progress.put(event)

    def request_cancel(self) -> None:
        """Ask the worker to stop at the next safe point."""
        self.cancel_requested = True
        self.cancel_event.set()

    def drain_progress(self) -> None:
        """Move queued events into ``live`` on the UI thread, keeping the newest."""
        while True:
            try:
                event = self.progress.get_nowait()
            except Empty:
                break
            self.live.append(event)
        overflow = len(self.live) - LIVE_EVENT_CAP
        if overflow > 0:
            del self.live[:overflow]


def _empty_runs() -> dict[str, RunSession]:
    """Typed factory for the empty run registry."""
    return {}


@dataclass(slots=True)
class UiState:
    """The runs known to this server process, in registration order."""

    runs: dict[str, RunSession] = field(default_factory=_empty_runs)

    def create(
        self,
        *,
        folder: str,
        options: RunOptions,
        out_dir: str,
    ) -> RunSession:
        """Register a running session and return it."""
        session = RunSession(
            ui_id=uuid4().hex[:12],
            folder=folder,
            out_dir=out_dir,
            options=options,
            created_at=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        self.runs[session.ui_id] = session
        return session

    def register_history(self, entry: RunHistoryEntry) -> RunSession:
        """Register a published run, returning the existing session on a match.

        Deduplication is by output directory so a run completed in this process
        is never listed twice, and reloading the runs page does not grow the
        registry.
        """
        existing = self.find_by_out_dir(entry.out_dir)
        if existing is not None:
            return existing
        session = RunSession(
            ui_id=uuid4().hex[:12],
            folder="",
            out_dir=entry.out_dir,
            options=RunOptions(),
            created_at=entry.created_at,
            history=True,
            status_hint=entry.status,
        )
        self.runs[session.ui_id] = session
        return session

    def get(self, ui_id: str) -> RunSession | None:
        """Return one session by its UI id."""
        return self.runs.get(ui_id)

    def find_by_out_dir(self, out_dir: str) -> RunSession | None:
        """Return the session published at ``out_dir``, live or historical."""
        key = _out_dir_key(out_dir)
        for session in self.runs.values():
            if _out_dir_key(session.out_dir) == key:
                return session
        return None

    def all(self) -> tuple[RunSession, ...]:
        """Return every session in registration order, live and historical."""
        return tuple(self.runs.values())

    def history(self) -> tuple[RunSession, ...]:
        """Return only the sessions discovered from the output tree."""
        return tuple(session for session in self.runs.values() if session.history)

    def __len__(self) -> int:
        """Number of runs known to this process."""
        return len(self.runs)


def _out_dir_key(path: str) -> str:
    """Normalize an output directory for live/history deduplication."""
    try:
        return str(Path(path).expanduser().resolve(strict=False))
    except (OSError, RuntimeError):
        return path


def build_config_summary(text: str) -> ConfigSummary | None:
    """Parse a TOML configuration document for the read-only preview.

    Only the fields the screen knows how to describe are copied. A provider's
    key is never read: the preview exposes ``api_key_env`` (the variable name)
    and never looks for an ``api_key`` or environment value. Invalid TOML
    returns ``None`` so the caller can render "preview unavailable".
    """
    try:
        document = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return None

    providers: list[ConfigProviderView] = []
    raw_providers = document.get("providers")
    if isinstance(raw_providers, list):
        for raw_provider in cast(list[object], raw_providers):
            if isinstance(raw_provider, Mapping):
                providers.append(_provider_view(cast(Mapping[str, object], raw_provider)))

    roles: list[ConfigRoleView] = []
    raw_roles = document.get("roles")
    if isinstance(raw_roles, Mapping):
        role_table = cast(Mapping[str, object], raw_roles)
        for role_name in sorted(role_table):
            raw_role = role_table[role_name]
            if isinstance(raw_role, Mapping):
                roles.append(_role_view(role_name, cast(Mapping[str, object], raw_role)))

    return ConfigSummary(
        providers=tuple(providers),
        roles=tuple(roles),
        caps=_table_fields(document, "caps", _CAP_KEYS),
        budget=_table_fields(document, "budget", _BUDGET_KEYS),
        roots=_table_fields(document, "", _ROOT_KEYS),
        toggles=_table_fields(document, "", _TOGGLE_KEYS),
    )


def vision_configuration_problem(document: Mapping[str, Any]) -> str | None:
    """Return why a saved document cannot serve vision, or ``None`` when ready.

    Mirrors ``preflight.vision_available`` over the raw document so the New run
    screen can warn before a service is built: the vision role needs a provider
    and model, and that provider needs ``supports_vision``, JSON output
    (documented default true), and a context of at least
    :data:`VISION_MIN_CONTEXT` tokens. This is advisory; preflight still makes
    the final decision and every warning is only shown for the switch.
    """
    raw_roles = document.get("roles")
    roles = cast(Mapping[str, object], raw_roles) if isinstance(raw_roles, Mapping) else None
    raw_role = roles.get("vision") if roles is not None else None
    if not isinstance(raw_role, Mapping):
        return "no vision role is configured"
    role = cast(Mapping[str, object], raw_role)
    provider_id = role.get("provider_id")
    model = role.get("model")
    if not isinstance(provider_id, str) or not provider_id.strip():
        return "the vision role has no provider"
    if not isinstance(model, str) or not model.strip():
        return "the vision role has no model"
    provider = _find_provider(document, provider_id)
    if provider is None:
        return f"provider '{provider_id}' is not defined"
    if provider.get("supports_vision") is not True:
        return f"provider '{provider_id}' does not declare supports_vision = true"
    if provider.get("supports_json", True) is not True:
        return f"provider '{provider_id}' does not declare supports_json = true"
    max_context = provider.get("max_context", _DEFAULT_PROVIDER_MAX_CONTEXT)
    if (
        not isinstance(max_context, int)
        or isinstance(max_context, bool)
        or max_context < VISION_MIN_CONTEXT
    ):
        return (
            f"provider '{provider_id}' declares max_context below the "
            f"{VISION_MIN_CONTEXT} needed for a figure image"
        )
    return None


def _find_provider(
    document: Mapping[str, Any],
    provider_id: str,
) -> Mapping[str, object] | None:
    """Return the provider table with ``provider_id``, or ``None``."""
    raw_providers = document.get("providers")
    if not isinstance(raw_providers, list):
        return None
    for item in cast(list[object], raw_providers):
        if not isinstance(item, Mapping):
            continue
        provider = cast(Mapping[str, object], item)
        if provider.get("id") == provider_id:
            return provider
    return None


def _provider_view(raw: Mapping[str, object]) -> ConfigProviderView:
    """Copy the non-secret provider fields, applying the documented defaults."""
    supports: list[str] = []
    if _as_bool(raw.get("supports_json"), default=True):
        supports.append("json")
    if _as_bool(raw.get("supports_json_schema"), default=False):
        supports.append("json_schema")
    if _as_bool(raw.get("supports_vision"), default=False):
        supports.append("vision")
    if _as_bool(raw.get("supports_tools"), default=False):
        supports.append("tools")
    return ConfigProviderView(
        provider_id=_text_or(raw.get("id"), "not set"),
        base_url=_text_or(raw.get("base_url"), "not set"),
        api_key_env=_text_or(raw.get("api_key_env"), "not set"),
        tier=_text_or(raw.get("tier"), "free"),
        supports=tuple(supports),
        max_context=_display(raw.get("max_context")),
        max_output_tokens=_display(raw.get("max_output_tokens")),
        api_format=_text_or(raw.get("api_format"), "openai"),
    )


def _role_view(role_name: str, raw: Mapping[str, object]) -> ConfigRoleView:
    """Copy one role's provider and optional model."""
    model = raw.get("model")
    return ConfigRoleView(
        role=role_name,
        provider_id=_text_or(raw.get("provider_id"), "not set"),
        model=model if isinstance(model, str) else None,
    )


def _table_fields(
    document: Mapping[str, object],
    table_name: str,
    keys: tuple[str, ...],
) -> tuple[ConfigField, ...]:
    """Read the requested keys from a table, keeping absent values explicit."""
    raw_table: object = document if not table_name else document.get(table_name)
    table: Mapping[str, object] = (
        cast(Mapping[str, object], raw_table) if isinstance(raw_table, Mapping) else {}
    )
    return tuple(ConfigField(label=key, value=_display(table.get(key))) for key in keys)


def _as_bool(value: object, *, default: bool) -> bool:
    """Read a boolean, falling back to the documented default."""
    return value if isinstance(value, bool) else default


def _text_or(value: object, fallback: str) -> str:
    """Return a non-empty string value or the fallback label."""
    if isinstance(value, str) and value.strip():
        return value
    return fallback


def _display(value: object) -> str:
    """Render a scalar for the preview without inventing a value."""
    if value is None:
        return "not set"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    return "not set"


def format_elapsed_ms(value: int | None) -> str:
    """Render a measured duration as ``842 ms``, ``12.3 s``, or ``1m 02s``.

    ``None`` means the duration was not measured and is shown as
    ``unavailable``; it is never rewritten as a zero. The arithmetic is
    integer-only, mirroring the CLI formatter without importing it.
    """
    if value is None or value < 0:
        return "unavailable"
    if value < 1000:
        return f"{value} ms"
    seconds, millis = divmod(value, 1000)
    if value < 60_000:
        tenths = millis // 100
        return f"{seconds}.{tenths} s"
    minutes, remainder = divmod(value, 60_000)
    return f"{minutes}m {remainder // 1000:02d}s"


def run_display_name(name: str | None, run_id: str) -> str:
    """Return the human label, falling back to the run ID.

    The result is never an empty string: a run without a name is always
    identified by its run ID.
    """
    label = name.strip() if isinstance(name, str) else ""
    if label:
        return label
    identifier = run_id.strip()
    return identifier or "(unknown run)"


def build_run_view(result: RunResult) -> RunView:
    """Build the read-only view for a completed run.

    Dossier paths come from the service. A path outside the run directory is
    treated as unavailable rather than followed, so a bad record cannot make
    the UI read an arbitrary local file.
    """
    base = Path(result.out_dir).expanduser()
    papers = tuple(_paper_view(paper, base, result.run_id) for paper in result.papers)
    run_log = read_artifact(base / "run_log.json", base, label="Run log")
    cost, vision = _optional_run_values(run_log)
    return RunView(
        run_id=result.run_id,
        out_dir=str(base),
        exit_code=result.exit_code,
        stop_reason=result.stop_reason,
        status=_run_status(result),
        errors=tuple(result.errors),
        papers=papers,
        index=read_artifact(base / "index.md", base, label="Collection index"),
        collection_summary=read_artifact(
            base / "collection_summary.md",
            base,
            label="Collection summary",
        ),
        run_log=run_log,
        cost=cost,
        vision=vision,
        cache_hits=result.cache_hits,
        debug_paths=_debug_paths(base),
        collection_reasoning=build_reasoning_view(
            base / ".reasoning" / "collection.json",
            base,
            label="Collection summary reasoning",
            expected_run_id=result.run_id,
            expected_paper_id=None,
        ),
        name=result.name,
        elapsed_ms=result.elapsed_ms,
    )


def build_reasoning_view(
    path: Path,
    base: Path,
    *,
    label: str,
    expected_run_id: str | None = None,
    expected_paper_id: str | None = None,
) -> ReasoningView:
    """Read and validate one published reasoning artifact.

    A missing, out-of-tree, malformed, or empty artifact degrades to an
    unavailable view with an explicit note; this function never raises. When
    ``expected_run_id`` is given, an artifact that belongs to another run also
    degrades to an unavailable view, so a copied file is never shown under the
    wrong run. ``expected_paper_id=None`` selects a collection artifact and
    requires the artifact to carry no paper id; to read a paper artifact, pass
    that paper's identifier, and an artifact whose paper id differs degrades to
    an unavailable view as well.
    """
    artifact = read_artifact(path, base, label=label)
    artifact_path = artifact.path or str(path)
    if artifact.text is None:
        return ReasoningView(
            available=False,
            calls=(),
            truncated=False,
            note=artifact.note,
            path=artifact_path,
        )
    try:
        document = ReasoningArtifact.model_validate_json(artifact.text)
    except (ValidationError, ValueError, TypeError):
        return ReasoningView(
            available=False,
            calls=(),
            truncated=False,
            note="not available: the reasoning artifact is malformed",
            path=artifact_path,
        )
    if (expected_run_id is not None and document.run_id != expected_run_id) or (
        # The collection artifact must carry no paper id at all.
        expected_paper_id != document.paper_id
    ):
        return ReasoningView(
            available=False,
            calls=(),
            truncated=False,
            note="not available: the reasoning artifact belongs to another run or paper",
            path=artifact_path,
        )
    if not document.calls:
        return ReasoningView(
            available=False,
            calls=(),
            truncated=False,
            note="not available: no reasoning was recorded",
            path=artifact_path,
        )
    return ReasoningView(
        available=True,
        calls=tuple(
            ReasoningCallView(
                role=call.role,
                model=call.model,
                text=call.reasoning,
                reasoning_tokens=call.reasoning_tokens,
                truncated=call.truncated,
            )
            for call in document.calls
        ),
        truncated=document.truncated,
        note=None,
        path=artifact_path,
    )


def read_artifact(path: str | Path, base: str | Path, *, label: str) -> Artifact:
    """Read one published artifact, refusing paths outside ``base``.

    Missing, unreadable, out-of-tree, and oversized files degrade to an
    ``Artifact`` with an explicit "not available" note.
    """
    base_path = Path(base).expanduser()
    candidate = Path(path).expanduser()
    if not candidate.is_absolute():
        candidate = base_path / candidate
    try:
        base_resolved = base_path.resolve(strict=False)
        resolved = candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        return Artifact.unavailable(label, "not available: the path could not be resolved")
    if not resolved.is_relative_to(base_resolved):
        return Artifact.unavailable(
            label,
            "not available: the artifact is outside the run directory",
            path=str(candidate),
        )
    if not resolved.is_file():
        return Artifact.unavailable(
            label,
            f"not available: {resolved.name} was not published",
            path=str(resolved),
        )
    try:
        text = resolved.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return Artifact.unavailable(
            label,
            "not available: the artifact could not be read",
            path=str(resolved),
        )
    if len(text) > _MAX_ARTIFACT_CHARS:
        text = text[:_MAX_ARTIFACT_CHARS] + "\n\n[truncated for display]"
    return Artifact(label=label, path=str(resolved), text=text, note="")


def escape_markdown(text: str) -> str:
    """Escape HTML before Markdown rendering.

    The result is safe to pass to a Markdown renderer: ``<script>`` becomes
    literal text, while Markdown syntax such as headings and tables still
    renders. The dossier viewer also asks NiceGUI for client-side sanitization
    as defense in depth.
    """
    return html.escape(text, quote=False)


def _paper_view(paper: PaperResult, base: Path, run_id: str) -> PaperView:
    """Build one paper view from the result and its published dossier files."""
    paths = dict(paper.dossier_paths)
    markdown = _dossier_artifact(paths, "markdown", base, label=f"{paper.paper_id} dossier")
    json_artifact = _dossier_artifact(paths, "json", base, label=f"{paper.paper_id} JSON")
    validation = _dossier_artifact(
        paths,
        "validation",
        base,
        label=f"{paper.paper_id} validation",
    )
    executions = _dossier_artifact(
        paths,
        "executions",
        base,
        label=f"{paper.paper_id} executions",
    )
    return PaperView(
        paper_id=paper.paper_id,
        status=paper.status,
        validation_status=paper.validation_status,
        error=paper.error,
        dossier_paths=paths,
        markdown=markdown,
        json_artifact=json_artifact,
        validation=validation,
        checks=_checks_view(json_artifact),
        reasoning=build_reasoning_view(
            base / ".reasoning" / "papers" / f"{paper.paper_id}.json",
            base,
            label=f"{paper.paper_id} reasoning",
            expected_run_id=run_id,
            expected_paper_id=paper.paper_id,
        ),
        executions=build_executions_view(executions),
        sections_not_assessed=_sections_not_assessed(json_artifact),
        elapsed_ms=paper.elapsed_ms,
    )


def _dossier_artifact(
    paths: Mapping[str, str],
    key: str,
    base: Path,
    *,
    label: str,
) -> Artifact:
    """Resolve one dossier path, or mark the missing key as unavailable."""
    raw = paths.get(key)
    if raw is None or not raw.strip():
        return Artifact.unavailable(label, f"not available: no {key} dossier path was published")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    return read_artifact(candidate, base, label=label)


def _json_document(artifact: Artifact) -> dict[str, Any] | None:
    """Parse an artifact as a JSON object, or return ``None`` on any problem."""
    if artifact.text is None:
        return None
    try:
        document: object = json.loads(artifact.text)
    except json.JSONDecodeError:
        return None
    if not isinstance(document, dict):
        return None
    return cast(dict[str, Any], document)


def _checks_view(json_artifact: Artifact) -> ChecksView:
    """Extract the recorded execution status and check count from the dossier."""
    document = _json_document(json_artifact)
    if document is None:
        return ChecksView(execution_status=None, check_count=None, outcomes=())
    raw = document.get("data_code_check")
    if not isinstance(raw, dict):
        return ChecksView(execution_status=None, check_count=None, outcomes=())
    section = cast(dict[str, Any], raw)
    execution = section.get("execution_status")
    status = execution if isinstance(execution, str) else None
    checks = section.get("checks")
    check_list = cast(list[object], checks) if isinstance(checks, list) else None
    count = len(check_list) if check_list is not None else None
    raw_outcomes = section.get("outcomes")
    outcomes: list[str] = []
    if isinstance(raw_outcomes, list):
        for item in cast(list[object], raw_outcomes):
            if isinstance(item, str):
                outcomes.append(item)
    return ChecksView(execution_status=status, check_count=count, outcomes=tuple(outcomes))


def _sections_not_assessed(json_artifact: Artifact) -> tuple[str, ...]:
    """Read the sections a too-long (or failed) dossier could not assess."""
    document = _json_document(json_artifact)
    if document is None:
        return ()
    raw = document.get("sections_not_assessed")
    if not isinstance(raw, list):
        return ()
    return tuple(item for item in cast(list[object], raw) if isinstance(item, str))


def build_executions_view(artifact: Artifact) -> ExecutionsView:
    """Parse the published execution artifact into a bounded, read-only view.

    The artifact is a frozen JSON contract (``execution-artifact-v1``). Missing,
    unreadable, malformed, oversized, or unknown-schema input degrades to an
    unavailable view with an explicit note: no entry is guessed and no
    traceback is raised. Parsing uses only the standard library so this module
    keeps its dependency boundary.
    """
    if artifact.text is None:
        note = artifact.note.strip() or "not available"
        return ExecutionsView(available=False, note=note, entries=(), truncated=False)
    if len(artifact.text) > _MAX_ARTIFACT_CHARS:
        return _unavailable_executions(
            "not available: the executions artifact is too large to display"
        )
    try:
        document: object = json.loads(artifact.text)
    except (json.JSONDecodeError, RecursionError):
        return _unavailable_executions("not available: executions.json is not valid JSON")
    if not isinstance(document, dict):
        return _unavailable_executions("not available: executions.json is not a JSON object")
    return _executions_from_document(cast(Mapping[str, object], document))


def clip_output_lines(
    text: str,
    *,
    max_lines: int = _MAX_EXECUTION_OUTPUT_LINES,
) -> tuple[str, bool]:
    """Clip ``text`` to at most ``max_lines`` lines and report the clip.

    The returned flag is true only when lines were dropped, so a caller can add
    its own truncation note even when the source file never set one.
    """
    if max_lines < 1:
        raise ValueError("max_lines must be at least 1")
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text, False
    return "\n".join(lines[:max_lines]), True


def _unavailable_executions(note: str) -> ExecutionsView:
    """Build the empty view shown when the artifact cannot be trusted."""
    return ExecutionsView(available=False, note=note, entries=(), truncated=False)


def _executions_from_document(document: Mapping[str, object]) -> ExecutionsView:
    """Validate the artifact envelope before reading any entry."""
    schema = document.get("schema_version")
    if schema != _EXECUTIONS_SCHEMA_VERSION:
        if isinstance(schema, str):
            return _unavailable_executions(
                f"not available: unsupported executions schema version '{schema}'"
            )
        return _unavailable_executions(
            "not available: the executions artifact has no schema version"
        )
    truncated = document.get("truncated")
    if not isinstance(truncated, bool):
        return _unavailable_executions(
            "not available: the executions artifact has a malformed truncated flag"
        )
    raw_entries = document.get("executions")
    if not isinstance(raw_entries, list):
        return _unavailable_executions(
            "not available: the executions artifact has no executions list"
        )
    entries: list[ExecutionEntryView] = []
    for raw_entry in cast(list[object], raw_entries):
        entry = _execution_entry_view(raw_entry)
        if entry is None:
            return _unavailable_executions(
                "not available: the executions artifact contains a malformed entry"
            )
        entries.append(entry)
    return ExecutionsView(
        available=True,
        note="",
        entries=tuple(entries),
        truncated=truncated,
    )


def _execution_entry_view(raw_entry: object) -> ExecutionEntryView | None:
    """Validate and copy one entry, or return ``None`` when it is malformed."""
    if not isinstance(raw_entry, dict):
        return None
    entry = cast(Mapping[str, object], raw_entry)
    execution_id = entry.get("execution_id")
    command = entry.get("command")
    isolation_tier = entry.get("isolation_tier")
    outcome = entry.get("outcome")
    output = entry.get("output")
    file_name = entry.get("file")
    exit_code = entry.get("exit_code")
    duration_ms = entry.get("duration_ms")
    failure_class = entry.get("failure_class")
    output_truncated = entry.get("output_truncated")
    code = entry.get("code")
    code_truncated = entry.get("code_truncated")
    if not isinstance(execution_id, str) or not execution_id.strip():
        return None
    if not isinstance(command, str) or not isinstance(isolation_tier, str):
        return None
    if not isinstance(outcome, str) or outcome not in _EXECUTION_OUTCOMES:
        return None
    if not isinstance(output, str):
        return None
    if exit_code is not None and not _whole_int(exit_code):
        return None
    if not _whole_int(duration_ms):
        return None
    if failure_class is not None and not isinstance(failure_class, str):
        return None
    if not isinstance(output_truncated, bool) or not isinstance(code_truncated, bool):
        return None
    if file_name is not None and not isinstance(file_name, str):
        return None
    if code is not None and not isinstance(code, str):
        return None
    clipped_output, clipped = clip_output_lines(output)
    return ExecutionEntryView(
        execution_id=execution_id,
        name=_execution_name(file_name, command, execution_id),
        language=_execution_language(file_name, command),
        outcome=outcome,
        result_text=_execution_result_text(outcome, exit_code, duration_ms, failure_class),
        command=command,
        isolation_tier=isolation_tier,
        exit_code=exit_code,
        duration_ms=duration_ms,
        failure_class=failure_class,
        output=clipped_output,
        output_truncated=output_truncated or clipped,
        code=code,
        code_truncated=code_truncated,
    )


def _whole_int(value: object) -> TypeGuard[int]:
    """Whether ``value`` is an integer but not a boolean."""
    return isinstance(value, int) and not isinstance(value, bool)


def _execution_name(file_name: str | None, command: str, execution_id: str) -> str:
    """Pick the display name: file, then command, then execution id."""
    if file_name is not None and file_name.strip():
        return file_name
    if command.strip():
        return command
    return execution_id


def _execution_language(file_name: str | None, command: str) -> str:
    """Map the executed path extension to a code language, else plain text."""
    candidate = file_name if file_name is not None and file_name.strip() else command
    suffix = Path(candidate).suffix.lower()
    if suffix == ".py":
        return "python"
    if suffix == ".r":
        return "r"
    return "text"


def _execution_result_text(
    outcome: str,
    exit_code: int | None,
    duration_ms: int,
    failure_class: str | None,
) -> str:
    """Build the one-line result shown while the entry stays collapsed.

    A timeout or size-cap may leave the exit code unrecorded; the view says so
    instead of inventing a zero exit.
    """
    exit_text = "no exit code" if exit_code is None else f"exit {exit_code}"
    if outcome == "succeeded":
        return f"succeeded · {exit_text} · {duration_ms} ms"
    reason = (
        failure_class.strip() if failure_class is not None and failure_class.strip() else exit_text
    )
    return f"failed · {reason} · {duration_ms} ms"


def _optional_run_values(run_log: Artifact) -> tuple[str | None, str | None]:
    """Read cost and vision from ``run_log.json`` when the artifact records them.

    This slice does not publish a run log, so both values normally stay
    ``None`` and render as "not available". A measured zero is displayed as
    zero; a missing value is never replaced by one.
    """
    document = _json_document(run_log)
    if document is None:
        return None, None
    cost: str | None = None
    for key in ("cost_usd", "total_cost_usd"):
        value = document.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            cost = f"{float(value):.4f} USD"
            break
    vision: str | None = None
    enabled = document.get("vision_enabled")
    if isinstance(enabled, bool):
        vision = "enabled" if enabled else "disabled"
    return cost, vision


def _debug_paths(base: Path) -> tuple[str, ...]:
    """Return existing debug artifact paths only; their content is not read."""
    try:
        resolved = base.resolve(strict=False)
    except (OSError, RuntimeError):
        return ()
    return tuple(
        str(resolved / name)
        for name in ("debug.json", "debug.jsonl")
        if (resolved / name).is_file()
    )


def _run_status(result: RunResult) -> str:
    """Map a user stop, the papers, and the exit code to the run status."""
    if result.stop_reason == STOPPED_BY_USER:
        return "stopped"
    failed = [paper for paper in result.papers if paper.status != "ok"]
    if not failed and result.exit_code == 0:
        return "complete"
    if failed and len(failed) == len(result.papers):
        return "failed"
    if failed:
        return "partial"
    # An inconsistent result: every paper is ok but the service returned a
    # non-zero exit code. Report the run as failed rather than claiming success.
    return "failed"


def _text_attribute(error: BaseException, name: str) -> str:
    """Read an optional non-empty string attribute from an exception."""
    value = getattr(error, name, None)
    return value.strip() if isinstance(value, str) else ""


__all__ = [
    "LIVE_EVENT_CAP",
    "STOPPED_BY_USER",
    "Artifact",
    "ChecksView",
    "ConfigField",
    "ConfigProviderView",
    "ConfigRoleView",
    "ConfigStore",
    "ConfigSummary",
    "ErrorView",
    "ExecutionEntryView",
    "ExecutionsView",
    "PaperView",
    "ReasoningCallView",
    "ReasoningView",
    "ReviewServiceLike",
    "RunHistory",
    "RunHistoryEntry",
    "RunOptions",
    "RunSession",
    "RunView",
    "ServiceFactory",
    "UiState",
    "build_config_summary",
    "build_executions_view",
    "build_reasoning_view",
    "build_run_view",
    "clip_output_lines",
    "escape_markdown",
    "format_elapsed_ms",
    "read_artifact",
    "run_display_name",
    "vision_configuration_problem",
]
