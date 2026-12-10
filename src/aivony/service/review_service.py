"""The per-paper review pipeline: run manifest, events, and isolated publish.

One run resolves the output and data roots, takes the run lock, writes the
provenance manifest, and then reviews every paper independently. A paper that
fails the pipeline or the linter becomes a failed system record while the other
papers are still published. After the per-paper pass the service publishes the
paper index and the run log, then the collection summary.
"""

from __future__ import annotations

import math
import os
import secrets
import shlex
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import aivony.policy as policy_module
from aivony import __version__
from aivony.classify import PageManifests, classify_pages
from aivony.classify.manifests import page_file_map
from aivony.ingest import FileManifest, PaperFolder, ingest_files, persist_visible
from aivony.inspect import (
    VISION_CALL_CAP,
    apply_checks,
    not_run_checks,
    run_checks,
    run_inspector,
    transcribe_vision_needs,
)
from aivony.inspect.inspector import InspectorOutcome
from aivony.inspect.sandbox import Sandbox
from aivony.inspect.vision import VisionAttempt, VisionOutcome
from aivony.llm import (
    LLMClient,
    LLMError,
    PriceEntry,
    PricingError,
    PricingTable,
    ProviderConfigError,
    ProviderKeyError,
    QuotaExceeded,
    TokenUsage,
    entry_cost,
    load_mock_responses,
    load_pricing_table,
    make_client,
    resolve_provider,
    resolve_provider_config,
    validate_capabilities,
)
from aivony.parse import ParsedDocument, parse_folder
from aivony.policy import POLICY_VERSION
from aivony.render import (
    IndexEntry,
    PlaceholderResolver,
    build_run_log,
    dossier_json,
    render_collection_summary,
    render_dossier,
    render_index,
    run_log_json,
)
from aivony.resolve import (
    Resolver,
    ResourceResolution,
    extract_identifiers,
    extract_paper_author_surnames,
    resource_scope,
    run_resolution,
)
from aivony.review import (
    PROMPT_VERSION,
    TOO_LONG_REASON,
    TooLongEstimate,
    TooLongReviewError,
    apply_vision_transcriptions,
    build_extract,
    build_stop_dossier,
    build_summarize_dossier,
    classify_types,
    downgrade_vision_claims,
    estimate_request_tokens,
    estimate_review,
    extract_claims,
    failure_dossier,
    review_paper,
    synthesize,
)
from aivony.review.summary import (
    SummaryBuild,
    SummaryResponseError,
    apply_summary_response,
    build_summary_request,
    derive_collection_summary,
    deterministic_summary,
    failed_summary,
    model_summary,
    not_assessed_summary,
)
from aivony.store import (
    Database,
    LockError,
    ManifestVersion,
    Repository,
    RunPaths,
    UnsafePathError,
    compute_file_hashes,
    prepare_resume,
    prepare_run,
    publish_dossier,
    release_lock,
    write_validation,
)
from aivony.types import (
    SCHEMA_VERSION,
    AppConfig,
    Budget,
    CancelToken,
    CheckResult,
    CheckStatus,
    Claim,
    DerivedValue,
    DossierRecord,
    EvidenceCandidate,
    ExcludedFile,
    ExecutionArtifact,
    FigureCaption,
    IsolationTier,
    LLMCall,
    LLMRequest,
    LLMResponse,
    Locator,
    LocatorKind,
    PageQuality,
    PageSpan,
    PaperRecord,
    PaperStatus,
    ProgressSink,
    ResourceCard,
    ResourceSlice,
    Role,
    RunLogSummarizer,
    RunLogSummary,
    RunManifest,
    RunStatus,
    SectionSpan,
    Span,
    VisionNeed,
    elapsed_ms,
    locator_stable_str,
    normalize_run_name,
)
from aivony.validate import lint, repair
from aivony.validate.rules import validate_collection_summary

from .config import config_hash
from .debug_log import DebugLog
from .errors import PreflightError, RunCancelled
from .executions import (
    EXECUTION_ARTIFACT_FILENAME,
    build_execution_artifact,
    execution_artifact_json,
)
from .preflight import (
    REQUIRED_ROLES,
    VISION_MIN_CONTEXT,
    mock_responses_path,
    summarizer_configured,
    tool_loop_role,
    vision_role_configured,
)
from .reasoning import ReasoningRecorder

_EXECUTION_CONSENT_DISABLED = "disabled"
_EXECUTION_CONSENT_ALLOWED = "allowed"
_EXECUTION_CONSENT_REFUSED = "refused"
_EXECUTION_CONSENTS = frozenset(
    {_EXECUTION_CONSENT_DISABLED, _EXECUTION_CONSENT_ALLOWED, _EXECUTION_CONSENT_REFUSED}
)
_EXECUTION_FALLBACK_NOTE = (
    "Execution consent was granted, but the agentic inspector produced no execution "
    "({reason}); deterministic checks are the only path."
)
_EXECUTION_DISABLED_NOTE = (
    "Execution is disabled by the run manifest; no data or code check was run."
)
_CHECKS_NOT_RUN_PREFIX = "No deterministic data check applied"
_EXECUTION_PROCESS_DISCLOSURE = (
    "The process isolation tier is not a security boundary; network access is best-effort off."
)
_EXECUTION_DOCKER_DISCLOSURE = (
    "Code ran in Docker with --network=none, CPU, memory, PID, and time limits."
)
_DEFAULT_TOO_LONG_POLICY = "stop"
_VALIDATION_FAILED = "validation_failed"
_TOO_LONG_POLICIES = frozenset({"ask", "stop", "summarize"})
_CHECKS_DISABLED_NOTE = (
    "Deterministic data checks were disabled with --no-checks; every recorded check "
    "is not_run with reason user_disabled."
)
_DEFAULT_AIVONY_ROOT: Path = Path.home() / ".aivony"
_DEFAULT_OUT_ROOT: Path = _DEFAULT_AIVONY_ROOT / "out"
_RUN_ID_ATTEMPTS = 16
_STOPPED_BY_BUDGET = "stopped_by_budget"
_STOPPED_BY_DEADLINE = "stopped_by_deadline"
_STOPPED_BY_USER = "stopped_by_user"
# A short quarantine body (a single cell, a heading) would match ordinary prompt
# text and make the guard reject legitimate requests, so only bodies this long
# are registered.
_MIN_QUARANTINE_GUARD_CHARS = 80


@dataclass(frozen=True, slots=True)
class PaperResult:
    """The published (or failed) outcome of one paper."""

    paper_id: str
    status: str
    validation_status: str
    dossier_paths: dict[str, str]
    error: str | None = None
    elapsed_ms: int | None = None


@dataclass(frozen=True, slots=True)
class RunResult:
    """The outcome of one review run and its exit code."""

    run_id: str
    out_dir: str
    papers: list[PaperResult]
    exit_code: int
    errors: list[str]
    name: str | None = None
    elapsed_ms: int | None = None
    checks_enabled: bool = True
    artifacts: dict[str, str] = field(default_factory=dict[str, str])
    too_long_policy: str = _DEFAULT_TOO_LONG_POLICY
    execution_consent: str = _EXECUTION_CONSENT_DISABLED
    vision_enabled: bool = False
    isolation_tier: IsolationTier = IsolationTier.NONE
    cache_hits: int = 0
    stop_reason: str | None = None
    resume_command: str | None = None
    resolve_enabled: bool = False


class BudgetExceeded(RuntimeError):
    """A run-level budget or deadline forbids starting more work."""

    reason: str
    detail: str

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        self.detail = detail or reason
        super().__init__(self.detail)


class _BudgetedClient:
    """Check the run budget before each call and record its measured cost."""

    def __init__(self, delegate: LLMClient, budget: _RunBudget) -> None:
        self._delegate: LLMClient = delegate
        self._budget: _RunBudget = budget

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Reserve budget, call the delegate, and record the measured cost."""
        self._budget.ensure_call(role, request)
        try:
            response = self._delegate.complete(role, request)
        except BaseException:
            self._budget.record_failure()
            raise
        self._budget.record(response.call)
        return response


class _CancelableClient:
    """Refuse to start a model call once the user asked to stop the run.

    The token is checked before delegating, never after: a call already in
    flight finishes and is recorded, and only the next call is refused.
    """

    def __init__(self, delegate: LLMClient, cancel: CancelToken | None) -> None:
        self._delegate: LLMClient = delegate
        self._cancel: CancelToken | None = cancel

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Raise ``RunCancelled`` before a new call when the token is set."""
        if self._cancel is not None and self._cancel.is_set():
            raise RunCancelled(_STOPPED_BY_USER)
        return self._delegate.complete(role, request)


class _QuarantineArmedClient:
    """Attach the run's quarantine bodies to every request of one paper.

    The texts are exact page or span bodies kept only in memory; the gateway
    refuses a request that contains one before any network call. They are never
    written to an event, the store, the debug log, or a dossier.
    """

    def __init__(self, delegate: LLMClient, texts: list[str]) -> None:
        self._delegate: LLMClient = delegate
        self._texts: tuple[str, ...] = tuple(texts)

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Copy the request with the quarantine texts attached, then delegate."""
        if not self._texts:
            return self._delegate.complete(role, request)
        merged = list(dict.fromkeys([*self._texts, *request.quarantine_texts]))
        return self._delegate.complete(
            role, request.model_copy(update={"quarantine_texts": merged})
        )


class _RunBudget:
    """The effective request, cost, and deadline budget of one run.

    The budget stops the run; it never invents a zero cost for an unpriced
    provider. A paid call whose price is unknown cannot be proven to fit, so a
    configured budget stops before it instead of assuming it costs nothing.
    """

    def __init__(self, budget: Budget, config: AppConfig) -> None:
        self._max_requests: int | None = budget.max_requests
        self._budget_usd: float | None = budget.budget_usd
        self._deadline_seconds: int | None = budget.deadline_seconds
        self._config: AppConfig = config
        self._started: float = time.monotonic()
        self._requests: int = 0
        self._spent_usd: float = 0.0
        self._spent_unknown: bool = False
        self._pricing: PricingTable | None
        try:
            self._pricing = load_pricing_table()
        except PricingError:
            self._pricing = None

    @property
    def requests(self) -> int:
        """Paid provider requests started so far."""
        return self._requests

    @property
    def spent_usd(self) -> float:
        """Paid-equivalent cost of the completed calls."""
        return self._spent_usd

    @property
    def spent_unknown(self) -> bool:
        """Whether at least one completed call has no known price."""
        return self._spent_unknown

    def stop_reason(self) -> str | None:
        """Return the stop reason before new work, or ``None`` to continue."""
        if self._deadline_seconds is not None and (
            time.monotonic() - self._started >= self._deadline_seconds
        ):
            return _STOPPED_BY_DEADLINE
        if self._max_requests is not None and self._requests >= self._max_requests:
            return _STOPPED_BY_BUDGET
        if self._budget_usd is not None:
            if self._spent_unknown:
                return _STOPPED_BY_BUDGET
            if self._spent_usd >= self._budget_usd:
                return _STOPPED_BY_BUDGET
        return None

    def detail(self, reason: str) -> str:
        """Explain a stop reason with the limits that were reached."""
        if reason == _STOPPED_BY_DEADLINE:
            return f"deadline_seconds={self._deadline_seconds} reached"
        if self._max_requests is not None and self._requests >= self._max_requests:
            return f"max_requests={self._max_requests} reached"
        if self._spent_unknown:
            return "a completed call has no known cost and budget_usd is configured"
        if self._budget_usd is not None:
            return f"budget_usd={self._budget_usd:.6f} reached"
        return reason

    def ensure_call(self, role: Role, request: LLMRequest) -> None:
        """Raise when the next call cannot start inside the remaining budget."""
        reason = self.stop_reason()
        if reason is not None:
            raise BudgetExceeded(reason, self.detail(reason))
        if self._budget_usd is None:
            return
        if self._spent_unknown:
            raise BudgetExceeded(
                _STOPPED_BY_BUDGET,
                "a previous call has no known cost; budget_usd cannot be verified",
            )
        estimate = self._estimate_call_cost(role, request)
        if estimate is None:
            raise BudgetExceeded(
                _STOPPED_BY_BUDGET,
                "the next call has no known price and budget_usd is configured",
            )
        if self._spent_usd + estimate > self._budget_usd:
            raise BudgetExceeded(
                _STOPPED_BY_BUDGET,
                (
                    f"the next call needs about ${estimate:.6f}, but only "
                    f"${max(0.0, self._budget_usd - self._spent_usd):.6f} remains"
                ),
            )

    def record_failure(self) -> None:
        """Count a provider attempt that raised before returning a record."""
        self._requests += 1

    def record(self, call: LLMCall) -> None:
        """Record one completed call without double-counting cache hits."""
        if call.cache_hit:
            return
        self._requests += 1
        if call.cost_paid_usd is not None:
            self._spent_usd += call.cost_paid_usd
            return
        provider = next(
            (item for item in self._config.providers if item.id == call.provider_id),
            None,
        )
        if provider is not None and provider.tier == "free" and call.cost_free_usd is not None:
            self._spent_usd += call.cost_free_usd
            return
        self._spent_unknown = True

    def _estimate_call_cost(self, role: Role, request: LLMRequest) -> float | None:
        """Estimate the paid cost of one call, or ``None`` when it is unknown."""
        if self._pricing is None:
            return None
        try:
            provider, model = resolve_provider_config(self._config, role)
        except ProviderConfigError:
            return None
        if provider.tier == "free":
            return 0.0
        entry = self._paid_entry(provider.id, model)
        if entry is None:
            return None
        total = estimate_request_tokens(request)
        reserve = request.max_output_tokens or 4096
        prompt_tokens = max(0, total - reserve)
        return entry_cost(
            entry,
            TokenUsage(prompt_tokens=prompt_tokens, output_tokens=reserve),
        )

    def _paid_entry(self, provider_id: str, model: str) -> PriceEntry | None:
        """Return the paid price row for a provider/model, if one exists."""
        if self._pricing is None:
            return None
        return self._pricing.entry_for(provider_id, (model,), "paid", datetime.now(UTC).date())


class CallRecorder:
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

    def begin_run_scope(self) -> None:
        """Clear per-paper attribution before a run-level call such as the summary."""
        self._paper_id = None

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
        name: str | None = None,
        mock: bool = False,
        allow_in_repo: bool = False,
        manifest: str | Path | None = None,
        out: str | Path | None = None,
        debug: bool = False,
        llm: LLMClient | None = None,
        resume: str | Path | None = None,
        too_long_policy: str | None = None,
        max_requests: int | None = None,
        budget_usd: float | None = None,
        execution_consent: str | None = None,
        vision_enabled: bool | None = None,
        resolve_enabled: bool | None = None,
        resource_resolver: Resolver | None = None,
        no_cache: bool = False,
    ) -> None:
        self._config: AppConfig = config
        # Validated eagerly: an unusable label must fail before the first call
        # and before the output directory is created.
        self._name: str | None = _validated_run_name(name)
        self._mock: bool = mock
        self._allow_in_repo: bool = allow_in_repo
        self._manifest: Path | None = None if manifest is None else Path(manifest).expanduser()
        # An empty path (``--out ""`` with an unset shell variable) arrives as
        # ``.``; treat it as "not given" so the run gets a safe default instead
        # of failing on the git-root guard. Explicit subdirectories stay as is.
        self._out: Path | None = (
            None if out is None or str(out) in {"", "."} else Path(out).expanduser()
        )
        self._resume: Path | None = (
            None if resume is None or str(resume) in {"", "."} else Path(resume).expanduser()
        )
        self._debug: bool = debug
        self._checks_enabled: bool = True
        self._llm: LLMClient | None = llm
        self._mock_path: Path | None = None
        self._resolved_out: Path | None = None
        self._too_long_requested: str = too_long_policy or ""
        self._too_long_policy: str = ""
        self._max_requests: int | None = max_requests
        self._budget_usd: float | None = budget_usd
        self._execution_consent_requested: str | None = (
            None if execution_consent is None else _normalize_consent(execution_consent)
        )
        self._vision_requested: bool | None = vision_enabled
        # ``None`` keeps a resumed run's recorded choice; a new run defaults off.
        self._resolve_requested: bool | None = resolve_enabled
        self._resource_resolver: Resolver | None = resource_resolver
        # A bypass is only meaningful for the real gateway; the mock client
        # never uses the cache, but the flag is still forwarded for symmetry.
        self._no_cache: bool = no_cache

    def start(
        self,
        folder: str | Path | None,
        *,
        checks_enabled: bool = True,
        execution_consent: str | None = None,
        vision_enabled: bool | None = None,
        progress: ProgressSink | None = None,
        cancel: CancelToken | None = None,
    ) -> RunResult:
        """Review every paper in ``folder`` and return the run outcome.

        ``checks_enabled`` controls the deterministic data-check stage; the
        default is on, and the CLI turns it off with ``--no-checks``.
        ``execution_consent`` is ``None`` when the user passed no execution
        flag; a new run then records ``disabled`` and a resumed run keeps the
        consent already stored in its manifest. ``vision_enabled`` overrides the
        constructor toggle for this call; ``None`` keeps it. ``progress``, when
        set, receives one event per recorded reasoning call as it happens; it
        runs on the run's thread and must return quickly. ``cancel``, when set,
        is polled before each paper, before each model call, and once after the
        last paper; a cancelled run stops cleanly, publishes the partial
        results, and returns exit code 3 even when every paper was reviewed.

        Raises:
            PreflightError: if the configuration, keys, capabilities, input
                folder, resume directory, or output directory cannot start a
                run. All of these are raised before the first model call.
        """
        self._checks_enabled = checks_enabled
        requested_vision = self._vision_requested if vision_enabled is None else vision_enabled
        requested_consent = (
            self._execution_consent_requested
            if execution_consent is None
            else _normalize_consent(execution_consent)
        )
        requested_resolution = self._resolve_requested
        if self._resume is not None and self._out is not None:
            raise PreflightError(
                "--resume and --out cannot be combined",
                cause="a resumed run keeps the output directory recorded in its run database",
                fix="pass --resume <run-dir> without --out",
            )
        new_vision = (
            requested_vision if requested_vision is not None else self._config.vision_enabled
        )
        self._preflight(None if self._resume is not None else new_vision)
        budget_config = self._effective_budget()
        requested_policy = self._validated_policy(self._too_long_requested)
        folder_path: Path | None = None if folder is None else Path(folder).expanduser()

        resumed = self._resume is not None
        paths: RunPaths | None = None
        db: Database | None = None
        debug_log: DebugLog | None = None
        results: list[PaperResult] = []
        errors: list[str] = []
        artifacts: dict[str, str] = {}
        stop_reason: str | None = None
        exit_code = 3
        cache_hits = 0
        resume_command: str | None = None
        try:
            if resumed:
                assert self._resume is not None
                paths = _prepare_resume(
                    self._resume,
                    self._config,
                    self._allow_in_repo,
                )
                db = Database(paths.run_db)
                repository = _open_resumed_database(db, paths)
                manifest = repository.get_run(paths.run_id)
                if manifest is None:
                    raise PreflightError(
                        f"run database at {paths.run_db} does not contain run {paths.run_id!r}",
                        cause="the database belongs to a different run or is incomplete",
                        fix=(
                            "pass the run directory that owns this database, or start a "
                            "new review without --resume"
                        ),
                    )
                if folder_path is None:
                    folder_path = _recorded_input_root(repository, paths.run_id)
                    if folder_path is None:
                        raise PreflightError(
                            "the run does not record its input folder",
                            cause="the run was created before input roots were recorded",
                            fix="pass the input folder explicitly: aivony review FOLDER --resume RUN_DIR",
                        )
                ingested = _ingest(folder_path, self._manifest)
                self._too_long_policy = self._resolve_policy(
                    requested_policy or manifest.too_long_policy
                )
                if manifest.too_long_policy != self._too_long_policy:
                    repository.set_too_long_policy(paths.run_id, self._too_long_policy)
                    manifest = manifest.model_copy(
                        update={"too_long_policy": self._too_long_policy}
                    )
                if (
                    requested_consent is not None
                    and requested_consent != manifest.execution_consent
                ):
                    repository.set_execution_consent(paths.run_id, requested_consent)
                    manifest = manifest.model_copy(update={"execution_consent": requested_consent})
                if requested_vision is not None and requested_vision != manifest.vision_enabled:
                    repository.set_vision_enabled(paths.run_id, requested_vision)
                    manifest = manifest.model_copy(update={"vision_enabled": requested_vision})
                if (
                    requested_resolution is not None
                    and requested_resolution != manifest.resolve_enabled
                ):
                    repository.set_resolve_enabled(paths.run_id, requested_resolution)
                    manifest = manifest.model_copy(update={"resolve_enabled": requested_resolution})
                self._preflight(manifest.vision_enabled)
                debug_log = DebugLog(paths.out_dir / "debug.jsonl") if self._debug else None
                repository.insert_event(
                    paths.run_id,
                    "run_resumed",
                    {
                        "papers": [paper.paper_id for paper in ingested.papers],
                        "mock": self._mock,
                        "too_long_policy": self._too_long_policy,
                        "checks_enabled": self._checks_enabled,
                        "execution_consent": manifest.execution_consent,
                        "vision_enabled": manifest.vision_enabled,
                        "resolve_enabled": manifest.resolve_enabled,
                        "budget": budget_config.model_dump(mode="json"),
                    },
                )
            else:
                if folder_path is None:
                    raise PreflightError(
                        "no input folder was given",
                        cause="a new review needs the collection root or paper folder",
                        fix="pass the folder: aivony review FOLDER",
                    )
                ingested = _ingest(folder_path, self._manifest)
                self._too_long_policy = self._resolve_policy(requested_policy)
                effective_consent = requested_consent or _EXECUTION_CONSENT_DISABLED
                effective_resolution = bool(requested_resolution)
                paths = _prepare(
                    out=self.resolve_out(folder_path),
                    config=self._config,
                    allow_in_repo=self._allow_in_repo,
                )
                debug_log = DebugLog(paths.out_dir / "debug.jsonl") if self._debug else None
                db = Database(paths.run_db)
                db.migrate()
                repository = Repository(db)
                manifest = RunManifest(
                    run_id=paths.run_id,
                    name=self._name,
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
                    execution_consent=effective_consent,
                    vision_enabled=new_vision,
                    resolve_enabled=effective_resolution,
                    allow_in_repo=self._allow_in_repo,
                    too_long_policy=self._too_long_policy,
                    budget=budget_config,
                    input_hashes=compute_file_hashes(ingested.collection_root),
                    started_at=_now(),
                )
                repository.insert_run(manifest)
                repository.insert_event(
                    paths.run_id,
                    "run_started",
                    {
                        "papers": [paper.paper_id for paper in ingested.papers],
                        "mock": self._mock,
                        "too_long_policy": self._too_long_policy,
                        "input_root": str(ingested.collection_root.resolve()),
                        "checks_enabled": self._checks_enabled,
                        "execution_consent": effective_consent,
                        "vision_enabled": new_vision,
                        "resolve_enabled": effective_resolution,
                    },
                )

            assert paths is not None
            budget = _RunBudget(budget_config, self._config)
            recorder = CallRecorder(repository, paths.run_id, debug_log)
            reasoning = ReasoningRecorder(
                self._client(recorder),
                paths.out_dir,
                paths.run_id,
                on_reasoning=progress,
            )
            client = _CancelableClient(_BudgetedClient(reasoning, budget), cancel)
            dossiers: list[DossierRecord] = []
            processed: set[str] = set()
            stop_detail: str | None = None
            for paper in ingested.papers:
                if resumed:
                    stored = repository.get_paper(paths.run_id, paper.paper_id)
                    published = paths.out_dir / paper.paper_id / "dossier.json"
                    if (
                        stored is not None
                        and stored.validation_status == "ok"
                        and published.is_file()
                    ):
                        dossier = _load_dossier(published)
                        if dossier is not None:
                            results.append(_stored_paper_result(stored, paths))
                            dossiers.append(dossier)
                            processed.add(paper.paper_id)
                            continue
                if cancel is not None and cancel.is_set():
                    stop_reason = _STOPPED_BY_USER
                    stop_detail = "the user stopped the run"
                    break
                reason = budget.stop_reason()
                if reason is not None:
                    stop_reason = reason
                    stop_detail = budget.detail(reason)
                    break
                recorder.begin_paper(paper.paper_id)
                reasoning.begin_paper(paper.paper_id)
                try:
                    result, error, dossier = self._review_paper(
                        repository,
                        paths,
                        manifest,
                        client,
                        paper,
                        ingested.warnings,
                        debug_log,
                        replace_existing=resumed,
                    )
                except RunCancelled:
                    stop_reason = _STOPPED_BY_USER
                    stop_detail = "the user stopped the run"
                    errors.append(f"{paper.paper_id}: {_STOPPED_BY_USER}")
                    break
                except BudgetExceeded as stop:
                    stop_reason = stop.reason
                    stop_detail = stop.detail
                    errors.append(f"{paper.paper_id}: {stop.reason}: {stop.detail}")
                    break
                except QuotaExceeded as stop:
                    stop_reason = _STOPPED_BY_BUDGET
                    stop_detail = (
                        f"provider quota: {stop.scope.upper()} limit for "
                        f"'{stop.provider_id}/{stop.model}'"
                    )
                    errors.append(f"{paper.paper_id}: quota stop: {stop.message}")
                    break
                results.append(result)
                dossiers.append(dossier)
                processed.add(paper.paper_id)
                if error is not None:
                    errors.append(error)

            for paper in ingested.papers:
                if paper.paper_id in processed:
                    continue
                results.append(
                    PaperResult(
                        paper_id=paper.paper_id,
                        status="not_reviewed",
                        validation_status="not_run",
                        dossier_paths={},
                    )
                )
            # A stop requested while the last paper's final call was in flight
            # must still mark the run stopped: every paper can be published and
            # the loop still ends with an active token and no recorded reason.
            if cancel is not None and cancel.is_set() and stop_reason is None:
                stop_reason = _STOPPED_BY_USER
                stop_detail = "the user stopped the run"
                errors.append(f"run stopped: {_STOPPED_BY_USER}: {stop_detail}")
            elif stop_reason is not None and stop_detail is not None:
                errors.append(f"run stopped: {stop_reason}: {stop_detail}")

            exit_code = _exit_code(results)
            if stop_reason == _STOPPED_BY_USER:
                exit_code = 3
            status = _run_status(results)
            # A user stop is never a complete run, even when every paper was
            # already published before the token was observed.
            if stop_reason == _STOPPED_BY_USER and status == RunStatus.COMPLETE:
                status = RunStatus.PARTIAL
            run_ended_at = _now()
            repository.set_run_status(paths.run_id, status, run_ended_at)
            manifest = manifest.model_copy(update={"ended_at": run_ended_at})
            repository.insert_event(
                paths.run_id,
                "run_finished",
                {
                    "status": status.value,
                    "exit_code": exit_code,
                    "stop_reason": stop_reason,
                },
            )
            if stop_reason is not None:
                repository.insert_event(
                    paths.run_id,
                    "run_stopped",
                    {"reason": stop_reason, "detail": stop_detail},
                )
            if stop_reason == _STOPPED_BY_USER:
                repository.insert_event(
                    paths.run_id,
                    "run_cancelled",
                    {"detail": stop_detail},
                )
            recorder.begin_run_scope()
            reasoning.begin_run_scope()
            artifacts = self._publish_collection_artifacts(
                repository,
                paths,
                manifest,
                ingested,
                dossiers,
                client,
                errors,
            )
            cache_hits = repository.count_cache_hits(paths.run_id)
            resume_command = (
                _resume_command(
                    folder_path.resolve(),
                    paths.out_dir,
                    mock=self._mock,
                    checks_enabled=self._checks_enabled,
                    execution_consent=manifest.execution_consent,
                )
                if exit_code == 3 and any(paper.validation_status != "ok" for paper in results)
                else None
            )
        finally:
            if db is not None:
                db.close()
            if paths is not None:
                release_lock(paths.lock_path)
            if debug_log is not None:
                debug_log.close()

        assert paths is not None
        return RunResult(
            run_id=paths.run_id,
            out_dir=str(paths.out_dir),
            papers=results,
            exit_code=exit_code,
            errors=errors,
            name=manifest.name,
            elapsed_ms=elapsed_ms(manifest.started_at, manifest.ended_at),
            checks_enabled=self._checks_enabled,
            artifacts=artifacts,
            too_long_policy=self._too_long_policy,
            execution_consent=manifest.execution_consent,
            vision_enabled=manifest.vision_enabled,
            isolation_tier=_run_isolation_tier(dossiers),
            cache_hits=cache_hits,
            stop_reason=stop_reason,
            resume_command=resume_command,
            resolve_enabled=manifest.resolve_enabled,
        )

    def resolve_out(self, folder: str | Path | None) -> Path:
        """Return the absolute output directory for ``folder``, without side effects.

        The result is cached, so a caller can print it and then run
        :meth:`start` and be sure both use the same directory (a default path
        carries a timestamp and a random suffix, so it must be computed once).
        This never creates directories or calls a model. A resumed run resolves
        to its existing directory.
        """
        if self._resolved_out is None:
            if self._resume is not None:
                self._resolved_out = self._resume.resolve()
            else:
                if folder is None:
                    raise PreflightError(
                        "no input folder was given",
                        cause="the output directory depends on the input folder name",
                        fix="pass the collection root or paper folder",
                    )
                folder_path = Path(folder).expanduser()
                self._resolved_out = self._resolve_out(folder_path).resolve()
        return self._resolved_out

    def _validated_policy(self, value: str) -> str:
        """Normalize and validate a requested too-long policy."""
        normalized = value.strip().lower()
        if not normalized:
            return ""
        if normalized not in _TOO_LONG_POLICIES:
            raise PreflightError(
                f"unknown too-long policy: {value!r}",
                cause="--on-too-long accepts ask, stop, or summarize",
                fix="pass --on-too-long stop, --on-too-long summarize, or --on-too-long ask",
            )
        return normalized

    def _resolve_policy(self, value: str) -> str:
        """Resolve ``ask`` (or the default) against the interactive terminal."""
        normalized = value.strip().lower()
        if normalized in {"", "ask"}:
            return "ask" if sys.stdin.isatty() else "stop"
        return normalized

    def _effective_budget(self) -> Budget:
        """Merge the CLI overrides with the configured budget."""
        max_requests = (
            self._max_requests
            if self._max_requests is not None
            else self._config.budget.max_requests
        )
        budget_usd = (
            self._budget_usd if self._budget_usd is not None else self._config.budget.budget_usd
        )
        deadline_seconds = self._config.budget.deadline_seconds
        if max_requests is not None and max_requests <= 0:
            raise PreflightError(
                "--max-requests must be greater than zero",
                cause=f"received {max_requests}",
                fix="pass a positive request cap or omit the flag",
            )
        if budget_usd is not None and not math.isfinite(budget_usd):
            raise PreflightError(
                "--budget-usd must be finite",
                cause=f"received {budget_usd}",
                fix="pass a finite budget or omit the flag",
            )
        if budget_usd is not None and budget_usd < 0:
            raise PreflightError(
                "--budget-usd must not be negative",
                cause=f"received {budget_usd}",
                fix="pass a non-negative budget or omit the flag",
            )
        if deadline_seconds is not None and deadline_seconds < 0:
            raise PreflightError(
                "budget.deadline_seconds must not be negative",
                cause=f"received {deadline_seconds}",
                fix="set a non-negative deadline in [budget]",
            )
        return Budget(
            max_requests=max_requests,
            budget_usd=budget_usd,
            deadline_seconds=deadline_seconds,
        )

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

    def _preflight(self, vision_enabled: bool | None = None) -> None:
        """Block spend until every required role resolves with a usable key.

        Mock runs never read a provider key, but they must have a readable
        recorded-response file: a missing or invalid file is a configuration
        error (exit 2), not a per-paper model failure. When ``vision_enabled``
        is true, the optional vision role is checked before the first image.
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
        if vision_enabled:
            self._preflight_vision()

    def _preflight_vision(self) -> None:
        """Require a vision role that can accept images before any spend."""
        problems = validate_capabilities(self._config, [Role.VISION])
        try:
            provider, _model = resolve_provider_config(self._config, Role.VISION)
        except ProviderConfigError as error:
            raise PreflightError(
                "vision is enabled but its role does not resolve",
                cause=str(error),
                fix="assign roles.vision to a configured provider or run with --no-vision",
            ) from None
        if not provider.supports_vision:
            problems.append(
                f"provider '{provider.id}' for role 'vision' does not declare "
                "supports_vision = true"
            )
        if provider.max_context < VISION_MIN_CONTEXT:
            problems.append(
                f"provider '{provider.id}' for role 'vision' declares max_context = "
                f"{provider.max_context}, below the {VISION_MIN_CONTEXT} needed for a figure image"
            )
        if problems:
            raise PreflightError(
                "vision is enabled but its role cannot serve image requests",
                cause="; ".join(problems),
                fix=(
                    "set supports_vision = true on the vision provider, raise its "
                    "max_context, or run with --no-vision"
                ),
            )
        try:
            _ = resolve_provider(self._config, Role.VISION)
        except ProviderKeyError as error:
            raise PreflightError(
                "missing API key for role 'vision'",
                cause=f"environment variable {error.variable} is not set",
                fix=f"export {error.variable} or run with --no-vision",
            ) from None
        except ProviderConfigError as error:
            raise PreflightError(
                str(error),
                cause="role 'vision' does not resolve to a usable provider",
                fix="assign the role to a configured provider or run with --no-vision",
            ) from None

    def _client(self, recorder: CallRecorder) -> LLMClient:
        """Build the injected, mock, or real client with the call recorder."""
        if self._llm is not None:
            return self._llm
        return make_client(
            self._config,
            mock=self._mock,
            responses_path=self._mock_path if self._mock else None,
            call_sink=recorder,
            use_cache=not self._no_cache,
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
        *,
        replace_existing: bool = False,
        parsed_override: ParsedDocument | None = None,
        manifests_override: PageManifests | None = None,
        publish_on_failure: bool = True,
        record_manifest_version: bool = True,
        metadata_extra: dict[str, Any] | None = None,
        checks_enabled: bool | None = None,
    ) -> tuple[PaperResult, str | None, DossierRecord]:
        """Run one paper end to end, publishing either a dossier or a failure.

        Returns the paper result, an optional run error string, and the record
        that was published. The record is the successful dossier or the failed
        system record, and it feeds the collection summary without re-reading
        the published JSON.

        Nothing derived from the review reaches the database until the raw
        record passes lint: candidates, derived values, claims, and verdicts
        stay in local lists. Lint runs before repair so the rules see the
        model-authored text with placeholders intact; repair only expands them
        for the published JSON and Markdown. A lint failure leaves the failed
        system record with no verdicts in the store.

        ``parsed_override`` and ``manifests_override`` let a release re-review
        reuse the re-classified source; ``publish_on_failure=False`` keeps a
        failed release from replacing the good dossier.
        """

        if checks_enabled is not None:
            self._checks_enabled = checks_enabled

        def log_event(event: str, payload: dict[str, Any]) -> None:
            """Write one debug event for this paper, when debug logging is on."""
            sink = debug_log
            if sink is not None:
                sink.write(event, paper.paper_id, payload)

        started_at = _now()
        repository.insert_event(paths.run_id, "paper_started", {"paper_id": paper.paper_id})
        log_event(
            "resolution_toggle",
            {"paper_id": paper.paper_id, "enabled": manifest.resolve_enabled},
        )
        parsed: ParsedDocument | None = parsed_override
        manifests: PageManifests | None = manifests_override
        execution_artifact: ExecutionArtifact | None = None
        phase = "ingest"

        try:
            log_event(
                "ingest",
                {
                    "files": [record.model_dump(mode="json") for record in paper.files],
                    "warnings": list(ingest_warnings),
                },
            )
            if parsed is None:
                phase = "parse"
                parsed = parse_folder(
                    paper.files,
                    paper.paper_id,
                    paper.path,
                    caps=self._config.caps,
                )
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
            if manifests is None:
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
            if (
                record_manifest_version
                and repository.get_active_manifest_version(paths.run_id, paper.paper_id) is None
            ):
                repository.insert_manifest_version(
                    ManifestVersion(
                        run_id=paths.run_id,
                        paper_id=paper.paper_id,
                        version=1,
                        hash=manifests.visible_hash,
                        visible=_visible_manifest_ids(parsed, manifests),
                        held=[asdict(record) for record in manifests.held],
                        reason="initial",
                        actor="run",
                        created_at=_now(),
                        active=True,
                    )
                )

            paper_client = _QuarantineArmedClient(
                client,
                _quarantine_texts(parsed, manifests),
            )
            resolution = ResourceResolution()
            if manifest.resolve_enabled:
                phase = "resolve"
                resolution = self._resolve_resources(
                    repository,
                    paths,
                    paper,
                    parsed,
                    manifests,
                    log_event,
                )
                repository.insert_event(
                    paths.run_id,
                    "resolution_finished",
                    {
                        "paper_id": paper.paper_id,
                        **_resolution_summary(resolution),
                    },
                )
            phase = "extract"
            claims = extract_claims(
                parsed,
                manifests.visible_spans,
                paper_client,
                policy_module,
                self._config.caps,
            )
            log_event(
                "claims_extracted",
                {"claims": [claim.model_dump(mode="json") for claim in claims]},
            )
            phase = "classify_claims"
            typed_claims = classify_types(claims, paper_client, policy_module)
            log_event(
                "claims_typed",
                {"claims": [claim.model_dump(mode="json") for claim in typed_claims]},
            )
            too_long = self._too_long_estimate(parsed, manifests, typed_claims)
            if too_long is not None and too_long.over_threshold:
                phase = "too_long"
                return self._publish_too_long(
                    repository,
                    paths,
                    paper,
                    parsed,
                    manifests,
                    typed_claims,
                    too_long,
                    ingest_warnings,
                    paper_client,
                    debug_log,
                    log_event,
                    started_at=started_at,
                    replace_existing=replace_existing,
                    publish_on_failure=publish_on_failure,
                    metadata_extra=metadata_extra,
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
            vision_needs: list[VisionNeed] = []
            review_parsed = (
                replace(parsed, files=[*parsed.files, *resolution.files])
                if resolution.files
                else parsed
            )
            dossier = review_paper(
                review_parsed,
                manifests.visible_spans,
                typed_claims,
                paper_client,
                policy_module,
                manifest,
                derived_sink=derived_values.append,
                candidate_sink=collect_candidate,
                debug_sink=review_sink,
                vision_sink=lambda values: vision_needs.extend(values),
                resource_spans=resolution.spans,
                resource_catalog=resolution.cards,
            )
            metadata: dict[str, Any] = {
                **dossier.metadata,
                "warnings": _merged_warnings(ingest_warnings, manifests),
                **(metadata_extra or {}),
            }
            if manifest.resolve_enabled:
                metadata.update(_resource_metadata(resolution))
            dossier = dossier.model_copy(
                update={
                    "excluded_files": list(manifests.excluded_files),
                    "metadata": metadata,
                }
            )
            if manifest.vision_enabled:
                phase = "vision"
                dossier = self._apply_vision_stage(
                    dossier,
                    vision_needs,
                    parsed,
                    manifests,
                    paper,
                    paper_client,
                    paths,
                    repository,
                    log_event,
                )
            dossier = _normalize_consent_section(dossier, manifest.execution_consent)
            phase = "checks"
            checks = self._checks(parsed, typed_claims, paper)
            inspection: InspectorOutcome | None = None
            if manifest.execution_consent == _EXECUTION_CONSENT_ALLOWED:
                phase = "inspect"
                inspection = self._inspect(
                    repository,
                    paths,
                    paper,
                    parsed,
                    manifests,
                    typed_claims,
                    paper_client,
                    log_event,
                    resolver_enabled=manifest.resolve_enabled,
                    resource_slices=resolution.slices,
                )
                execution_artifact = build_execution_artifact(
                    run_id=paths.run_id,
                    paper_id=paper.paper_id,
                    paper_dir=paper.path,
                    executions=inspection.executions,
                    audit=inspection.audit,
                )
                checks.extend(inspection.checks)
            spans_by_id = {span.span_id: span for span in manifests.visible_spans}
            dossier = apply_checks(dossier, checks, spans_by_id)
            if inspection is not None:
                dossier = _apply_execution_outcome(dossier, inspection)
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
        except RunCancelled:
            raise
        except QuotaExceeded:
            raise
        except BudgetExceeded:
            raise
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
            if not publish_on_failure:
                return (
                    PaperResult(
                        paper_id=paper.paper_id,
                        status=failed.status.value,
                        validation_status="not_run",
                        dossier_paths={},
                        error=reason,
                        elapsed_ms=elapsed_ms(started_at, _now()),
                    ),
                    f"{paper.paper_id}: {reason}",
                    failed,
                )
            published = _publish(
                paths,
                paper.paper_id,
                failed,
                repository
                if manifests is None
                else _RunResolver(repository, manifests, paper.paper_id),
                replace_existing=replace_existing,
                execution_artifact=execution_artifact,
            )
            ended_at = self._record_paper(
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
                    elapsed_ms=elapsed_ms(started_at, ended_at),
                ),
                f"{paper.paper_id}: {reason}",
                failed,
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
            published = _publish(
                paths,
                paper.paper_id,
                dossier,
                resolver,
                replace_existing=replace_existing,
                execution_artifact=execution_artifact,
            )
            ended_at = self._record_paper(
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
                    elapsed_ms=elapsed_ms(started_at, ended_at),
                ),
                None,
                dossier,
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
        if not publish_on_failure:
            return (
                PaperResult(
                    paper_id=paper.paper_id,
                    status=failed.status.value,
                    validation_status=_VALIDATION_FAILED,
                    dossier_paths={},
                    error=_VALIDATION_FAILED,
                    elapsed_ms=elapsed_ms(started_at, _now()),
                ),
                f"{paper.paper_id}: {_VALIDATION_FAILED}",
                failed,
            )
        published = _publish(
            paths,
            paper.paper_id,
            failed,
            resolver,
            replace_existing=replace_existing,
            execution_artifact=execution_artifact,
        )
        validation_path = write_validation(paths, paper.paper_id, report)
        published["validation"] = str(validation_path)
        ended_at = self._record_paper(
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
                elapsed_ms=elapsed_ms(started_at, ended_at),
            ),
            f"{paper.paper_id}: {_VALIDATION_FAILED}",
            failed,
        )

    def rereview_for_release(
        self,
        repository: Repository,
        paths: RunPaths,
        manifest: RunManifest,
        paper: PaperFolder,
        ingest_warnings: list[str],
        parsed: ParsedDocument,
        manifests: PageManifests,
        recorder: CallRecorder,
        *,
        checks_enabled: bool = True,
        metadata_extra: dict[str, Any] | None = None,
        debug_log: DebugLog | None = None,
    ) -> tuple[PaperResult, str | None, DossierRecord]:
        """Re-review one paper with a released manifest, never publishing a failure.

        This is the release variant of the per-paper pipeline: it reuses the
        re-parsed source and the new manifest, keeps the prior dossier on any
        failure, and does not write a new manifest version (the release service
        does that only after this returns a validated result).
        """
        if self._llm is not None:
            client = self._llm
        else:
            self._preflight(manifest.vision_enabled)
            client = self._client(recorder)
        self._too_long_policy = manifest.too_long_policy or "stop"
        return self._review_paper(
            repository,
            paths,
            manifest,
            client,
            paper,
            ingest_warnings,
            debug_log,
            replace_existing=True,
            parsed_override=parsed,
            manifests_override=manifests,
            publish_on_failure=False,
            record_manifest_version=False,
            metadata_extra=metadata_extra,
            checks_enabled=checks_enabled,
        )

    def publish_release_artifacts(
        self,
        repository: Repository,
        paths: RunPaths,
        manifest: RunManifest,
        ingested: FileManifest,
        client: LLMClient | None,
        errors: list[str],
        recorder: CallRecorder,
    ) -> dict[str, str]:
        """Regenerate the collection artifacts after a successful release."""
        if client is None:
            if self._llm is not None:
                client = self._llm
            else:
                self._preflight(manifest.vision_enabled)
                client = self._client(recorder)
        recorder.begin_run_scope()
        dossiers: list[DossierRecord] = []
        for paper in ingested.papers:
            dossier = _load_dossier(paths.out_dir / paper.paper_id / "dossier.json")
            if dossier is not None:
                dossiers.append(dossier)
        return self._publish_collection_artifacts(
            repository,
            paths,
            manifest,
            ingested,
            dossiers,
            client,
            errors,
        )

    def _too_long_estimate(
        self,
        parsed: ParsedDocument,
        manifests: PageManifests,
        claims: list[Claim],
    ) -> TooLongEstimate | None:
        """Estimate the full review request against the reviewer provider."""
        try:
            provider, _model = resolve_provider_config(self._config, Role.REVIEWER)
        except ProviderConfigError:
            return None
        if provider.max_context <= 0:
            return None
        return estimate_review(
            parsed,
            manifests.visible_spans,
            claims,
            policy_module,
            max_context=provider.max_context,
            threshold=self._config.too_long_threshold,
            max_output_tokens=provider.max_output_tokens,
        )

    def _publish_too_long(
        self,
        repository: Repository,
        paths: RunPaths,
        paper: PaperFolder,
        parsed: ParsedDocument,
        manifests: PageManifests,
        claims: list[Claim],
        estimate: TooLongEstimate,
        ingest_warnings: list[str],
        client: LLMClient,
        debug_log: DebugLog | None,
        log_event: Callable[[str, dict[str, Any]], None],
        *,
        started_at: str,
        replace_existing: bool,
        publish_on_failure: bool = True,
        metadata_extra: dict[str, Any] | None = None,
    ) -> tuple[PaperResult, str | None, DossierRecord]:
        """Apply the effective too-long policy and publish an honest record."""
        del claims
        policy = self._too_long_policy
        if policy == "ask":
            policy = self._ask_too_long_policy(paper.paper_id)
        extract = build_extract(parsed, manifests.visible_spans)
        warnings = _merged_warnings(ingest_warnings, manifests)
        fallback_reason: str | None = None
        if policy == "summarize":
            try:
                record = build_summarize_dossier(
                    parsed=parsed,
                    visible_spans=manifests.visible_spans,
                    client=client,
                    policy=policy_module,
                    policy_version=POLICY_VERSION,
                    estimate=estimate,
                    extract=extract,
                    parse_quality=_parse_quality(parsed),
                    excluded_files=_excluded_files(manifests),
                    warnings=warnings,
                )
            except TooLongReviewError as error:
                fallback_reason = error.reason
                warnings = sorted(
                    dict.fromkeys(
                        [
                            *warnings,
                            f"too-long summarize fell back to stop: {error.reason}",
                        ]
                    )
                )
                record = build_stop_dossier(
                    paper_id=paper.paper_id,
                    policy_version=POLICY_VERSION,
                    estimate=estimate,
                    extract=extract,
                    parse_quality=_parse_quality(parsed),
                    excluded_files=_excluded_files(manifests),
                    warnings=warnings,
                )
                policy = "stop"
        else:
            record = build_stop_dossier(
                paper_id=paper.paper_id,
                policy_version=POLICY_VERSION,
                estimate=estimate,
                extract=extract,
                parse_quality=_parse_quality(parsed),
                excluded_files=_excluded_files(manifests),
                warnings=warnings,
            )

        resolver = _RunResolver(repository, manifests, paper.paper_id)
        if metadata_extra:
            record = record.model_copy(update={"metadata": {**record.metadata, **metadata_extra}})
        report = lint(record, resolver, paths.run_id)
        log_event(
            "too_long",
            {
                "policy": policy,
                "fallback_reason": fallback_reason,
                "estimate": estimate.as_metadata(),
                "sections_not_assessed": extract.sections_not_assessed,
                "validation": report.model_dump(mode="json"),
            },
        )
        if not report.ok:
            failed = failure_dossier(
                paper.paper_id,
                "too_long_invalid",
                POLICY_VERSION,
                parse_quality=_parse_quality(parsed),
                excluded_files=_excluded_files(manifests),
            ).model_copy(update={"metadata": {"warnings": warnings}})
            if not publish_on_failure:
                return (
                    PaperResult(
                        paper_id=paper.paper_id,
                        status=failed.status.value,
                        validation_status=_VALIDATION_FAILED,
                        dossier_paths={},
                        error="too_long_invalid",
                        elapsed_ms=elapsed_ms(started_at, _now()),
                    ),
                    f"{paper.paper_id}: too_long_invalid",
                    failed,
                )
            published = _publish(
                paths,
                paper.paper_id,
                failed,
                resolver,
                replace_existing=replace_existing,
            )
            validation_path = write_validation(paths, paper.paper_id, report)
            published["validation"] = str(validation_path)
            ended_at = self._record_paper(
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
                    "reason": "too_long_invalid",
                    "findings": len(report.findings),
                },
            )
            return (
                PaperResult(
                    paper_id=paper.paper_id,
                    status=failed.status.value,
                    validation_status=_VALIDATION_FAILED,
                    dossier_paths=published,
                    error="too_long_invalid",
                    elapsed_ms=elapsed_ms(started_at, ended_at),
                ),
                f"{paper.paper_id}: too_long_invalid",
                failed,
            )

        record = repair(record, resolver)
        published = _publish(
            paths,
            paper.paper_id,
            record,
            resolver,
            replace_existing=replace_existing,
        )
        ended_at = self._record_paper(
            repository,
            paths.run_id,
            record,
            started_at,
            validation_status="ok",
        )
        repository.insert_event(
            paths.run_id,
            "paper_too_long",
            {
                "paper_id": paper.paper_id,
                "policy": policy,
                "sections_not_assessed": list(record.sections_not_assessed),
                "estimate": estimate.as_metadata(),
            },
        )
        return (
            PaperResult(
                paper_id=paper.paper_id,
                status=PaperStatus.TOO_LONG.value,
                validation_status="ok",
                dossier_paths=published,
                error=TOO_LONG_REASON,
                elapsed_ms=elapsed_ms(started_at, ended_at),
            ),
            None,
            record,
        )

    @staticmethod
    def _ask_too_long_policy(paper_id: str) -> str:
        """Ask the user on a TTY; default to ``stop`` on any unusable answer."""
        if not sys.stdin.isatty():
            return "stop"
        sys.stderr.write(
            f"paper {paper_id} exceeds the reviewer context; "
            "[s]top or use the deterministic [u]summary? [s] "
        )
        sys.stderr.flush()
        try:
            answer = input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            return "stop"
        if answer in {"u", "summarize", "summary"}:
            return "summarize"
        return "stop"

    def _publish_collection_artifacts(
        self,
        repository: Repository,
        paths: RunPaths,
        manifest: RunManifest,
        ingested: FileManifest,
        dossiers: list[DossierRecord],
        client: LLMClient,
        errors: list[str],
    ) -> dict[str, str]:
        """Publish the index and run log first, then the collection summary.

        Each artifact is written under the run staging directory and moved into
        place with one atomic replace. A failure to render one artifact is
        recorded in the run errors and does not discard the others or change
        the per-paper exit code.
        """
        artifacts: dict[str, str] = {}
        try:
            summary = self._collection_summary(
                repository,
                paths,
                manifest,
                ingested,
                dossiers,
                client,
                errors,
            )
        except Exception as error:  # noqa: BLE001 - the run keeps its paper results
            errors.append(f"collection_summary: {type(error).__name__}: {error}")
            summary = failed_summary("summary_build_failed", summarizer_reason=type(error).__name__)

        try:
            entries = _index_entries(repository, paths, ingested)
            index_content = render_index(entries, paths.run_id, name=manifest.name)
            artifacts["index"] = str(_publish_text(paths, "index.md", index_content))
        except Exception as error:  # noqa: BLE001 - artifacts must not hide paper results
            errors.append(f"index: {type(error).__name__}: {error}")

        try:
            run_log = build_run_log(
                repository,
                paths.run_id,
                summary=RunLogSummary(
                    status=summary.status,
                    reason=summary.reason,
                    summarizer=RunLogSummarizer(
                        status=summary.summarizer_status,
                        reason=summary.summarizer_reason,
                    ),
                ),
            )
            artifacts["run_log"] = str(_publish_text(paths, "run_log.json", run_log_json(run_log)))
        except Exception as error:  # noqa: BLE001 - the summary can still be published
            errors.append(f"run_log: {type(error).__name__}: {error}")

        try:
            summary_content = render_collection_summary(
                summary.record,
                run_id=paths.run_id,
                status=summary.status,
                reason=summary.reason,
                assessed_papers=summary.assessed_papers,
                summarizer_status=summary.summarizer_status,
                summarizer_reason=summary.summarizer_reason,
                synthesis=summary.synthesis,
            )
        except Exception as error:  # noqa: BLE001 - publish a minimal failed record instead
            errors.append(f"collection_summary render: {type(error).__name__}: {error}")
            summary_content = _minimal_summary(paths.run_id, summary)
        try:
            artifacts["collection_summary"] = str(
                _publish_text(paths, "collection_summary.md", summary_content)
            )
        except Exception as error:  # noqa: BLE001 - never invent a summary
            errors.append(f"collection_summary: {type(error).__name__}: {error}")

        return artifacts

    def _collection_summary(
        self,
        repository: Repository,
        paths: RunPaths,
        manifest: RunManifest,
        ingested: FileManifest,
        dossiers: list[DossierRecord],
        client: LLMClient,
        errors: list[str],
    ) -> SummaryBuild:
        """Build, optionally summarize, and validate the collection record."""
        successful = [dossier for dossier in dossiers if dossier.status is PaperStatus.OK]
        try:
            derivation = derive_collection_summary(successful, ingested.papers, manifest)
        except Exception as error:  # noqa: BLE001 - publish a failed record instead
            errors.append(f"collection_summary derivation: {type(error).__name__}: {error}")
            return failed_summary("derivation_failed", summarizer_reason=type(error).__name__)
        if len(successful) < 2:
            return not_assessed_summary(len(successful))

        resolver = _CollectionResolver(
            repository,
            paths.run_id,
            [paper.paper_id for paper in ingested.papers],
        )

        def fallback(reason: str) -> SummaryBuild:
            """Validate and return the deterministic record, or a failed record."""
            try:
                report = validate_collection_summary(derivation.record, resolver)
            except Exception as error:  # noqa: BLE001 - validation must not crash the run
                errors.append(f"collection_summary validation: {type(error).__name__}: {error}")
                return failed_summary(
                    "deterministic_summary_invalid",
                    summarizer_reason=type(error).__name__,
                )
            if not report.ok:
                errors.append("collection_summary: deterministic summary failed validation")
                return failed_summary(
                    "deterministic_summary_invalid",
                    summarizer_reason=reason,
                )
            return deterministic_summary(
                derivation,
                reason,
                assessed_papers=len(successful),
            )

        if not summarizer_configured(self._config):
            return fallback("role_not_configured")

        try:
            response = client.complete(
                Role.SUMMARIZER,
                build_summary_request(derivation.record, successful, run_id=paths.run_id),
            )
        except RunCancelled:
            # The papers are already published; a stopped run must still get
            # its deterministic collection summary instead of losing artifacts.
            return fallback(_STOPPED_BY_USER)
        except (LLMError, ProviderKeyError, ProviderConfigError) as error:
            return fallback(_summarizer_failure_reason(error))
        except Exception as error:  # noqa: BLE001 - the run must not fail for the summarizer
            return fallback(type(error).__name__)

        try:
            candidate, synthesis = apply_summary_response(derivation.record, response)
        except SummaryResponseError as error:
            return fallback(error.reason)
        try:
            report = validate_collection_summary(candidate, resolver)
        except Exception as error:  # noqa: BLE001 - model prose is never trusted blindly
            errors.append(f"collection_summary validation: {type(error).__name__}: {error}")
            return fallback("invalid_summary")
        if not report.ok:
            errors.append("collection_summary: model summary failed validation")
            return fallback("invalid_summary")
        return model_summary(
            candidate,
            assessed_papers=len(successful),
            synthesis=synthesis,
        )

    def _resolve_resources(
        self,
        repository: Repository,
        paths: RunPaths,
        paper: PaperFolder,
        parsed: ParsedDocument,
        manifests: PageManifests,
        log_event: Callable[[str, dict[str, Any]], None],
    ) -> ResourceResolution:
        """Resolve in-scope visible identifiers and persist the audit trail."""
        files_by_path = {record.path: record for record in parsed.files}
        identifiers = extract_identifiers(
            manifests.visible_spans,
            files_by_path,
            scope=resource_scope(manifests.visible_spans, files_by_path),
        )
        paper_authors = extract_paper_author_surnames(manifests.visible_spans)
        log_event(
            "resolution_started",
            {
                "paper_id": paper.paper_id,
                "identifiers": [
                    {
                        "identifier": item.identifier,
                        "kind": item.kind,
                        "span_id": item.span_id,
                    }
                    for item in identifiers
                ],
                "paper_authors": paper_authors,
            },
        )
        resolver = self._resource_resolver
        owned = resolver is None
        if resolver is None and self._mock:
            # A mock run is offline by contract; never open a network client.
            log_event(
                "resolution_skipped",
                {"paper_id": paper.paper_id, "reason": "mock_mode_has_no_network"},
            )
            repository.insert_event(
                paths.run_id,
                "resolution_skipped",
                {"paper_id": paper.paper_id, "reason": "mock_mode_has_no_network"},
            )
            return ResourceResolution(identifiers=identifiers)
        if resolver is None:
            resolver = Resolver(cache_dir=self._resource_cache_dir())
        try:
            resolution = run_resolution(
                identifiers,
                resolver,
                run_id=paths.run_id,
                paper_id=paper.paper_id,
                paper_authors=paper_authors,
            )
        finally:
            if owned:
                resolver.close()
        for fetch in resolution.fetches:
            repository.insert_fetch(fetch)
            fetch_event = {
                "paper_id": paper.paper_id,
                "identifier": fetch.identifier,
                "url": fetch.url,
                "resource_type": None if fetch.resource_type is None else fetch.resource_type.value,
                "failure_class": fetch.failure_class,
                "access_status": None if fetch.access_status is None else fetch.access_status.value,
                "http_status": fetch.http_status,
                "sha256": fetch.sha256,
            }
            repository.insert_event(paths.run_id, "resolution_fetch", fetch_event)
            log_event("resolution_fetch", fetch_event)
        for card in resolution.cards:
            repository.insert_resource(paths.run_id, card, _now())
        if resolution.spans:
            repository.insert_spans(paths.run_id, paper.paper_id, resolution.spans)
        log_event(
            "resolution",
            {
                "paper_id": paper.paper_id,
                **_resolution_summary(resolution),
            },
        )
        return resolution

    def _resource_cache_dir(self) -> Path:
        """Return ``<data_root>/cache/resources`` for fetched bodies."""
        data_root = (
            self._config.data_root
            or os.environ.get("AIVONY_DATA_ROOT")
            or str(_DEFAULT_AIVONY_ROOT)
        )
        return Path(data_root).expanduser() / "cache" / "resources"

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

    def _inspect(
        self,
        repository: Repository,
        paths: RunPaths,
        paper: PaperFolder,
        parsed: ParsedDocument,
        manifests: PageManifests,
        claims: list[Claim],
        client: LLMClient,
        log_event: Callable[[str, dict[str, Any]], None],
        *,
        resolver_enabled: bool = False,
        resource_slices: dict[str, ResourceSlice] | None = None,
    ) -> InspectorOutcome:
        """Run the optional tool loop or record why it fell back.

        The capability check happens before the first model token: a missing
        tool-capable role, a mock transport, or an unusable provider returns a
        fallback outcome and the deterministic checks stay the only path. The
        dedicated ``inspector`` role is preferred; with consent, the
        ``reviewer`` can act as the tool model instead.
        """
        role, reason = tool_loop_role(self._config, allow_exec=True, mock=self._mock)
        if role is not None and self._llm is None:
            # The role key is checked before spend; a missing key is a fallback,
            # never a half-run or a failed paper.
            try:
                _ = resolve_provider(self._config, role)
            except ProviderKeyError:
                reason = f"{role.value}_key_unavailable"
                role = None
            except ProviderConfigError:
                reason = f"{role.value}_provider_not_configured"
                role = None
        if role is None:
            outcome = InspectorOutcome(status=CheckStatus.NOT_RUN, reason=reason)
            log_event("inspection", {"status": outcome.status.value, "reason": reason})
            repository.insert_event(
                paths.run_id,
                "execution_fallback",
                {"paper_id": paper.paper_id, "reason": reason},
            )
            return outcome

        cap = (
            self._config.caps.inspector_tool_calls
            if role is Role.INSPECTOR
            else self._config.caps.reviewer_tool_calls
        )
        sandbox_root = paths.staging_dir / "sandbox"
        sandbox_root.mkdir(parents=True, exist_ok=True)
        outcome = run_inspector(
            client,
            run_id=paths.run_id,
            paper_id=paper.paper_id,
            claims=claims,
            parsed=parsed,
            files=paper.files,
            visible_spans=manifests.visible_spans,
            paper_dir=paper.path,
            caps=self._config.caps,
            sandbox=Sandbox(root=sandbox_root),
            allow_exec=True,
            role=role,
            max_calls=cap,
            quarantined_files=frozenset(record.file for record in manifests.quarantine),
            resolver_enabled=resolver_enabled,
            resource_slices=resource_slices,
        )
        for execution in outcome.executions:
            if repository.get_execution(execution.execution_id) is not None:
                continue
            repository.insert_execution(execution)
            repository.insert_event(
                paths.run_id,
                "execution_recorded",
                {
                    "paper_id": paper.paper_id,
                    "execution_id": execution.execution_id,
                    "command": execution.command,
                    "isolation_tier": execution.isolation_tier.value,
                    "exit_code": execution.exit_code,
                    "duration_ms": execution.duration_ms,
                    "failure_class": execution.failure_class,
                },
            )
            if execution.failure_class is not None:
                repository.insert_event(
                    paths.run_id,
                    "execution_failed",
                    {
                        "paper_id": paper.paper_id,
                        "execution_id": execution.execution_id,
                        "failure_class": execution.failure_class,
                    },
                )
        log_event(
            "inspection",
            {
                "role": role.value,
                "status": outcome.status.value,
                "reason": outcome.reason,
                "isolation_tier": outcome.isolation_tier.value,
                "tool_calls": outcome.audit,
                "executions": [
                    execution.model_dump(mode="json") for execution in outcome.executions
                ],
            },
        )
        if outcome.audit:
            repository.insert_event(
                paths.run_id,
                "inspection_tool_calls",
                {
                    "paper_id": paper.paper_id,
                    "status": outcome.status.value,
                    "reason": outcome.reason,
                    "calls": outcome.audit,
                },
            )
        return outcome

    def _apply_vision_stage(
        self,
        dossier: DossierRecord,
        needs: list[VisionNeed],
        parsed: ParsedDocument,
        manifests: PageManifests,
        paper: PaperFolder,
        client: LLMClient,
        paths: RunPaths,
        repository: Repository,
        log_event: Callable[[str, dict[str, Any]], None],
    ) -> DossierRecord:
        """Run the bounded vision stage and attach only validated spans.

        The stage consumes exactly the reviewer's needs. A missing role or a
        failed call stores no span and leaves the dependent claim in its honest
        ``vision_disabled`` state. Images and full transcriptions never reach
        the dossier metadata or the event payloads.
        """
        cap = max(0, min(self._config.caps.vision_calls_per_paper, VISION_CALL_CAP))
        role_config = self._config.roles.get(Role.VISION)
        configured_model = (
            None if role_config is None or not role_config.model else role_config.model
        )
        ready, unavailable_reason = self._vision_stage_ready()
        if not needs:
            outcome = VisionOutcome.not_run([], reason="no_vision_needs", cap=cap)
        elif not ready:
            outcome = VisionOutcome.not_run(
                needs,
                reason=unavailable_reason,
                cap=cap,
            )
        else:
            existing_ids = {span.span_id for span in manifests.visible_spans}
            existing_ids.update(
                span.span_id
                for span in repository.get_spans(
                    paths.run_id,
                    paper.paper_id,
                    visible_only=False,
                )
            )

            def on_request(attempt: VisionAttempt) -> None:
                payload: dict[str, Any] = {
                    "paper_id": paper.paper_id,
                    "claim_ids": list(attempt.claim_ids),
                    "file": attempt.need.figure_locator.file,
                    "page": attempt.page,
                    "bbox": list(attempt.bbox),
                    "image_hash": attempt.image_hash,
                    "image_path": attempt.image_path,
                    "configured_model": configured_model,
                }
                log_event("vision_requested", payload)
                repository.insert_event(paths.run_id, "vision_requested", payload)

            outcome = transcribe_vision_needs(
                needs,
                paper_id=paper.paper_id,
                parsed=parsed,
                paper_dir=paper.path,
                claims={claim.id: claim.text for claim in dossier.main_claims},
                client=client,
                caps=self._config.caps,
                run_dir=paths.out_dir,
                is_quarantined=lambda locator: _vision_locator_is_quarantined(
                    repository,
                    manifests,
                    parsed,
                    paper.paper_id,
                    locator,
                ),
                existing_span_ids=existing_ids,
                on_request=on_request,
            )

        for result in outcome.results:
            if result.span is not None:
                repository.insert_span(paths.run_id, paper.paper_id, result.span)
                payload: dict[str, Any] = {
                    "paper_id": paper.paper_id,
                    "span_id": result.span.span_id,
                    "claim_ids": list(result.claim_ids),
                    "file": result.span.file,
                    "page": result.span.page,
                    "bbox": None if result.bbox is None else list(result.bbox),
                    "image_hash": result.image_hash,
                    "image_path": result.image_path,
                    "model_version": result.model_version,
                    "image_tokens": result.image_tokens,
                    "chars": len(result.span.text),
                }
                log_event("vision_transcribed", payload)
                repository.insert_event(paths.run_id, "vision_transcribed", payload)
                continue
            payload = {
                "paper_id": paper.paper_id,
                "claim_ids": list(result.claim_ids),
                "file": result.need.figure_locator.file,
                "page": getattr(result.need.figure_locator, "page", None),
                "reason": result.reason,
                "image_hash": result.image_hash,
                "image_path": result.image_path,
                "model_version": result.model_version,
                "configured_model": configured_model,
            }
            log_event("vision_failed", payload)
            repository.insert_event(paths.run_id, "vision_failed", payload)

        dossier = apply_vision_transcriptions(
            dossier,
            outcome.transcriptions,
            policy_module,
        )
        dossier = downgrade_vision_claims(dossier, outcome.failed_claim_ids)
        vision_metadata = outcome.metadata()
        if configured_model is not None:
            vision_metadata["configured_model"] = configured_model
        metadata = {**dossier.metadata, "vision": vision_metadata}
        log_event("vision", vision_metadata)
        return dossier.model_copy(update={"metadata": metadata})

    def _vision_stage_ready(self) -> tuple[bool, str]:
        """Whether a vision call can be attempted for this run."""
        if self._llm is not None:
            return True, "injected_client"
        if self._mock:
            if vision_role_configured(self._config):
                return True, "mock_role_configured"
            return False, "no_vision_role"
        return True, "ready"

    def _record_paper(
        self,
        repository: Repository,
        run_id: str,
        dossier: DossierRecord,
        started_at: str,
        *,
        validation_status: str,
    ) -> str:
        """Upsert the per-paper run record and return its end timestamp."""
        ended_at = _now()
        repository.upsert_paper(
            PaperRecord(
                run_id=run_id,
                paper_id=dossier.paper_id,
                title=dossier.title,
                status=dossier.status,
                failure_reason=dossier.failure_reason,
                sections_not_assessed=list(dossier.sections_not_assessed),
                started_at=started_at,
                ended_at=ended_at,
                cost_usd=repository.paper_cost_usd(run_id, dossier.paper_id),
                validation_status=validation_status,
            )
        )
        return ended_at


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

    def get_resource(
        self,
        run_id: str,
        paper_id: str,
        resource_id: str,
    ) -> ResourceCard | None:
        """Return one stored resource card for the linter's audit check."""
        return self._repository.get_resource(run_id, paper_id, resource_id)


class _CollectionResolver:
    """Cross-paper resolver for collection-summary validation.

    Every lookup names the paper that owns the claim or span. This is the
    difference from ``_RunResolver``: span and claim IDs restart per paper, so a
    summary citation must be checked against the paper it names.
    """

    def __init__(
        self,
        repository: Repository,
        run_id: str,
        paper_ids: list[str],
    ) -> None:
        self._repository: Repository = repository
        self._run_id: str = run_id
        self._paper_ids: frozenset[str] = frozenset(paper_ids)

    def has_paper(self, paper_id: str) -> bool:
        """Whether the run ingested ``paper_id``."""
        return paper_id in self._paper_ids

    def get_claim(self, paper_id: str, claim_id: str) -> Claim | None:
        """Return one stored claim of ``paper_id``, if present."""
        for claim in self._repository.get_claims(self._run_id, paper_id):
            if claim.id == claim_id:
                return claim
        return None

    def resolve_locator(self, paper_id: str, locator: Locator) -> Span | None:
        """Return a stored span of ``paper_id`` that contains ``locator``."""
        for span in self._repository.get_spans(
            self._run_id,
            paper_id,
            visible_only=False,
        ):
            try:
                stored = span.to_locator()
            except ValueError:
                continue
            if _locator_matches(locator, stored):
                return span
        return None

    def is_quarantined(
        self,
        paper_id: str,
        *,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
    ) -> bool:
        """Whether a span, file, or file page of ``paper_id`` is quarantined."""
        return self._repository.is_quarantined(
            span_id=span_id,
            file=file,
            page=page,
            paper_id=paper_id,
        )


def _locator_matches(reference: Locator, stored: Locator) -> bool:
    """Whether a citation points at or inside a stored span locator."""
    if locator_stable_str(reference) == locator_stable_str(stored):
        return True
    if isinstance(reference, PageSpan) and isinstance(stored, PageSpan):
        return (
            reference.file == stored.file
            and reference.page == stored.page
            and stored.char_start <= reference.char_start
            and reference.char_end <= stored.char_end
        )
    if isinstance(reference, SectionSpan) and isinstance(stored, SectionSpan):
        return (
            reference.file == stored.file
            and reference.section == stored.section
            and stored.char_start <= reference.char_start
            and reference.char_end <= stored.char_end
        )
    if isinstance(reference, FigureCaption) and isinstance(stored, FigureCaption):
        return (
            reference.file == stored.file
            and reference.page == stored.page
            and reference.figure_id == stored.figure_id
            and stored.char_start <= reference.char_start
            and reference.char_end <= stored.char_end
        )
    return False


def _publish_text(paths: RunPaths, name: str, content: str) -> Path:
    """Stage one run-level artifact and move it into place atomically."""
    staged = paths.staging_dir / name
    _ = staged.write_text(content, encoding="utf-8", newline="\n")
    target = paths.out_dir / name
    os.replace(staged, target)
    return target


def _minimal_summary(run_id: str, summary: SummaryBuild) -> str:
    """Render a last-resort failed summary when the normal renderer cannot run."""
    reason = summary.reason or "summary_not_produced"
    lines = [
        f"# Collection summary: {' '.join(run_id.split())}",
        "",
        "- **Status:** failed",
        f"- **Reason:** {' '.join(reason.split())}",
        f"- **Summarizer:** {' '.join(summary.summarizer_status.split())}",
        "",
        (
            "No cross-paper finding is reported because the collection summary could "
            "not be produced."
        ),
        "",
    ]
    return "\n".join(lines)


def _index_entries(
    repository: Repository,
    paths: RunPaths,
    ingested: FileManifest,
) -> list[IndexEntry]:
    """Build one index row for every ingested paper, including unreviewed ones."""
    entries: list[IndexEntry] = []
    for paper in ingested.papers:
        record = repository.get_paper(paths.run_id, paper.paper_id)
        dossier = _load_dossier(paths.out_dir / paper.paper_id / "dossier.json")
        entries.append(_index_entry(paper.paper_id, record, dossier))
    return entries


def _index_entry(
    paper_id: str,
    record: PaperRecord | None,
    dossier: DossierRecord | None,
) -> IndexEntry:
    """Project one stored paper and its published dossier into an index row."""
    if record is None:
        return IndexEntry(
            paper_id=paper_id,
            title=None,
            status="not_reviewed",
            reason=None,
            recommendation=None,
            recommendation_confidence=None,
            recommendation_confidence_percent=None,
            verified=None,
            contradicted=None,
            cannot_assess=None,
            execution_status=None,
            excluded=None,
            validation_status=None,
            elapsed_ms=None,
            cost_usd=None,
        )
    counts = _verdict_counts(dossier)
    recommendation = dossier.recommendation if dossier is not None else None
    execution = dossier.data_code_check.execution_status.value if dossier is not None else None
    return IndexEntry(
        paper_id=paper_id,
        title=record.title if record.title is not None else (dossier.title if dossier else None),
        status=record.status.value,
        reason=record.failure_reason,
        recommendation=recommendation.decision.value if recommendation is not None else None,
        recommendation_confidence=(
            recommendation.confidence.value if recommendation is not None else None
        ),
        recommendation_confidence_percent=(
            recommendation.confidence_percent if recommendation is not None else None
        ),
        verified=counts[0],
        contradicted=counts[1],
        cannot_assess=counts[2],
        execution_status=execution,
        excluded=len(dossier.excluded_files) if dossier is not None else None,
        validation_status=record.validation_status,
        elapsed_ms=elapsed_ms(record.started_at, record.ended_at),
        cost_usd=record.cost_usd,
    )


def _load_dossier(path: Path) -> DossierRecord | None:
    """Load a published dossier, tolerating a missing or malformed file."""
    try:
        return DossierRecord.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _verdict_counts(dossier: DossierRecord | None) -> tuple[int, int, int]:
    """Return Verified, Contradicted, and Cannot-be-assessed counts."""
    if dossier is None:
        return (0, 0, 0)
    values = [entry.verdict.value.value for entry in dossier.evidence_check]
    return (
        values.count("Verified"),
        values.count("Contradicted"),
        values.count("Cannot be assessed"),
    )


def _validated_run_name(value: str | None) -> str | None:
    """Normalize a requested run label, reporting an actionable preflight error."""
    try:
        return normalize_run_name(value)
    except ValueError as error:
        raise PreflightError(
            "the run name is not usable",
            cause=str(error),
            fix=(
                "pass at most 80 characters with no newline or other control "
                "character, or omit --name"
            ),
        ) from None


def _summarizer_failure_reason(error: BaseException) -> str:
    """Map a summarizer failure to a stable fallback reason."""
    if isinstance(error, LLMError):
        return error.failure_class
    if isinstance(error, ProviderKeyError):
        return "missing_key"
    if isinstance(error, ProviderConfigError):
        return "provider_config"
    return type(error).__name__


def _prepare(out: Path, config: AppConfig, allow_in_repo: bool) -> RunPaths:
    """Create the run layout, translating storage errors into preflight ones."""
    try:
        return prepare_run(out, config.data_root, allow_in_repo)
    except UnsafePathError as error:
        message = str(error)
        if "existing run database" in message:
            fix = (
                "use a new --out name, delete <data_root>/runs/<run_id>/ if you do not "
                "need it, or continue the existing run with --resume <run-dir>"
            )
        elif "not empty" in message:
            fix = (
                "choose a new or empty --out directory, or continue the existing run "
                "with --resume <run-dir>"
            )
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


def _prepare_resume(resume: Path, config: AppConfig, allow_in_repo: bool) -> RunPaths:
    """Open an existing run and take its lock, translating storage errors."""
    try:
        return prepare_resume(resume, config.data_root, allow_in_repo)
    except UnsafePathError as error:
        message = str(error)
        if "does not exist" in message:
            fix = "pass the run directory printed by the previous review"
        elif "no run database" in message:
            fix = (
                "check the --resume path and AIVONY_DATA_ROOT; a resume needs the run "
                "created under the same data root"
            )
        else:
            fix = "choose a run directory outside the git root or pass --allow-in-repo"
        raise PreflightError(
            message,
            cause="the resume directory is not a usable run",
            fix=fix,
        ) from None
    except LockError as error:
        raise PreflightError(
            str(error),
            cause="another process already owns this run directory",
            fix="wait for the other run to finish before resuming",
        ) from None


def _open_resumed_database(db: Database, paths: RunPaths) -> Repository:
    """Open and migrate an existing run database, reporting corrupt files."""
    try:
        db.migrate()
    except sqlite3.DatabaseError as error:
        raise PreflightError(
            f"cannot open the run database at {paths.run_db}",
            cause=f"the file is not a valid SQLite run database ({type(error).__name__})",
            fix=(
                "pass the run.sqlite directory created by aivony, or start a new "
                "review without --resume"
            ),
        ) from None
    return Repository(db)


def _recorded_input_root(repository: Repository, run_id: str) -> Path | None:
    """Return the input root recorded by ``run_started``, when present."""
    record = repository.get_event_record(run_id, "run_started")
    if record is None:
        return None
    value = record.get("input_root")
    if not isinstance(value, str) or not value.strip():
        return None
    return Path(value).expanduser()


def _ingest(folder: Path, manifest: Path | None) -> FileManifest:
    """Ingest a folder, translating the expected input errors."""
    try:
        return ingest_files(folder, manifest)
    except (NotADirectoryError, ValueError) as error:
        raise PreflightError(
            str(error),
            cause="the input folder is not a collection root or a single paper folder",
            fix=(
                "pass a folder that contains paper.pdf or whose immediate "
                "subdirectories contain paper.pdf"
            ),
        ) from None


def _stored_paper_result(record: PaperRecord, paths: RunPaths) -> PaperResult:
    """Build the result of an already published paper on resume."""
    paper_dir = paths.out_dir / record.paper_id
    dossier_paths = {
        "json": str(paper_dir / "dossier.json"),
        "markdown": str(paper_dir / "dossier.md"),
    }
    executions = paper_dir / EXECUTION_ARTIFACT_FILENAME
    if executions.is_file():
        dossier_paths["executions"] = str(executions)
    return PaperResult(
        paper_id=record.paper_id,
        status=record.status.value,
        validation_status=record.validation_status or "not_run",
        dossier_paths=dossier_paths,
        error=record.failure_reason,
        elapsed_ms=elapsed_ms(record.started_at, record.ended_at),
    )


def _resume_command(
    folder: Path,
    out_dir: Path,
    *,
    mock: bool,
    checks_enabled: bool,
    execution_consent: str = _EXECUTION_CONSENT_DISABLED,
) -> str:
    """Build the command that continues a stopped run."""
    parts = ["aivony", "review", str(folder), "--resume", str(out_dir)]
    if mock:
        parts.append("--mock")
    if not checks_enabled:
        parts.append("--no-checks")
    if execution_consent == _EXECUTION_CONSENT_ALLOWED:
        parts.append("--allow-exec")
    elif execution_consent == _EXECUTION_CONSENT_REFUSED:
        parts.append("--no-exec")
    return shlex.join(parts)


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


def _normalize_consent(value: str) -> str:
    """Validate one execution-consent value and normalize its spelling."""
    normalized = value.strip().lower()
    if normalized not in _EXECUTION_CONSENTS:
        raise PreflightError(
            f"unknown execution consent: {value!r}",
            cause="execution consent is disabled, allowed, or refused",
            fix="pass --allow-exec, pass --no-exec, or omit both flags",
        )
    return normalized


def _normalize_consent_section(record: DossierRecord, consent: str) -> DossierRecord:
    """Make the reviewer's execution status agree with the effective consent.

    The reviewer records ``execution_disabled`` only for the default
    ``disabled`` value. An explicit ``--no-exec`` must be just as honest, and an
    allowed run must not claim execution was disabled before the inspector has
    had its chance.
    """
    section = record.data_code_check
    if consent == _EXECUTION_CONSENT_DISABLED:
        return record
    metadata: dict[str, Any] = dict(record.metadata)
    metadata["execution_consent"] = consent
    if consent == _EXECUTION_CONSENT_REFUSED:
        outcomes = [
            outcome
            for outcome in section.outcomes
            if not outcome.startswith(_CHECKS_NOT_RUN_PREFIX)
        ]
        consent_note = "Execution consent: refused."
        if consent_note not in outcomes:
            outcomes.append(consent_note)
        if _EXECUTION_DISABLED_NOTE not in outcomes:
            outcomes.append(_EXECUTION_DISABLED_NOTE)
        return record.model_copy(
            update={
                "data_code_check": section.model_copy(
                    update={
                        "execution_status": CheckStatus.EXECUTION_DISABLED,
                        "isolation_tier": IsolationTier.NONE,
                        "outcomes": outcomes,
                    }
                ),
                "metadata": metadata,
            }
        )
    outcomes = [outcome for outcome in section.outcomes if outcome != _EXECUTION_DISABLED_NOTE]
    consent_note = "Execution consent: allowed."
    if consent_note not in outcomes:
        outcomes.append(consent_note)
    return record.model_copy(
        update={
            "data_code_check": section.model_copy(
                update={
                    "execution_status": CheckStatus.NOT_RUN,
                    "isolation_tier": IsolationTier.NONE,
                    "outcomes": outcomes,
                }
            ),
            "metadata": metadata,
        }
    )


def _apply_execution_outcome(
    record: DossierRecord,
    outcome: InspectorOutcome,
) -> DossierRecord:
    """Record the inspector's execution status, tier, disclosure, and audit."""
    section = record.data_code_check
    outcomes = list(section.outcomes)
    if outcome.executions:
        succeeded = sum(
            1
            for execution in outcome.executions
            if execution.failure_class is None and execution.exit_code == 0
        )
        failed = len(outcome.executions) - succeeded
        outcomes.append(
            f"Execution: {len(outcome.executions)} run(s) with "
            f"{outcome.isolation_tier.value} isolation; {succeeded} succeeded, "
            f"{failed} failed."
        )
        if outcome.isolation_tier is IsolationTier.PROCESS:
            outcomes.append(_EXECUTION_PROCESS_DISCLOSURE)
        elif outcome.isolation_tier is IsolationTier.DOCKER:
            outcomes.append(_EXECUTION_DOCKER_DISCLOSURE)
        if failed:
            classes = sorted(
                {
                    execution.failure_class or "exit_nonzero"
                    for execution in outcome.executions
                    if execution.failure_class is not None or execution.exit_code not in (0, None)
                }
            )
            outcomes.append(
                "Execution failure classes: "
                + ", ".join(classes)
                + ". A failed execution never supports or contradicts a claim."
            )
    else:
        outcomes.append(_EXECUTION_FALLBACK_NOTE.format(reason=outcome.reason or "no_execution"))
    metadata: dict[str, Any] = dict(record.metadata)
    metadata["inspection"] = {
        "status": outcome.status.value,
        "reason": outcome.reason,
        "isolation_tier": outcome.isolation_tier.value,
        "tool_calls": len(outcome.audit),
        "execution_ids": [execution.execution_id for execution in outcome.executions],
    }
    return record.model_copy(
        update={
            "data_code_check": section.model_copy(
                update={
                    "execution_status": outcome.status,
                    "isolation_tier": outcome.isolation_tier,
                    "outcomes": outcomes,
                }
            ),
            "metadata": metadata,
        }
    )


def _run_isolation_tier(dossiers: list[DossierRecord]) -> IsolationTier:
    """Return the weakest isolation tier actually used by any paper."""
    tiers = {dossier.data_code_check.isolation_tier for dossier in dossiers}
    if IsolationTier.PROCESS in tiers:
        return IsolationTier.PROCESS
    if IsolationTier.DOCKER in tiers:
        return IsolationTier.DOCKER
    return IsolationTier.NONE


def _merged_warnings(ingest_warnings: list[str], manifests: PageManifests | None) -> list[str]:
    """Merge ingest and classification warnings into a sorted, unique list."""
    values = list(ingest_warnings)
    if manifests is not None:
        values.extend(manifests.warnings)
    return sorted(dict.fromkeys(values))


def _visible_manifest_ids(
    parsed: ParsedDocument,
    manifests: PageManifests,
) -> dict[str, list[str]]:
    """Return the stable IDs of the visible files, pages, and spans."""
    files = sorted(record.path for record in parsed.files if record.visible)
    pages = [f"{file}:{page}" for file, page in manifests.visible_pages]
    spans = [
        span.span_id
        for span in sorted(
            manifests.visible_spans,
            key=lambda item: (item.file, item.page or 0, item.span_id),
        )
    ]
    return {"files": files, "pages": pages, "spans": spans}


def _vision_locator_is_quarantined(
    repository: Repository,
    manifests: PageManifests,
    parsed: ParsedDocument,
    paper_id: str,
    locator: Locator,
) -> bool:
    """Whether a figure locator touches a quarantined file, page, or span."""
    page = getattr(locator, "page", None)
    if repository.is_quarantined(
        file=locator.file,
        page=page,
        paper_id=paper_id,
    ):
        return True
    if isinstance(locator, FigureCaption):
        for span in parsed.spans:
            if (
                span.kind is LocatorKind.FIGURE_CAPTION
                and span.file == locator.file
                and span.page == locator.page
                and span.figure_id == locator.figure_id
                and repository.is_quarantined(span_id=span.span_id, paper_id=paper_id)
            ):
                return True
    return False


def _quarantine_texts(
    parsed: ParsedDocument,
    manifests: PageManifests,
) -> list[str]:
    """Return the exact quarantined bodies held only in memory for the guard.

    The texts are looked up from the parsed pages and spans that produced each
    quarantine record. They are never stored, logged, or rendered; the gateway
    uses them only to refuse an accidental leak before the network call.
    """
    texts: list[str] = []
    seen: set[str] = set()

    def add(text: str) -> None:
        cleaned = text.strip()
        if len(cleaned) < _MIN_QUARANTINE_GUARD_CHARS:
            return
        if cleaned not in seen:
            seen.add(cleaned)
            texts.append(cleaned)

    spans_by_id = {span.span_id: span for span in parsed.spans}
    page_texts: dict[tuple[str, int], str] = {}
    for span in parsed.spans:
        if span.kind is LocatorKind.PAGE_SPAN and span.page is not None:
            page_texts.setdefault((span.file, span.page), span.text)
    page_files = page_file_map(parsed)

    for record in manifests.quarantine:
        if record.span_id is not None:
            span = spans_by_id.get(record.span_id)
            if span is not None:
                add(span.text)
            continue
        if record.page is not None:
            page_text = page_texts.get((record.file, record.page))
            if page_text is not None:
                add(page_text)
                continue
            for index, page in enumerate(parsed.pages):
                if page.page == record.page and page_files[index] == record.file:
                    add(page.text)
                    break
            continue
        for index, page in enumerate(parsed.pages):
            if page_files[index] == record.file:
                add(page.text)
        for span in parsed.spans:
            if span.file == record.file:
                add(span.text)
    return texts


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
    *,
    replace_existing: bool = False,
    execution_artifact: ExecutionArtifact | None = None,
) -> dict[str, str]:
    """Publish the canonical JSON and its Markdown view for one paper.

    An execution artifact, when present, joins the same staging directory and
    therefore the same atomic rename. A re-review publishes only the executions
    of that review; an artifact from an earlier attempt is not carried over.
    """
    files = {
        "dossier.json": dossier_json(record),
        "dossier.md": render_dossier(record, resolver),
    }
    artifact_json = _execution_artifact_payload(execution_artifact)
    if artifact_json is not None:
        files[EXECUTION_ARTIFACT_FILENAME] = artifact_json
    publish_dossier(
        paths,
        paper_id,
        files,
        replace_existing=replace_existing,
    )
    paper_dir = paths.out_dir / paper_id
    published = {
        "json": str(paper_dir / "dossier.json"),
        "markdown": str(paper_dir / "dossier.md"),
    }
    executions = paper_dir / EXECUTION_ARTIFACT_FILENAME
    if executions.is_file():
        published["executions"] = str(executions)
    return published


def _execution_artifact_payload(artifact: ExecutionArtifact | None) -> str | None:
    """Serialize an artifact without letting it break dossier publication."""
    if artifact is None:
        return None
    try:
        return execution_artifact_json(artifact)
    except Exception:  # noqa: BLE001 - the artifact is additive, the dossier is not
        return None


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


def _resolution_summary(resolution: ResourceResolution) -> dict[str, Any]:
    """Summarize a resolution stage without any resource body."""
    evidence_cards = sum(1 for card in resolution.cards if card.evidence_available)
    return {
        "enabled": True,
        "identifiers": [item.identifier for item in resolution.identifiers],
        "attempted": len(resolution.fetches),
        "catalog_size": len(resolution.cards),
        "evidence_cards": evidence_cards,
        "failure_classes": resolution.failure_classes,
        "note": (
            "independent_data is available only for open, independent, in-scope "
            "resources with a resolvable locator."
            if evidence_cards
            else "independent_data is unavailable: no resolved resource satisfies "
            "the independence, access, and locator requirements."
        ),
    }


def _resource_metadata(resolution: ResourceResolution) -> dict[str, Any]:
    """Build the dossier metadata fields for the resource catalog."""
    return {
        "resource_resolution": _resolution_summary(resolution),
        "resource_catalog": [card.model_dump(mode="json") for card in resolution.cards],
    }


def _now() -> str:
    """Return the current UTC timestamp in ISO-8601 form."""
    return datetime.now(UTC).isoformat()


__all__ = [
    "PaperResult",
    "ReviewService",
    "RunResult",
]
