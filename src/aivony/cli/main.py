"""Typer command line: doctor, plan, and review.

The commands are thin wrappers over the service layer. Exit codes are 0 for a
complete run, 2 for configuration or preflight errors, 3 when any paper failed,
and 4 when a dossier failed validation.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any

import typer

from aivony.service import (
    AivonyError,
    ConfigError,
    DoctorReport,
    PlanReport,
    ReviewService,
    RunResult,
    doctor,
    load_app_config,
    plan,
    validate_app_config,
)

from .output import emit_json, print_error, progress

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
) -> None:
    """Inventory papers and estimate calls and tokens without a model call."""
    try:
        config = load_app_config()
        report = plan(folder, manifest, config)
    except AivonyError as error:
        print_error(error, as_json=as_json)
        raise typer.Exit(code=error.exit_code) from None

    if as_json:
        emit_json(_plan_payload(report))
    else:
        for paper in report.papers:
            typer.echo(f"paper: {paper.paper_id} ({paper.path})")
            typer.echo(f"  files: {len(paper.files)}")
            typer.echo(f"  missing: {_join(paper.missing)}")
            typer.echo(f"  quarantined: {_join(paper.quarantined)}")
            typer.echo(f"  held: {_join(paper.held)}")
            typer.echo(f"  detected code: {'yes' if paper.detected_code else 'no'}")
            typer.echo(f"  execution available: {'yes' if paper.execution_available else 'no'}")
            typer.echo(f"  estimated calls: {paper.estimated_calls}")
            typer.echo(f"  estimated tokens: {paper.estimated_tokens}")
        typer.echo(
            f"total: {report.estimated_calls} calls, {report.estimated_tokens} tokens, "
            f"cost unavailable ({report.cost_note})"
        )
        for warning in report.warnings:
            typer.echo(f"warning: {warning}", err=True)
    raise typer.Exit(code=0)


@app.command(name="review")
def review_command(
    folder: Annotated[
        Path,
        typer.Argument(help="Collection root or single paper folder."),
    ],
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
        service = ReviewService(
            config,
            mock=mock,
            allow_in_repo=allow_in_repo,
            manifest=manifest,
            out=out_arg,
            debug=debug,
        )
        resolved_out = service.resolve_out(folder)
        progress(f"reviewing {folder} -> {resolved_out}")
        result = service.start(folder)
    except AivonyError as error:
        print_error(error, as_json=as_json, debug=debug)
        raise typer.Exit(code=error.exit_code) from None
    except Exception as error:  # noqa: BLE001 - never leak a traceback by default
        print_error(error, as_json=as_json, debug=debug)
        raise typer.Exit(code=1) from None

    if as_json:
        emit_json(_run_payload(result))
    else:
        typer.echo(f"run: {result.run_id}")
        typer.echo(f"output: {result.out_dir}")
        for paper in result.papers:
            detail = f" ({paper.error})" if paper.error else ""
            typer.echo(
                f"paper {paper.paper_id}: {paper.status}, "
                f"validation {paper.validation_status}{detail}"
            )
            validation_path = paper.dossier_paths.get("validation")
            if paper.validation_status == "validation_failed" and validation_path is not None:
                typer.echo(f"  validation: {validation_path}")
        typer.echo(f"exit code: {result.exit_code}")
    if debug:
        out_dir = Path(result.out_dir)
        progress(f"debug log: {out_dir / 'debug.jsonl'}")
        progress(f"debug json: {out_dir / 'debug.json'}")
    raise typer.Exit(code=result.exit_code)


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
            }
            for paper in report.papers
        ],
        "estimated_calls": report.estimated_calls,
        "estimated_tokens": report.estimated_tokens,
        "estimated_cost_usd": report.estimated_cost_usd,
        "cost_note": report.cost_note,
        "warnings": report.warnings,
    }


def _run_payload(result: RunResult) -> dict[str, Any]:
    """Serialize a run result for ``--json``."""
    return {
        "ok": result.exit_code == 0,
        "run_id": result.run_id,
        "out_dir": result.out_dir,
        "exit_code": result.exit_code,
        "papers": [
            {
                "paper_id": paper.paper_id,
                "status": paper.status,
                "validation_status": paper.validation_status,
                "dossier_paths": paper.dossier_paths,
                "error": paper.error,
            }
            for paper in result.papers
        ],
        "errors": result.errors,
    }


def _join(values: list[str]) -> str:
    """Join a list for human output, or mark it empty."""
    return ", ".join(values) if values else "-"


__all__ = ["app", "doctor_command", "plan_command", "review_command"]
