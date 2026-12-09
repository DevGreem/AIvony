"""The per-paper review pipeline: run manifest, events, and isolated publish.

One run resolves the output and data roots, takes the run lock, writes the
provenance manifest, and then reviews every paper independently. A paper that
fails the pipeline or the linter becomes a failed system record while the other
papers are still published. The service never produces an index, a collection
summary, or a run log.
"""

from __future__ import annotations

import os
import secrets
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import aivony.policy as policy_module
from aivony import __version__
from aivony.classify import PageManifests, classify_pages
from aivony.ingest import PaperFolder, ingest_files, persist_visible
from aivony.inspect import apply_checks, not_run_checks, run_checks
from aivony.llm import (
    LLMClient,
    ProviderConfigError,
    ProviderKeyError,
    load_mock_responses,
    make_client,
    resolve_provider,
    validate_capabilities,
)
from aivony.parse import ParsedDocument, parse_folder
from aivony.policy import POLICY_VERSION
from aivony.render import PlaceholderResolver, dossier_json, render_dossier
from aivony.review import (
    PROMPT_VERSION,
    classify_types,
    extract_claims,
    failure_dossier,
    review_paper,
    synthesize,
)
from aivony.store import (
    Database,
    LockError,
    Repository,
    RunPaths,
    UnsafePathError,
    compute_file_hashes,
    prepare_run,
    publish_dossier,
    release_lock,
    write_validation,
)
from aivony.types import (
    SCHEMA_VERSION,
    AppConfig,
    CheckResult,
    Claim,
    DerivedValue,
    DossierRecord,
    EvidenceCandidate,
    ExcludedFile,
    LLMCall,
    PageQuality,
    PaperRecord,
    PaperStatus,
    RunManifest,
    RunStatus,
    Span,
)
from aivony.validate import lint, repair

from .config import config_hash
from .debug_log import DebugLog
from .errors import PreflightError
from .preflight import REQUIRED_ROLES, mock_responses_path

_EXECUTION_CONSENT = "disabled"
_TOO_LONG_POLICY = "stop"
_VALIDATION_FAILED = "validation_failed"
_CHECKS_DISABLED_NOTE = (
    "Deterministic data checks were disabled with --no-checks; every recorded check "
    "is not_run with reason user_disabled."
)
_DEFAULT_AIVONY_ROOT: Path = Path.home() / ".aivony"
_DEFAULT_OUT_ROOT: Path = _DEFAULT_AIVONY_ROOT / "out"
_RUN_ID_ATTEMPTS = 16


@dataclass(frozen=True, slots=True)
class PaperResult:
    """The published (or failed) outcome of one paper."""

    paper_id: str
    status: str
    validation_status: str
    dossier_paths: dict[str, str]
    error: str | None = None


@dataclass(frozen=True, slots=True)
class RunResult:
    """The outcome of one review run and its exit code."""

    run_id: str
    out_dir: str
    papers: list[PaperResult]
    exit_code: int
    errors: list[str]
    checks_enabled: bool = True


class _CallRecorder:
    """Persist each attempt with the run and paper it belongs to.

    Pipeline requests do not always carry ``run_id`` or ``paper_id``. The
    recorder stamps them before the store write so per-paper cost aggregation
    and the run log can attribute every attempt. It is also the only model-call
    sink, so the store row and the debug event cannot diverge.
    """

    def __init__(
        self,
        repository: Repository,
        run_id: str,
        debug_log: DebugLog | None = None,
    ) -> None:
        self._repository: Repository = repository
        self._run_id: str = run_id
        self._debug_log: DebugLog | None = debug_log
        self._paper_id: str | None = None

    def begin_paper(self, paper_id: str) -> None:
        """Attribute calls emitted until the next paper to ``paper_id``."""
        self._paper_id = paper_id

    def __call__(self, call: LLMCall) -> None:
        """Store one attempt with resolved identifiers and log it when enabled."""
        stamped = call.model_copy(
            update={
                "run_id": call.run_id or self._run_id,
                "paper_id": call.paper_id or self._paper_id,
            }
        )
        self._repository.insert_model_call(stamped)
        if self._debug_log is not None:
            self._debug_log.write("model_call", stamped.paper_id, stamped.model_dump(mode="json"))


class ReviewService:
    """Run the review pipeline for a collection or a single paper folder."""

    def __init__(
        self,
        config: AppConfig,
        *,
        mock: bool = False,
        allow_in_repo: bool = False,
        manifest: str | Path | None = None,
        out: str | Path | None = None,
        debug: bool = False,
        llm: LLMClient | None = None,
    ) -> None:
        self._config: AppConfig = config
        self._mock: bool = mock
        self._allow_in_repo: bool = allow_in_repo
        self._manifest: Path | None = None if manifest is None else Path(manifest).expanduser()
        # An empty path (``--out ""`` with an unset shell variable) arrives as
        # ``.``; treat it as "not given" so the run gets a safe default instead
        # of failing on the git-root guard. Explicit subdirectories stay as is.
        self._out: Path | None = (
            None if out is None or str(out) in {"", "."} else Path(out).expanduser()
        )
        self._debug: bool = debug
        self._checks_enabled: bool = True
        self._llm: LLMClient | None = llm
        self._mock_path: Path | None = None
        self._resolved_out: Path | None = None

    def start(self, folder: str | Path, *, checks_enabled: bool = True) -> RunResult:
        """Review every paper in ``folder`` and return the run outcome.

        ``checks_enabled`` controls the deterministic data-check stage; the
        default is on, and the CLI turns it off with ``--no-checks``.

        Raises:
            PreflightError: if the configuration, keys, capabilities, input
                folder, or output directory cannot start a run. All of these
                are raised before the first model call.
        """
        self._checks_enabled = checks_enabled
        self._preflight()
        folder_path = Path(folder).expanduser()
        try:
            ingested = ingest_files(folder_path, self._manifest)
        except (NotADirectoryError, ValueError) as error:
            raise PreflightError(
                str(error),
                cause="the input folder is not a collection root or a single paper folder",
                fix=(
                    "pass a folder that contains paper.pdf or whose immediate "
                    "subdirectories contain paper.pdf"
                ),
            ) from None

        paths = _prepare(
            out=self.resolve_out(folder_path),
            config=self._config,
            allow_in_repo=self._allow_in_repo,
        )
        debug_log = DebugLog(paths.out_dir / "debug.jsonl") if self._debug else None
        db = Database(paths.run_db)
        results: list[PaperResult] = []
        errors: list[str] = []
        try:
            db.migrate()
            repository = Repository(db)
            started_at = _now()
            manifest = RunManifest(
                run_id=paths.run_id,
                schema_version=SCHEMA_VERSION,
                pipeline_version=__version__,
                policy_version=POLICY_VERSION,
                prompt_version=PROMPT_VERSION,
                git_commit=_git_commit(ingested.collection_root),
                config_hash=config_hash(self._config),
                manifest_path=None
                if ingested.manifest_path is None
                else str(ingested.manifest_path),
                providers=list(self._config.providers),
                roles=dict(self._config.roles),
                execution_consent=_EXECUTION_CONSENT,
                vision_enabled=False,
                allow_in_repo=self._allow_in_repo,
                too_long_policy=_TOO_LONG_POLICY,
                budget=self._config.budget,
                input_hashes=compute_file_hashes(ingested.collection_root),
                started_at=started_at,
            )
            repository.insert_run(manifest)
            repository.insert_event(
                paths.run_id,
                "run_started",
                {"papers": [paper.paper_id for paper in ingested.papers], "mock": self._mock},
            )
            recorder = _CallRecorder(repository, paths.run_id, debug_log)
            client = self._client(recorder)
            for paper in ingested.papers:
                recorder.begin_paper(paper.paper_id)
                result, error = self._review_paper(
                    repository,
                    paths,
                    manifest,
                    client,
                    paper,
                    ingested.warnings,
                    debug_log,
                )
                results.append(result)
                if error is not None:
                    errors.append(error)

            exit_code = _exit_code(results)
            status = _run_status(results)
            repository.set_run_status(paths.run_id, status, _now())
            repository.insert_event(
                paths.run_id,
                "run_finished",
                {"status": status.value, "exit_code": exit_code},
            )
        finally:
            db.close()
            release_lock(paths.lock_path)
            if debug_log is not None:
                debug_log.close()

        return RunResult(
            run_id=paths.run_id,
            out_dir=str(paths.out_dir),
            papers=results,
            exit_code=exit_code,
            errors=errors,
            checks_enabled=self._checks_enabled,
        )

    def resolve_out(self, folder: str | Path) -> Path:
        """Return the absolute output directory for ``folder``, without side effects.

        The result is cached, so a caller can print it and then run
        :meth:`start` and be sure both use the same directory (a default path
        carries a timestamp and a random suffix, so it must be computed once).
        This never creates directories or calls a model.
        """
        if self._resolved_out is None:
            folder_path = Path(folder).expanduser()
            self._resolved_out = self._resolve_out(folder_path).resolve()
        return self._resolved_out

    def _resolve_out(self, folder: Path) -> Path:
        """Return the explicit output directory or a fresh default one.

        The default is ``<out_root>/<folder>-<YYYYmmdd-HHMMSS>-<hex4>`` where
        ``out_root`` comes from ``config.out_root``, then ``AIVONY_OUT``, then
        ``~/.aivony/out``. The run ID is the directory name, so a random suffix
        keeps a new run from colliding with an existing run database.
        """
        if self._out is not None:
            return self._out
        out_root = self._config.out_root or os.environ.get("AIVONY_OUT") or _DEFAULT_OUT_ROOT
        root = Path(out_root).expanduser()
        folder_name = folder.name or folder.resolve().name or "run"
        data_root = (
            self._config.data_root or os.environ.get("AIVONY_DATA_ROOT") or _DEFAULT_AIVONY_ROOT
        )
        runs_dir = Path(data_root).expanduser().resolve() / "runs"
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        for _ in range(_RUN_ID_ATTEMPTS):
            run_id = f"{folder_name}-{stamp}-{secrets.token_hex(2)}"
            candidate = root / run_id
            if candidate.exists():
                continue
            if (runs_dir / run_id / "run.sqlite").exists():
                continue
            return candidate
        raise PreflightError(
            "could not allocate a default output directory",
            cause=(
                f"every candidate under {root} collided with an existing run "
                f"after {_RUN_ID_ATTEMPTS} attempts"
            ),
            fix="pass an explicit --out directory",
        )

    def _preflight(self) -> None:
        """Block spend until every required role resolves with a usable key.

        Mock runs never read a provider key, but they must have a readable
        recorded-response file: a missing or invalid file is a configuration
        error (exit 2), not a per-paper model failure.
        """
        if self._llm is not None:
            return
        if self._mock:
            self._mock_path = _validated_mock_path()
            return
        problems = validate_capabilities(self._config, list(REQUIRED_ROLES))
        if problems:
            raise PreflightError(
                "the provider configuration cannot serve the review pipeline",
                cause="; ".join(problems),
                fix="run 'aivony doctor' and fix the reported capabilities",
            )
        for role in REQUIRED_ROLES:
            try:
                _ = resolve_provider(self._config, role)
            except ProviderKeyError as error:
                raise PreflightError(
                    f"missing API key for role '{role.value}'",
                    cause=f"environment variable {error.variable} is not set",
                    fix=f"export {error.variable} or run the review with --mock",
                ) from None
            except ProviderConfigError as error:
                raise PreflightError(
                    str(error),
                    cause=f"role '{role.value}' does not resolve to a usable provider",
                    fix="assign the role to a configured provider or pass --mock",
                ) from None

    def _client(self, recorder: _CallRecorder) -> LLMClient:
        """Build the injected, mock, or real client with the call recorder."""
        if self._llm is not None:
            return self._llm
        return make_client(
            self._config,
            mock=self._mock,
            responses_path=self._mock_path if self._mock else None,
            call_sink=recorder,
        )

    def _review_paper(
        self,
        repository: Repository,
        paths: RunPaths,
        manifest: RunManifest,
        client: LLMClient,
        paper: PaperFolder,
        ingest_warnings: list[str],
        debug_log: DebugLog | None = None,
    ) -> tuple[PaperResult, str | None]:
        """Run one paper end to end, publishing either a dossier or a failure.

        Nothing derived from the review reaches the database until the raw
        record passes lint: candidates, derived values, claims, and verdicts
        stay in local lists. Lint runs before repair so the rules see the
        model-authored text with placeholders intact; repair only expands them
        for the published JSON and Markdown. A lint failure leaves the failed
        system record with no verdicts in the store.
        """

        def log_event(event: str, payload: dict[str, Any]) -> None:
            """Write one debug event for this paper, when debug logging is on."""
            sink = debug_log
            if sink is not None:
                sink.write(event, paper.paper_id, payload)

        started_at = _now()
        repository.insert_event(paths.run_id, "paper_started", {"paper_id": paper.paper_id})
        parsed: ParsedDocument | None = None
        manifests: PageManifests | None = None
        phase = "ingest"

        try:
            log_event(
                "ingest",
                {
                    "files": [record.model_dump(mode="json") for record in paper.files],
                    "warnings": list(ingest_warnings),
                },
            )
            phase = "parse"
            parsed = parse_folder(paper.files, paper.paper_id, paper.path)
            log_event(
                "parse",
                {
                    "pages": len(parsed.pages),
                    "spans": len(parsed.spans),
                    "tables": len(parsed.tables),
                    "figures": len(parsed.figures),
                    "parse_quality": [
                        quality.model_dump(mode="json") for quality in parsed.parse_quality
                    ],
                },
            )
            phase = "classify"
            manifests = classify_pages(parsed)
            log_event(
                "classify",
                {
                    "visible_hash": manifests.visible_hash,
                    "visible_spans": len(manifests.visible_spans),
                    "quarantine": [
                        record.model_dump(mode="json") for record in manifests.quarantine
                    ],
                    "held": [asdict(record) for record in manifests.held],
                    "excluded_files": [
                        excluded.model_dump(mode="json") for excluded in manifests.excluded_files
                    ],
                },
            )
            persist_visible(parsed, manifests, repository, paths.run_id)
            for record in paper.files:
                repository.insert_file(paths.run_id, paper.paper_id, record)
            repository.insert_event(
                paths.run_id,
                "visible_manifest",
                {
                    "paper_id": paper.paper_id,
                    "visible_hash": manifests.visible_hash,
                    "excluded": [
                        excluded.model_dump(mode="json") for excluded in manifests.excluded_files
                    ],
                },
            )

            phase = "extract"
            claims = extract_claims(parsed, manifests.visible_spans, client, policy_module)
            log_event(
                "claims_extracted",
                {"claims": [claim.model_dump(mode="json") for claim in claims]},
            )
            phase = "classify_claims"
            typed_claims = classify_types(claims, client, policy_module)
            log_event(
                "claims_typed",
                {"claims": [claim.model_dump(mode="json") for claim in typed_claims]},
            )
            candidates: list[tuple[str, EvidenceCandidate]] = []
            derived_values: list[DerivedValue] = []

            def collect_candidate(claim_id: str, candidate: EvidenceCandidate) -> None:
                candidates.append((claim_id, candidate))

            review_sink = None
            if debug_log is not None:
                log = debug_log

                def log_review_response(event: str, payload: dict[str, Any]) -> None:
                    """Write the raw reviewer response under this paper's ID."""
                    log.write(event, paper.paper_id, payload)

                review_sink = log_review_response

            phase = "review"
            dossier = review_paper(
                parsed,
                manifests.visible_spans,
                typed_claims,
                client,
                policy_module,
                manifest,
                derived_sink=derived_values.append,
                candidate_sink=collect_candidate,
                debug_sink=review_sink,
            )
            dossier = dossier.model_copy(
                update={
                    "excluded_files": list(manifests.excluded_files),
                    "metadata": {
                        **dossier.metadata,
                        "warnings": _merged_warnings(ingest_warnings, manifests),
                    },
                }
            )
            phase = "checks"
            checks = self._checks(parsed, typed_claims, paper)
            spans_by_id = {span.span_id: span for span in manifests.visible_spans}
            dossier = apply_checks(dossier, checks, spans_by_id)
            log_event(
                "checks",
                {
                    "enabled": self._checks_enabled,
                    "results": [check.model_dump(mode="json") for check in checks],
                },
            )
            if checks:
                repository.insert_event(
                    paths.run_id,
                    "checks_recorded",
                    {
                        "paper_id": paper.paper_id,
                        "checks": [
                            {
                                "check_id": check.check_id,
                                "claim_id": check.claim_id,
                                "template_id": check.template_id,
                                "status": check.status.value,
                            }
                            for check in dossier.data_code_check.checks
                        ],
                    },
                )
            for change in _check_changes(dossier):
                repository.insert_event(
                    paths.run_id,
                    "check_verdict_changed",
                    {"paper_id": paper.paper_id, **change},
                )
            if not self._checks_enabled:
                dossier = _record_checks_disabled(dossier)
            for check in dossier.data_code_check.checks:
                repository.insert_check_result(paths.run_id, paper.paper_id, check)
            log_event("dossier_review", dossier.model_dump(mode="json"))
            dossier = synthesize(dossier, policy_module)
            log_event("synthesis", _synthesis_debug(dossier))
            log_event("dossier_pre_lint", dossier.model_dump(mode="json"))
            resolver = _RunResolver(repository, manifests, paper.paper_id)
            phase = "lint"
            report = lint(dossier, resolver, paths.run_id)
            log_event("validation", report.model_dump(mode="json"))
            if report.ok:
                phase = "repair"
                dossier = repair(dossier, resolver)
        except Exception as error:  # noqa: BLE001 - one paper must not block the others
            log_event(
                "error",
                {
                    "phase": phase,
                    "message": str(error),
                    "failure_class": getattr(error, "failure_class", None),
                },
            )
            reason = _failure_reason(error)
            failed = failure_dossier(
                paper.paper_id,
                reason,
                POLICY_VERSION,
                parse_quality=_parse_quality(parsed),
                excluded_files=_excluded_files(manifests),
            ).model_copy(
                update={"metadata": {"warnings": _merged_warnings(ingest_warnings, manifests)}}
            )
            published = _publish(
                paths,
                paper.paper_id,
                failed,
                repository
                if manifests is None
                else _RunResolver(repository, manifests, paper.paper_id),
            )
            self._record_paper(
                repository,
                paths.run_id,
                failed,
                started_at,
                validation_status="not_run",
            )
            repository.insert_event(
                paths.run_id,
                "paper_failed",
                {"paper_id": paper.paper_id, "reason": reason},
            )
            return (
                PaperResult(
                    paper_id=paper.paper_id,
                    status=failed.status.value,
                    validation_status="not_run",
                    dossier_paths=published,
                    error=reason,
                ),
                f"{paper.paper_id}: {reason}",
            )

        if report.ok:
            for claim in dossier.main_claims:
                repository.insert_claim(paths.run_id, paper.paper_id, claim)
            for entry in dossier.evidence_check:
                repository.insert_verdict(
                    paths.run_id,
                    paper.paper_id,
                    entry.claim_id,
                    entry.verdict,
                )
            for claim_id, candidate in candidates:
                repository.insert_claim_decision(
                    paths.run_id,
                    paper.paper_id,
                    claim_id,
                    candidate,
                    "reviewer",
                )
            for value in derived_values:
                repository.insert_derived_value(paths.run_id, paper.paper_id, value)
            published = _publish(paths, paper.paper_id, dossier, resolver)
            self._record_paper(
                repository,
                paths.run_id,
                dossier,
                started_at,
                validation_status="ok",
            )
            repository.insert_event(
                paths.run_id,
                "paper_published",
                {"paper_id": paper.paper_id, "validation_status": "ok"},
            )
            return (
                PaperResult(
                    paper_id=paper.paper_id,
                    status=PaperStatus.OK.value,
                    validation_status="ok",
                    dossier_paths=published,
                ),
                None,
            )

        failed = failure_dossier(
            paper.paper_id,
            _VALIDATION_FAILED,
            POLICY_VERSION,
            parse_quality=_parse_quality(parsed),
            excluded_files=_excluded_files(manifests),
        ).model_copy(
            update={"metadata": {"warnings": _merged_warnings(ingest_warnings, manifests)}}
        )
        published = _publish(paths, paper.paper_id, failed, resolver)
        validation_path = write_validation(paths, paper.paper_id, report)
        published["validation"] = str(validation_path)
        self._record_paper(
            repository,
            paths.run_id,
            failed,
            started_at,
            validation_status=_VALIDATION_FAILED,
        )
        repository.insert_event(
            paths.run_id,
            "paper_failed",
            {
                "paper_id": paper.paper_id,
                "reason": _VALIDATION_FAILED,
                "findings": len(report.findings),
            },
        )
        return (
            PaperResult(
                paper_id=paper.paper_id,
                status=failed.status.value,
                validation_status=_VALIDATION_FAILED,
                dossier_paths=published,
                error=_VALIDATION_FAILED,
            ),
            f"{paper.paper_id}: {_VALIDATION_FAILED}",
        )

    def _checks(
        self,
        parsed: ParsedDocument,
        claims: list[Claim],
        paper: PaperFolder,
    ) -> list[CheckResult]:
        """Run the deterministic checks, or record them disabled by the user."""
        if not self._checks_enabled:
            return not_run_checks(claims, self._config.caps)
        return run_checks(parsed, claims, paper.files, self._config.caps)

    def _record_paper(
        self,
        repository: Repository,
        run_id: str,
        dossier: DossierRecord,
        started_at: str,
        *,
        validation_status: str,
    ) -> None:
        """Upsert the per-paper run record with its aggregated paid cost."""
        repository.upsert_paper(
            PaperRecord(
                run_id=run_id,
                paper_id=dossier.paper_id,
                title=dossier.title,
                status=dossier.status,
                failure_reason=dossier.failure_reason,
                sections_not_assessed=list(dossier.sections_not_assessed),
                started_at=started_at,
                ended_at=_now(),
                cost_usd=repository.paper_cost_usd(run_id, dossier.paper_id),
                validation_status=validation_status,
            )
        )


class _RunResolver:
    """Linter/render resolver that delegates to the store for one paper.

    Quarantine is answered from the run's in-memory manifests, so a page-level
    quarantine does not mark the whole file as quarantined. Span, derived-value,
    and span-level quarantine lookups pass the paper ID because IDs are only
    unique within a paper (``S1`` and ``D1`` repeat in every paper).
    """

    def __init__(self, repository: Repository, manifests: PageManifests, paper_id: str) -> None:
        self._repository: Repository = repository
        self._paper_id: str = paper_id
        quarantined_files: set[str] = set()
        quarantined_pages: set[tuple[str, int]] = set()
        for record in manifests.quarantine:
            if record.span_id is not None:
                continue
            if record.page is not None:
                quarantined_pages.add((record.file, record.page))
            else:
                quarantined_files.add(record.file)
        self._quarantined_files: frozenset[str] = frozenset(quarantined_files)
        self._quarantined_pages: frozenset[tuple[str, int]] = frozenset(quarantined_pages)

    def get_span(self, span_id: str) -> Span | None:
        """Return this paper's stored span with ``span_id`` or ``None``."""
        return self._repository.get_span(span_id, paper_id=self._paper_id)

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        """Return this paper's stored derived value with ``derived_id`` or ``None``."""
        return self._repository.get_derived_value(derived_id, paper_id=self._paper_id)

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        """Whether a span, a whole file, or one file page is quarantined."""
        if span_id is not None:
            return self._repository.is_quarantined(
                span_id=span_id,
                paper_id=self._paper_id,
            )
        if file is not None:
            if file in self._quarantined_files:
                return True
            return page is not None and (file, page) in self._quarantined_pages
        if page is not None:
            return any(row_page == page for _, row_page in self._quarantined_pages)
        return False

    def get_policy_version(self, run_id: str) -> str | None:
        """Return the policy version recorded for the run."""
        return self._repository.get_policy_version(run_id)

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        """Return the stored parse quality for one paper."""
        return self._repository.get_parse_quality(run_id, paper_id)


def _prepare(out: Path, config: AppConfig, allow_in_repo: bool) -> RunPaths:
    """Create the run layout, translating storage errors into preflight ones."""
    try:
        return prepare_run(out, config.data_root, allow_in_repo)
    except UnsafePathError as error:
        message = str(error)
        if "existing run database" in message:
            fix = (
                "use a new --out name or delete <data_root>/runs/<run_id>/ if you do not "
                "need it; --resume is not supported"
            )
        elif "not empty" in message:
            fix = "choose a new or empty --out directory; --resume is not supported"
        else:
            fix = "choose an --out directory outside the git root or pass --allow-in-repo"
        raise PreflightError(
            message,
            cause="the output directory is not usable for a new run",
            fix=fix,
        ) from None
    except LockError as error:
        raise PreflightError(
            str(error),
            cause="another process already owns this run directory",
            fix="wait for the other run to finish or choose another --out directory",
        ) from None


def _validated_mock_path() -> Path:
    """Resolve and validate the recorded responses file for ``--mock``.

    Raises:
        PreflightError: when the file is missing, unreadable, or not a JSON
            object keyed by prompt hash, so the run fails before any paper.
    """
    path = mock_responses_path()
    if path is None:
        raise PreflightError(
            "no recorded mock responses file was found",
            cause="--mock replays a JSON mapping keyed by prompt hash",
            fix=(
                "set AIVONY_MOCK_RESPONSES to a recorded responses file or create "
                "tests/fixtures/mock_responses.json"
            ),
        )
    if not path.is_file():
        raise PreflightError(
            f"mock responses file not found: {path}",
            cause="the configured AIVONY_MOCK_RESPONSES path does not exist",
            fix=(
                "point AIVONY_MOCK_RESPONSES at a recorded responses file "
                "or unset it to use the repository default"
            ),
        )
    try:
        _ = load_mock_responses(path)
    except (OSError, TypeError, ValueError) as error:
        raise PreflightError(
            f"cannot read mock responses from {path}",
            cause=f"the file is not a recorded-response mapping ({type(error).__name__})",
            fix="re-record the responses as a JSON object keyed by prompt hash",
        ) from None
    return path


def _check_changes(record: DossierRecord) -> list[dict[str, Any]]:
    """Return the prior/new verdict changes recorded by ``apply_checks``."""
    metadata = record.metadata.get("checks")
    if not isinstance(metadata, dict):
        return []
    changes = cast(dict[str, Any], metadata).get("verdict_changes")
    if not isinstance(changes, list):
        return []
    return [
        cast(dict[str, Any], item) for item in cast(list[object], changes) if isinstance(item, dict)
    ]


def _record_checks_disabled(record: DossierRecord) -> DossierRecord:
    """Append the explicit ``--no-checks`` reason to the data/code section."""
    section = record.data_code_check
    if _CHECKS_DISABLED_NOTE in section.outcomes:
        return record
    return record.model_copy(
        update={
            "data_code_check": section.model_copy(
                update={"outcomes": [*section.outcomes, _CHECKS_DISABLED_NOTE]}
            )
        }
    )


def _merged_warnings(ingest_warnings: list[str], manifests: PageManifests | None) -> list[str]:
    """Merge ingest and classification warnings into a sorted, unique list."""
    values = list(ingest_warnings)
    if manifests is not None:
        values.extend(manifests.warnings)
    return sorted(dict.fromkeys(values))


def _synthesis_debug(record: DossierRecord) -> dict[str, Any]:
    """Return the synthesis audit for the debug log, or a no-change marker."""
    value = record.metadata.get("synthesis")
    if isinstance(value, dict):
        return cast(dict[str, Any], value)
    return {"changed": False}


def _publish(
    paths: RunPaths,
    paper_id: str,
    record: DossierRecord,
    resolver: PlaceholderResolver,
) -> dict[str, str]:
    """Publish the canonical JSON and its Markdown view for one paper."""
    publish_dossier(
        paths,
        paper_id,
        {
            "dossier.json": dossier_json(record),
            "dossier.md": render_dossier(record, resolver),
        },
    )
    paper_dir = paths.out_dir / paper_id
    return {
        "json": str(paper_dir / "dossier.json"),
        "markdown": str(paper_dir / "dossier.md"),
    }


def _exit_code(results: list[PaperResult]) -> int:
    """Map outcomes to 4 for validation, 3 for a failed paper, else 0."""
    if any(result.validation_status == _VALIDATION_FAILED for result in results):
        return 4
    if any(result.status != PaperStatus.OK.value for result in results):
        return 3
    return 0


def _run_status(results: list[PaperResult]) -> RunStatus:
    """Classify the run as complete, partial, or failed."""
    failed = [result for result in results if result.status != PaperStatus.OK.value]
    if not failed:
        return RunStatus.COMPLETE
    if len(failed) == len(results):
        return RunStatus.FAILED
    return RunStatus.PARTIAL


def _failure_reason(error: BaseException) -> str:
    """Use the stable failure class when the error exposes one."""
    failure_class = getattr(error, "failure_class", None)
    if isinstance(failure_class, str) and failure_class.strip():
        return failure_class.strip()
    return type(error).__name__


def _parse_quality(parsed: ParsedDocument | None) -> list[PageQuality]:
    """Return parsed page quality, or an empty list before parsing."""
    return [] if parsed is None else list(parsed.parse_quality)


def _excluded_files(manifests: PageManifests | None) -> list[ExcludedFile]:
    """Return classified exclusions, or an empty list before classification."""
    return [] if manifests is None else list(manifests.excluded_files)


def _git_commit(folder: Path) -> str:
    """Return the current commit, or ``unknown`` outside a git working tree."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=folder,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    commit = completed.stdout.strip()
    if completed.returncode != 0 or not commit:
        return "unknown"
    return commit


def _now() -> str:
    """Return the current UTC timestamp in ISO-8601 form."""
    return datetime.now(UTC).isoformat()


__all__ = [
    "PaperResult",
    "ReviewService",
    "RunResult",
]
