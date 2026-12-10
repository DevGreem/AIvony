"""Typer command line: doctor, plan, and review.

The commands are thin wrappers over the service layer. Exit codes are 0 for a
complete run, 2 for configuration or preflight errors, 3 when any paper failed,
and 4 when a dossier failed validation.
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

from aivony.service import (
    AivonyError,
    ConfigError,
    DoctorReport,
    PlanReport,
    ReleaseHeldService,
    ReleaseResult,
    ReviewService,
    RunResult,
    doctor,
    load_app_config,
    plan,
    validate_app_config,
)
from aivony.ui import (
    DesktopStartError,
    DesktopUnavailable,
    UiUnavailable,
    load_desktop_runner,
    load_runner,
)

from .output import emit_json, format_elapsed_ms, print_error, progress

if TYPE_CHECKING:
    from aivony.ui.state import ConfigStore, RunHistory

DEFAULT_OUT_ROOT: Path = Path.home() / ".aivony" / "out"

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Evidence-traced review of scientific papers.",
)


@app.command(name="doctor")
def doctor_command(
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Write one JSON document to stdout."),
    ] = False,
    mock: Annotated[
        bool,
        typer.Option("--mock", help="Check recorded responses; no key needed."),
    ] = False,
    no_probe: Annotated[
        bool,
        typer.Option("--no-probe", help="Skip the capability probe."),
    ] = False,
) -> None:
    """Check Python, packages, keys, capabilities, and output writability."""
    try:
        config = load_app_config()
        out_root = DEFAULT_OUT_ROOT if config.out_root is None else Path(config.out_root)
        report = doctor(config, out_root, mock=mock, no_probe=no_probe)
    except AivonyError as error:
        print_error(error, as_json=as_json)
        raise typer.Exit(code=error.exit_code) from None

    if as_json:
        emit_json(_doctor_payload(report))
    else:
        for check in report.checks:
            status = "ok" if check.ok else "FAIL"
            typer.echo(f"[{status}] {check.name}: {check.detail}")
            if not check.ok and check.fix:
                typer.echo(f"       fix: {check.fix}")
        typer.echo("ready" if report.ok else "not ready")
    raise typer.Exit(code=0 if report.ok else 2)


@app.command(name="plan")
def plan_command(
    folder: Annotated[
        Path,
        typer.Argument(help="Collection root or single paper folder."),
    ],
    manifest: Annotated[
        Path | None,
        typer.Option("--manifest", help="Explicit sources.csv manifest."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Write one JSON document to stdout."),
    ] = False,
    resolve: Annotated[
        bool,
        typer.Option(
            "--resolve",
            help="Preview the in-scope identifiers the resolver would attempt.",
        ),
    ] = False,
) -> None:
    """Inventory papers and estimate calls and tokens without a model call."""
    try:
        config = load_app_config()
        report = plan(folder, manifest, config, resolve=resolve)
    except AivonyError as error:
        print_error(error, as_json=as_json)
        raise typer.Exit(code=error.exit_code) from None

    if as_json:
        emit_json(_plan_payload(report))
    else:
        for paper in report.papers:
            typer.echo(f"paper: {paper.paper_id} ({paper.path})")
            typer.echo(f"  files: {len(paper.files)}")
            typer.echo(f"  pages by file: {_pages_by_file(paper.pages_by_file)}")
            typer.echo(f"  missing: {_join(paper.missing)}")
            typer.echo(f"  quarantined: {_join(paper.quarantined)}")
            typer.echo(f"  held: {_join(paper.held)}")
            typer.echo(f"  detected code: {'yes' if paper.detected_code else 'no'}")
            typer.echo(f"  execution available: {'yes' if paper.execution_available else 'no'}")
            if report.resolve_enabled:
                typer.echo(f"  resource identifiers: {_join(paper.resource_identifiers)}")
            typer.echo(f"  estimated calls: {paper.estimated_calls}")
            typer.echo(f"  estimated tokens: {paper.estimated_tokens}")
        note = report.cost_note
        if report.resolve_enabled:
            typer.echo("resolution: enabled (identifiers previewed; no fetch performed)")
        else:
            typer.echo("resolution: disabled")
        if report.estimated_cost_usd is None:
            cost = "cost unavailable"
            # Avoid repeating the prefix the service already put in the note.
            if note.startswith("cost unavailable"):
                note = note.removeprefix("cost unavailable").lstrip(": ")
        else:
            cost = f"estimated cost ${report.estimated_cost_usd:.4f}"
        typer.echo(
            f"total: {report.estimated_calls} calls, {report.estimated_tokens} tokens, "
            f"{cost} ({note})"
        )
        for warning in report.warnings:
            typer.echo(f"warning: {warning}", err=True)
    raise typer.Exit(code=0)


@app.command(name="review")
def review_command(
    folder: Annotated[
        Path | None,
        typer.Argument(help="Collection root or single paper folder."),
    ] = None,
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help=(
                "Output run directory (must not exist). Defaults to "
                "<out_root>/<folder>-<timestamp>-<hex>."
            ),
        ),
    ] = None,
    name: Annotated[
        str | None,
        typer.Option(
            "--name",
            help="Optional human label for the run (at most 80 characters).",
        ),
    ] = None,
    manifest: Annotated[
        Path | None,
        typer.Option("--manifest", help="Explicit sources.csv manifest."),
    ] = None,
    allow_in_repo: Annotated[
        bool,
        typer.Option("--allow-in-repo", help="Allow an output directory inside the git root."),
    ] = False,
    mock: Annotated[
        bool,
        typer.Option("--mock", help="Replay recorded responses; no key needed."),
    ] = False,
    no_checks: Annotated[
        bool,
        typer.Option(
            "--no-checks",
            help="Disable deterministic data checks and record them as not run.",
        ),
    ] = False,
    no_cache: Annotated[
        bool,
        typer.Option(
            "--no-cache",
            help=(
                "Bypass the response cache: every request goes to the provider and "
                "nothing is read from or written to the cache."
            ),
        ),
    ] = False,
    vision: Annotated[
        bool,
        typer.Option(
            "--vision",
            help=(
                "Enable demand-driven figure transcription with the configured "
                "vision role. Off by default."
            ),
        ),
    ] = False,
    no_vision: Annotated[
        bool,
        typer.Option(
            "--no-vision",
            help="Explicitly refuse vision and record the refusal.",
        ),
    ] = False,
    allow_exec: Annotated[
        bool,
        typer.Option(
            "--allow-exec",
            help=(
                "Consent to run the paper's visible code in the bounded sandbox. "
                "Off by default; run_code is only offered with this flag."
            ),
        ),
    ] = False,
    no_exec: Annotated[
        bool,
        typer.Option(
            "--no-exec",
            help="Explicitly refuse code execution and record the refusal.",
        ),
    ] = False,
    resolve: Annotated[
        bool,
        typer.Option(
            "--resolve",
            help=(
                "Enable the allowlisted resolver for public datasets, code, or records "
                "the paper cites. Off by default; no network request is made without it."
            ),
        ),
    ] = False,
    no_resolve: Annotated[
        bool,
        typer.Option(
            "--no-resolve",
            help="Explicitly keep the resource resolver disabled.",
        ),
    ] = False,
    resume: Annotated[
        Path | None,
        typer.Option(
            "--resume",
            help="Continue an existing run directory; --out cannot be combined with it.",
        ),
    ] = None,
    on_too_long: Annotated[
        str | None,
        typer.Option(
            "--on-too-long",
            help="Policy for a paper that exceeds the reviewer context: ask, stop, summarize.",
        ),
    ] = None,
    max_requests: Annotated[
        int | None,
        typer.Option(
            "--max-requests",
            help="Override the configured max_requests for this run.",
        ),
    ] = None,
    budget_usd: Annotated[
        float | None,
        typer.Option(
            "--budget-usd",
            help="Override the configured budget_usd for this run.",
        ),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Write one JSON document to stdout."),
    ] = False,
    debug: Annotated[
        bool,
        typer.Option(
            "--debug",
            help="Write debug.jsonl and a readable debug.json with pipeline events.",
        ),
    ] = False,
) -> None:
    """Review every paper and publish one dossier pair per paper."""
    try:
        if allow_exec and no_exec:
            raise ConfigError(
                "--allow-exec and --no-exec cannot be combined",
                cause="execution consent is a single choice",
                fix="pass one of the two flags, or omit both to keep execution disabled",
            )
        if vision and no_vision:
            raise ConfigError(
                "--vision and --no-vision cannot be combined",
                cause="the vision toggle is a single choice",
                fix="pass one of the two flags, or omit both to keep vision off",
            )
        if resolve and no_resolve:
            raise ConfigError(
                "--resolve and --no-resolve cannot be combined",
                cause="the resolver toggle is a single choice",
                fix="pass one of the two flags, or omit both to keep resolution off",
            )
        execution_consent = "allowed" if allow_exec else "refused" if no_exec else None
        resolution_requested = True if resolve else False if no_resolve else None
        vision_enabled = vision
        config = load_app_config()
        problems = validate_app_config(config)
        if problems:
            raise ConfigError(
                "the configuration is incomplete",
                cause="; ".join(problems),
                fix="run 'aivony doctor' and fix every reported problem",
            )
        # An empty shell variable arrives as `--out ""` and Typer turns it into
        # `.`; both mean "no explicit directory" and fall back to the service
        # default. A real subdirectory such as `./run` is kept.
        out_arg = None if out is None or str(out) in {"", "."} else out
        service_kwargs: dict[str, object] = {
            "mock": mock,
            "allow_in_repo": allow_in_repo,
            "manifest": manifest,
            "out": out_arg,
            "debug": debug,
        }
        # Keep the plain constructor call for the default path: tests and the UI
        # inject a factory with the original keyword set. The resilience flags
        # are only added when the user actually passes one.
        if resume is not None:
            service_kwargs["resume"] = resume
        if name is not None:
            service_kwargs["name"] = name
        if on_too_long is not None:
            service_kwargs["too_long_policy"] = on_too_long
        if max_requests is not None:
            service_kwargs["max_requests"] = max_requests
        if budget_usd is not None:
            service_kwargs["budget_usd"] = budget_usd
        if execution_consent is not None:
            service_kwargs["execution_consent"] = execution_consent
        if resolution_requested is not None:
            service_kwargs["resolve_enabled"] = resolution_requested
        if no_cache:
            service_kwargs["no_cache"] = True
        service_kwargs["vision_enabled"] = vision_enabled
        service = ReviewService(config, **service_kwargs)  # pyright: ignore[reportArgumentType]
        resolved_out = service.resolve_out(folder)
        source = folder if folder is not None else f"resumed {resolved_out}"
        progress(f"reviewing {source} -> {resolved_out}")
        result = service.start(
            folder,
            checks_enabled=not no_checks,
            execution_consent=execution_consent,
        )
    except AivonyError as error:
        print_error(error, as_json=as_json, debug=debug)
        raise typer.Exit(code=error.exit_code) from None
    except Exception as error:  # noqa: BLE001 - never leak a traceback by default
        print_error(error, as_json=as_json, debug=debug)
        raise typer.Exit(code=1) from None

    if as_json:
        emit_json(_run_payload(result))
    else:
        run_label = result.run_id if result.name is None else f"{result.name} ({result.run_id})"
        typer.echo(f"run: {run_label}")
        typer.echo(f"output: {result.out_dir}")
        typer.echo(f"checks: {'enabled' if result.checks_enabled else 'disabled (--no-checks)'}")
        typer.echo(f"vision: {'enabled' if result.vision_enabled else 'disabled'}")
        typer.echo(f"resolution: {'enabled' if result.resolve_enabled else 'disabled'}")
        typer.echo(f"too-long policy: {result.too_long_policy}")
        isolation = result.isolation_tier.value
        typer.echo(f"execution: {result.execution_consent} (isolation tier: {isolation})")
        if result.execution_consent == "allowed" and isolation == "process":
            typer.echo(
                "  warning: process isolation is not a security boundary; "
                "network access is best-effort off"
            )
        typer.echo(f"cache hits: {result.cache_hits}")
        if result.stop_reason is not None:
            typer.echo(f"stop reason: {result.stop_reason}")
        for paper in result.papers:
            detail = f" ({paper.error})" if paper.error else ""
            paper_time = (
                "time unavailable"
                if paper.elapsed_ms is None
                else format_elapsed_ms(paper.elapsed_ms)
            )
            typer.echo(
                f"paper {paper.paper_id}: {paper.status}, "
                f"validation {paper.validation_status}{detail}, {paper_time}"
            )
            validation_path = paper.dossier_paths.get("validation")
            if paper.validation_status == "validation_failed" and validation_path is not None:
                typer.echo(f"  validation: {validation_path}")
        typer.echo(f"run time: {format_elapsed_ms(result.elapsed_ms)}")
        for label, key in (
            ("index", "index"),
            ("collection summary", "collection_summary"),
            ("run log", "run_log"),
        ):
            artifact_path = result.artifacts.get(key)
            if artifact_path is not None:
                typer.echo(f"{label}: {artifact_path}")
        typer.echo(f"exit code: {result.exit_code}")
    if result.resume_command is not None:
        progress(f"resume: {result.resume_command}")
    if debug:
        out_dir = Path(result.out_dir)
        progress(f"debug log: {out_dir / 'debug.jsonl'}")
        progress(f"debug json: {out_dir / 'debug.json'}")
    raise typer.Exit(code=result.exit_code)


@app.command(name="release-held")
def release_held_command(
    run: Annotated[
        Path,
        typer.Option("--run", help="Run directory or run ID under the output root."),
    ],
    held: Annotated[
        str | None,
        typer.Option("--held", help="Held record ID to release, for example H1."),
    ] = None,
    span: Annotated[
        str | None,
        typer.Option("--span", help="Held span ID to release, for example S7."),
    ] = None,
    actor: Annotated[
        str | None,
        typer.Option("--actor", help="Who makes the release decision."),
    ] = None,
    reason: Annotated[
        str | None,
        typer.Option("--reason", help="Why the record is released."),
    ] = None,
    as_json: Annotated[
        bool,
        typer.Option("--json", help="Write one JSON document to stdout."),
    ] = False,
    debug: Annotated[
        bool,
        typer.Option("--debug", help="Append release events to debug.jsonl."),
    ] = False,
) -> None:
    """Release one held page or span and re-review only its paper."""
    try:
        config = load_app_config()
        service = ReleaseHeldService(config, debug=debug)
        result = service.release(
            run,
            held=held,
            span=span,
            actor=actor,
            reason=reason,
        )
    except AivonyError as error:
        print_error(error, as_json=as_json, debug=debug)
        raise typer.Exit(code=error.exit_code) from None
    except Exception as error:  # noqa: BLE001 - never leak a traceback by default
        print_error(error, as_json=as_json, debug=debug)
        raise typer.Exit(code=1) from None

    if as_json:
        emit_json(_release_payload(result))
    else:
        target = f"held {result.held_id}" if result.held_id else f"span {result.span_id}"
        typer.echo(f"run: {result.run_id}")
        if result.paper_id is not None:
            typer.echo(f"paper: {result.paper_id}")
        typer.echo(f"release: {target}")
        typer.echo(f"decision: {result.decision}")
        if result.old_manifest_hash is not None or result.new_manifest_hash is not None:
            version = "" if result.version is None else f" (version {result.version})"
            typer.echo(
                f"manifest: {result.old_manifest_hash or '-'} -> "
                f"{result.new_manifest_hash or '-'}{version}"
            )
        if result.reason is not None:
            typer.echo(f"reason: {result.reason}")
        dossier = result.dossier_paths.get("json")
        if dossier is not None:
            typer.echo(f"dossier: {dossier}")
    raise typer.Exit(code=result.exit_code)


def _load_config_store() -> ConfigStore | None:
    """Import the real configuration store for the Settings page.

    The backend lives in the service package, which the UI never imports. The
    import is deliberately lazy: the core install and every command work while
    that module is absent, and the Settings page then renders its unavailable
    state instead of failing the server.
    """
    try:
        module = importlib.import_module("aivony.service.config_io")
    except ModuleNotFoundError as error:
        if error.name != "aivony.service.config_io":
            raise
        return None
    store_factory = getattr(module, "DefaultConfigStore", None)
    if store_factory is None:
        return None
    store: ConfigStore = store_factory()
    return store


def _load_history() -> RunHistory | None:
    """Import the published-run reader for the Runs page.

    The reader lives in the service package and never opens SQLite. As with the
    settings backend, the import is lazy so the UI can start without it and
    fall back to the runs started in this process only.
    """
    try:
        module = importlib.import_module("aivony.service.history")
    except ModuleNotFoundError as error:
        if error.name != "aivony.service.history":
            raise
        return None
    history_factory = getattr(module, "DefaultRunHistory", None)
    if history_factory is None:
        return None
    history: RunHistory = history_factory()
    return history


@app.command(name="ui")
def ui_command(
    port: Annotated[
        int,
        typer.Option(
            "--port",
            help="Local port to bind; 0 chooses a free port.",
        ),
    ] = 0,
    no_open: Annotated[
        bool,
        typer.Option("--no-open", help="Start the server without opening a browser."),
    ] = False,
    host: Annotated[
        str,
        typer.Option(
            "--host",
            help="Bind address. Keep the default 127.0.0.1 for local-only use.",
        ),
    ] = "127.0.0.1",
) -> None:
    """Start the optional local browser UI and print its one-time URL."""
    try:
        runner = load_runner()
    except UiUnavailable as error:
        typer.echo(f"Problem: {error}", err=True)
        typer.echo(
            'Fix: install the optional UI extra with "uv sync --extra ui" '
            "or \"pip install -e '.[ui]'\".",
            err=True,
        )
        raise typer.Exit(code=2) from None

    if not host.strip():
        typer.echo("Problem: --host cannot be empty", err=True)
        typer.echo("Fix: keep 127.0.0.1 or pass a local bind address", err=True)
        raise typer.Exit(code=2)
    if port < 0 or port > 65535:
        typer.echo(f"Problem: port {port} is out of range", err=True)
        typer.echo("Fix: pass --port 0 for a free port or a value between 1 and 65535", err=True)
        raise typer.Exit(code=2)

    try:
        load_app_config()
    except AivonyError as error:
        print_error(error)
        raise typer.Exit(code=error.exit_code) from None

    config_store: ConfigStore | None = _load_config_store()
    history: RunHistory | None = _load_history()

    def factory(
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
    ) -> ReviewService:
        """Build the service from the configuration on disk for this run.

        Reloading here makes a saved, imported, or reset configuration take
        effect on the next run without restarting the server.
        """
        return ReviewService(
            load_app_config(),
            mock=mock,
            allow_in_repo=allow_in_repo,
            manifest=manifest,
            out=out,
            debug=debug,
            name=name,
            no_cache=no_cache,
            execution_consent=execution_consent,
            vision_enabled=vision_enabled,
            resolve_enabled=resolve_enabled,
            too_long_policy=too_long_policy,
        )

    try:
        runner(
            factory=factory,
            config_store=config_store,
            history=history,
            host=host.strip(),
            port=port,
            open_browser=not no_open,
        )
    except KeyboardInterrupt:
        raise typer.Exit(code=130) from None
    except OSError as error:
        typer.echo(f"Problem: cannot start the local UI: {error}", err=True)
        typer.echo("Fix: choose another --port or --host", err=True)
        raise typer.Exit(code=2) from None


@app.command(name="desktop")
def desktop_command(
    port: Annotated[
        int,
        typer.Option(
            "--port",
            help="Local port to bind; 0 chooses a free port.",
        ),
    ] = 0,
    no_open: Annotated[
        bool,
        typer.Option(
            "--no-open",
            help="Start the local server without opening the native window.",
        ),
    ] = False,
) -> None:
    """Serve the local browser UI and open it in an optional native window."""
    try:
        # The browser UI owns the server and every screen. Verify its extra
        # before spawning it; the desktop extra is checked once its URL exists.
        _ = load_runner()
        runner = load_desktop_runner()
    except UiUnavailable as error:
        typer.echo(f"Problem: {error}", err=True)
        typer.echo(
            'Fix: install the optional UI extra with "uv sync --extra ui" '
            "or \"pip install -e '.[ui]'\".",
            err=True,
        )
        raise typer.Exit(code=2) from None

    if port < 0 or port > 65535:
        typer.echo(f"Problem: port {port} is out of range", err=True)
        typer.echo("Fix: pass --port 0 for a free port or a value between 1 and 65535", err=True)
        raise typer.Exit(code=2)

    try:
        runner(host="127.0.0.1", port=port, open_window=not no_open)
    except DesktopUnavailable as error:
        typer.echo(f"Problem: {error}", err=True)
        typer.echo(
            'Fix: install the desktop extra with "uv sync --extra ui --extra desktop" '
            "or \"pip install -e '.[ui,desktop]'\".",
            err=True,
        )
        typer.echo('Fix: use "aivony ui" to open the same UI in a browser.', err=True)
        raise typer.Exit(code=2) from None
    except DesktopStartError as error:
        typer.echo(f"Problem: {error}", err=True)
        typer.echo(
            'Fix: run "aivony ui" to see the server error, or pass another --port.',
            err=True,
        )
        raise typer.Exit(code=2) from None
    except KeyboardInterrupt:
        raise typer.Exit(code=130) from None
    except OSError as error:
        typer.echo(f"Problem: cannot start the local UI: {error}", err=True)
        typer.echo("Fix: choose another --port.", err=True)
        raise typer.Exit(code=2) from None


def _doctor_payload(report: DoctorReport) -> dict[str, Any]:
    """Serialize a doctor report for ``--json``."""
    return {
        "ok": report.ok,
        "checks": [
            {
                "name": check.name,
                "ok": check.ok,
                "detail": check.detail,
                "fix": check.fix,
            }
            for check in report.checks
        ],
    }


def _plan_payload(report: PlanReport) -> dict[str, Any]:
    """Serialize a plan report for ``--json``."""
    return {
        "ok": True,
        "papers": [
            {
                "paper_id": paper.paper_id,
                "path": paper.path,
                "files": paper.files,
                "missing": paper.missing,
                "quarantined": paper.quarantined,
                "held": paper.held,
                "detected_code": paper.detected_code,
                "execution_available": paper.execution_available,
                "estimated_calls": paper.estimated_calls,
                "estimated_tokens": paper.estimated_tokens,
                "pages_by_file": paper.pages_by_file,
                "estimated_cost_usd": paper.estimated_cost_usd,
                "resource_identifiers": paper.resource_identifiers,
            }
            for paper in report.papers
        ],
        "estimated_calls": report.estimated_calls,
        "estimated_tokens": report.estimated_tokens,
        "estimated_cost_usd": report.estimated_cost_usd,
        "cost_note": report.cost_note,
        "warnings": report.warnings,
        "resolve_enabled": report.resolve_enabled,
    }


def _release_payload(result: ReleaseResult) -> dict[str, Any]:
    """Serialize a release result for ``--json``."""
    return {
        "ok": result.exit_code == 0,
        "run_id": result.run_id,
        "out_dir": result.out_dir,
        "paper_id": result.paper_id,
        "held_id": result.held_id,
        "span_id": result.span_id,
        "decision": result.decision,
        "old_manifest_hash": result.old_manifest_hash,
        "new_manifest_hash": result.new_manifest_hash,
        "version": result.version,
        "prior_dossier_hash": result.prior_dossier_hash,
        "dossier_paths": result.dossier_paths,
        "artifacts": result.artifacts,
        "reason": result.reason,
        "exit_code": result.exit_code,
    }


def _run_payload(result: RunResult) -> dict[str, Any]:
    """Serialize a run result for ``--json``."""
    return {
        "ok": result.exit_code == 0,
        "run_id": result.run_id,
        "name": result.name,
        "elapsed_ms": result.elapsed_ms,
        "out_dir": result.out_dir,
        "checks_enabled": result.checks_enabled,
        "vision_enabled": result.vision_enabled,
        "resolve_enabled": result.resolve_enabled,
        "too_long_policy": result.too_long_policy,
        "execution_consent": result.execution_consent,
        "isolation_tier": result.isolation_tier.value,
        "cache_hits": result.cache_hits,
        "stop_reason": result.stop_reason,
        "resume_command": result.resume_command,
        "exit_code": result.exit_code,
        "artifacts": result.artifacts,
        "papers": [
            {
                "paper_id": paper.paper_id,
                "status": paper.status,
                "validation_status": paper.validation_status,
                "dossier_paths": paper.dossier_paths,
                "error": paper.error,
                "elapsed_ms": paper.elapsed_ms,
            }
            for paper in result.papers
        ],
        "errors": result.errors,
    }


def _join(values: list[str]) -> str:
    """Join a list for human output, or mark it empty."""
    return ", ".join(values) if values else "-"


def _pages_by_file(pages: dict[str, int]) -> str:
    """Show the page count per PDF for human output, or mark it empty."""
    if not pages:
        return "-"
    return ", ".join(f"{name}: {count}" for name, count in sorted(pages.items()))


__all__ = [
    "app",
    "desktop_command",
    "doctor_command",
    "plan_command",
    "release_held_command",
    "review_command",
    "ui_command",
]
