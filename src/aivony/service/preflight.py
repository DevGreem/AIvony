"""Preflight: environment doctor and a no-model inventory plan.

``doctor`` runs at most one cheap capability probe and checks Python, runtime
imports, provider keys and JSON capability, mock responses, and output
writability. ``plan`` inventories a folder through ingestion, parsing, and page
classification without ever creating a model client.
"""

from __future__ import annotations

import importlib
import os
import posixpath
import sys
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

from aivony.classify import classify_pages
from aivony.ingest import FileManifest, PaperFolder, ingest_files, load_manifest
from aivony.inspect import detect_isolation_tier
from aivony.llm import (
    ENV_MOCK_RESPONSES,
    LLMError,
    LLMRequest,
    PriceEntry,
    PricingError,
    PricingTable,
    ProviderConfigError,
    ProviderKeyError,
    QuotaExceeded,
    RateLimiter,
    TokenUsage,
    entry_cost,
    load_mock_responses,
    load_pricing_table,
    make_client,
    resolve_provider,
    resolve_provider_config,
    validate_capabilities,
)
from aivony.parse import parse_folder
from aivony.resolve import extract_identifiers, resource_scope
from aivony.types import AppConfig, LLMMessage, ProviderConfig, Role

from .errors import PreflightError

RUNTIME_MODULES: Final[tuple[str, ...]] = (
    "pypdfium2",
    "pdfplumber",
    "openpyxl",
    "xlrd",
    "rdata",
    "pydantic",
    "typer",
    "openai",
    "httpx",
)
REQUIRED_ROLES: Final[tuple[Role, ...]] = (Role.EXTRACTOR, Role.CLASSIFIER, Role.REVIEWER)
VISION_MIN_CONTEXT: Final[int] = 4096
PROBE_PROMPT: Final[str] = "Reply with the single word ok."
PROBE_MAX_OUTPUT_TOKENS: Final[int] = 8
ESTIMATED_CALLS_PER_PAPER: Final[int] = 3
ESTIMATED_TOKEN_BASE: Final[int] = 2000
ESTIMATED_OUTPUT_TOKENS_PER_CALL: Final[int] = 800
COST_NOTE: Final[str] = "cost unavailable"

_CODE_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".py",
        ".r",
        ".rmd",
        ".ipynb",
        ".do",
        ".m",
        ".jl",
        ".sh",
        ".sas",
        ".c",
        ".cpp",
        ".js",
        ".ts",
    }
)
_CODE_FILENAMES: Final[frozenset[str]] = frozenset({"description", "makefile"})


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    """One preflight check with an optional fix."""

    name: str
    ok: bool
    detail: str = ""
    fix: str = ""


@dataclass(frozen=True, slots=True)
class DoctorReport:
    """The ordered result of every doctor check."""

    checks: list[DoctorCheck]

    @property
    def ok(self) -> bool:
        """Whether every check passed."""
        return all(check.ok for check in self.checks)


@dataclass(frozen=True, slots=True)
class PlanPaper:
    """Inventory and estimate for one paper, without any model call."""

    paper_id: str
    path: str
    files: list[str]
    missing: list[str]
    quarantined: list[str]
    held: list[str]
    detected_code: bool
    execution_available: bool
    estimated_calls: int
    estimated_tokens: int
    pages_by_file: dict[str, int] = field(default_factory=dict[str, int])
    estimated_cost_usd: float | None = None
    resource_identifiers: list[str] = field(default_factory=list[str])


@dataclass(frozen=True, slots=True)
class PlanReport:
    """The full inventory plan for a collection or a single paper folder."""

    papers: list[PlanPaper]
    estimated_calls: int
    estimated_tokens: int
    estimated_cost_usd: float | None = None
    cost_note: str = COST_NOTE
    warnings: list[str] = field(default_factory=list[str])
    resolve_enabled: bool = False


@dataclass(frozen=True, slots=True)
class _PricedRole:
    """One required role resolved to a paid-equivalent price entry."""

    role: Role
    provider_id: str
    model: str
    entry: PriceEntry


def mock_responses_path() -> Path | None:
    """Resolve the mock responses file from the environment or the repository."""
    env_path = os.environ.get(ENV_MOCK_RESPONSES, "").strip()
    if env_path:
        return Path(env_path).expanduser()
    candidate = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "mock_responses.json"
    return candidate if candidate.is_file() else None


def summarizer_configured(config: AppConfig) -> bool:
    """Whether the optional summarizer role resolves to a provider and model.

    The summarizer is deliberately not part of ``REQUIRED_ROLES``: a run without
    it publishes deterministic prose. This helper only answers whether a call
    should be attempted; the key is still read by the gateway at call time.
    """
    role_config = config.roles.get(Role.SUMMARIZER)
    if role_config is None or role_config.model is None or not role_config.model.strip():
        return False
    try:
        provider, _ = resolve_provider_config(config, Role.SUMMARIZER)
    except ProviderConfigError:
        return False
    return bool(provider.id.strip())


def _role_readiness(config: AppConfig, role: Role) -> str:
    """Return ``ready`` or the reason a role cannot drive the tool loop."""
    role_config = config.roles.get(role)
    if role_config is None:
        return f"no_{role.value}_role"
    if role_config.model is None or not role_config.model.strip():
        return f"{role.value}_role_has_no_model"
    try:
        provider, model = resolve_provider_config(config, role)
    except ProviderConfigError:
        return f"{role.value}_provider_not_configured"
    if not model.strip():
        return f"{role.value}_role_has_no_model"
    if provider.api_format == "anthropic":
        # The Messages transport has no v1 tool mapping. Reject the role even
        # when supports_tools was set, so the tool loop falls back and doctor
        # can explain the real reason.
        return "provider_cannot_call_tools"
    if not provider.supports_tools:
        return "provider_lacks_supports_tools"
    return "ready"


def tool_loop_role(
    config: AppConfig,
    *,
    allow_exec: bool,
    mock: bool = False,
) -> tuple[Role | None, str]:
    """Choose the role that drives the tool loop, or explain why none can.

    The dedicated ``inspector`` role is preferred. When it is absent, has no
    model, or its provider cannot call tools, the ``reviewer`` acts as the tool
    model if it is tool-capable and ``caps.reviewer_tool_calls`` is positive.
    A mock run has no tool-calling transport, and the fallback never runs
    without explicit execution consent.
    """
    if not allow_exec:
        return None, "execution_disabled"
    if mock:
        return None, "mock_mode_has_no_tool_calling"
    inspector_reason = _role_readiness(config, Role.INSPECTOR)
    if inspector_reason == "ready":
        return Role.INSPECTOR, "ready"
    if _role_readiness(config, Role.REVIEWER) == "ready":
        if config.caps.reviewer_tool_calls <= 0:
            return None, "reviewer_fallback_disabled"
        return Role.REVIEWER, "reviewer_fallback"
    if Role.INSPECTOR not in config.roles:
        return None, "no_inspector_role"
    return None, inspector_reason


def inspector_available(
    config: AppConfig,
    *,
    allow_exec: bool,
    mock: bool = False,
) -> tuple[bool, str]:
    """Whether the optional tool loop can run before any token is spent.

    The loop needs a tool-capable role: the dedicated ``inspector`` role, or
    the ``reviewer`` as its consented fallback. Every failure is a fallback
    reason, never a reason to start a half-working loop.
    """
    role, reason = tool_loop_role(config, allow_exec=allow_exec, mock=mock)
    return role is not None, reason


def vision_role_configured(config: AppConfig) -> bool:
    """Whether a vision role is assigned to a provider and model."""
    role_config = config.roles.get(Role.VISION)
    if role_config is None or role_config.model is None or not role_config.model.strip():
        return False
    try:
        provider, model = resolve_provider_config(config, Role.VISION)
    except ProviderConfigError:
        return False
    return bool(provider.id.strip() and model.strip())


def vision_available(config: AppConfig) -> tuple[bool, str]:
    """Whether the vision role can serve an image request before any spend.

    Mock runs only need a configured role; the recorded-response file decides
    per prompt whether a call can be replayed. A real run also needs
    ``supports_vision``, JSON output, and a positive context large enough for a
    figure image.
    """
    role_config = config.roles.get(Role.VISION)
    if role_config is None:
        return False, "no_vision_role"
    if role_config.model is None or not role_config.model.strip():
        return False, "vision_role_has_no_model"
    try:
        provider, model = resolve_provider_config(config, Role.VISION)
    except ProviderConfigError:
        return False, "vision_provider_not_configured"
    if not model.strip():
        return False, "vision_role_has_no_model"
    if not provider.supports_vision:
        return False, "provider_lacks_supports_vision"
    if not provider.supports_json:
        return False, "provider_lacks_supports_json"
    if provider.max_context < VISION_MIN_CONTEXT:
        return False, "provider_context_too_small_for_vision"
    return True, "ready"


def doctor(
    config: AppConfig,
    out_root: str | Path,
    *,
    mock: bool = False,
    no_probe: bool = False,
    pricing_path: str | Path | None = None,
) -> DoctorReport:
    """Check the environment before any spend.

    Exactly one provider probe runs unless ``mock`` or ``no_probe`` is set, and
    the mock path never reads a provider key. An unpriced role is a warning,
    not a failure: a run can proceed and report cost unavailable.
    """
    output_root = Path(out_root).expanduser()
    checks: list[DoctorCheck] = [
        _python_check(),
        _imports_check(),
        _keys_check(config, mock=mock),
        _capabilities_check(config, mock=mock),
        _pricing_check(config, mock=mock, pricing_path=pricing_path),
        _quota_check(config, mock=mock),
        _execution_check(config, mock=mock),
        _vision_check(config, mock=mock),
        _output_check(output_root),
    ]
    if mock:
        checks.append(_mock_check())
    elif not no_probe:
        checks.append(_probe_check(config))
    return DoctorReport(checks=checks)


def plan(
    folder: str | Path,
    manifest: str | Path | None,
    config: AppConfig,
    *,
    pricing_path: str | Path | None = None,
    resolve: bool = False,
) -> PlanReport:
    """Inventory every paper and estimate calls, tokens, and cost without a model.

    ``resolve`` only previews the in-scope identifiers that the optional
    resolver would attempt; it never performs a network request.

    Raises:
        PreflightError: if the folder is not a readable paper collection.
    """
    folder_path = Path(folder).expanduser()
    explicit = None if manifest is None else Path(manifest).expanduser()
    try:
        ingested = ingest_files(folder_path, explicit)
    except (NotADirectoryError, ValueError) as error:
        raise PreflightError(
            str(error),
            cause="the input is not a collection root or a single paper folder",
            fix=(
                "pass a folder that contains paper.pdf or whose immediate "
                "subdirectories contain paper.pdf"
            ),
        ) from None

    warnings: list[str] = list(ingested.warnings)
    day = _utc_date()
    priced_roles, pricing_issues, table = _pricing_context(config, pricing_path, day)
    if table is not None:
        warnings.extend(_stale_warnings(priced_roles, table, day))

    papers: list[PlanPaper] = []
    for paper in ingested.papers:
        entry, paper_warnings = _plan_paper(paper, ingested, config, resolve=resolve)
        if table is not None and not pricing_issues:
            entry = replace(
                entry,
                estimated_cost_usd=_estimate_paper_cost(entry.estimated_tokens, priced_roles),
            )
        papers.append(entry)
        warnings.extend(paper_warnings)

    estimated_calls = sum(entry.estimated_calls for entry in papers)
    estimated_tokens = sum(entry.estimated_tokens for entry in papers)
    warnings.extend(_quota_warnings(config, estimated_calls, estimated_tokens))
    if pricing_issues:
        estimated_cost = None
        cost_note = "cost unavailable: " + "; ".join(pricing_issues)
    else:
        estimated_cost = sum(entry.estimated_cost_usd or 0.0 for entry in papers)
        cost_note = _priced_cost_note(len(papers), len(priced_roles))

    return PlanReport(
        papers=papers,
        estimated_calls=estimated_calls,
        estimated_tokens=estimated_tokens,
        estimated_cost_usd=estimated_cost,
        cost_note=cost_note,
        warnings=warnings,
        resolve_enabled=resolve,
    )


def _plan_paper(
    paper: PaperFolder,
    ingested: FileManifest,
    config: AppConfig,
    *,
    resolve: bool = False,
) -> tuple[PlanPaper, list[str]]:
    """Inventory one paper, degrading to a warning when parsing fails."""
    files = [record.path for record in paper.files]
    detected_code = any(_is_code_file(record.path) for record in paper.files)
    execution_available = detected_code and config.execution_policy.strip().lower() != "disabled"
    try:
        parsed = parse_folder(paper.files, paper.paper_id, paper.path, caps=config.caps)
        manifests = classify_pages(parsed)
    except Exception as error:  # noqa: BLE001 - one broken paper must not hide the others
        warning = f"paper {paper.paper_id}: cannot inventory ({type(error).__name__}: {error})"
        return (
            PlanPaper(
                paper_id=paper.paper_id,
                path=str(paper.path),
                files=files,
                missing=_missing_manifest_files(ingested, paper),
                quarantined=[],
                held=[],
                detected_code=detected_code,
                execution_available=execution_available,
                estimated_calls=ESTIMATED_CALLS_PER_PAPER,
                estimated_tokens=ESTIMATED_TOKEN_BASE,
                pages_by_file={},
            ),
            [warning],
        )

    files_by_path = {record.path: record for record in parsed.files}
    identifiers = (
        [
            item.identifier
            for item in extract_identifiers(
                manifests.visible_spans,
                files_by_path,
                scope=resource_scope(manifests.visible_spans, files_by_path),
            )
        ]
        if resolve
        else []
    )

    quarantined = list(
        dict.fromkeys(
            f"{record.file}"
            + (f" p. {record.page}" if record.page is not None else "")
            + f": {record.label}"
            for record in manifests.quarantine
        )
    )
    held = [f"{record.file} p. {record.page}: {record.reason}" for record in manifests.held]
    preview_chars = sum(preview.preview_chars for preview in parsed.data_documents)
    page_chars = sum(len(page.text) for page in parsed.pages)
    estimated_tokens = (page_chars + preview_chars) // 4 + ESTIMATED_TOKEN_BASE
    pages_by_file: dict[str, int] = {}
    for quality in parsed.parse_quality:
        pages_by_file[quality.file] = pages_by_file.get(quality.file, 0) + 1

    entry = PlanPaper(
        paper_id=paper.paper_id,
        path=str(paper.path),
        files=files,
        missing=_missing_manifest_files(ingested, paper),
        quarantined=quarantined,
        held=held,
        detected_code=detected_code,
        execution_available=execution_available,
        estimated_calls=ESTIMATED_CALLS_PER_PAPER,
        estimated_tokens=estimated_tokens,
        pages_by_file=pages_by_file,
        resource_identifiers=identifiers,
    )
    return entry, list(manifests.warnings)


def _missing_manifest_files(ingested: FileManifest, paper: PaperFolder) -> list[str]:
    """Manifest rows that should resolve inside the paper folder but do not."""
    manifest_path = ingested.manifest_path
    if manifest_path is None or not manifest_path.is_file():
        return []
    try:
        rows = load_manifest(manifest_path)
    except ValueError:
        return []
    paper_dir = paper.path.resolve()
    manifest_dir = manifest_path.parent
    missing: list[str] = []
    for row in rows:
        key = posixpath.normpath(row.file.replace("\\", "/"))
        candidate = (manifest_dir / key).resolve()
        if candidate != paper_dir and paper_dir not in candidate.parents:
            continue
        if not candidate.is_file():
            missing.append(row.file)
    return missing


def _is_code_file(relative_path: str) -> bool:
    """Whether a paper file looks like analysis code rather than data or prose."""
    name = Path(relative_path).name.lower()
    if name in _CODE_FILENAMES:
        return True
    return Path(relative_path).suffix.lower() in _CODE_SUFFIXES


def _pricing_context(
    config: AppConfig,
    pricing_path: str | Path | None,
    day: date,
) -> tuple[list[_PricedRole], list[str], PricingTable | None]:
    """Resolve the price table and the required roles, without failing plan."""
    try:
        table = load_pricing_table(pricing_path)
    except PricingError as error:
        return [], [str(error)], None

    priced_roles, issues = _priced_roles(config, table, day)
    return priced_roles, issues, table


def _priced_roles(
    config: AppConfig,
    table: PricingTable,
    day: date,
) -> tuple[list[_PricedRole], list[str]]:
    """Resolve every required role to a paid-equivalent price entry."""
    priced_roles: list[_PricedRole] = []
    issues: list[str] = []

    for role in REQUIRED_ROLES:
        try:
            provider, model = resolve_provider_config(config, role)
        except ProviderConfigError as error:
            issues.append(f"role '{role.value}': {error}")
            continue
        if not model.strip():
            issues.append(f"role '{role.value}' has no model for provider '{provider.id}'")
            continue
        entry = table.entry_for(provider.id, (model,), "paid", day)
        if entry is None:
            issues.append(
                f"role '{role.value}' ({provider.id}/{model}) has no paid price in pricing.json"
            )
            continue
        priced_roles.append(
            _PricedRole(
                role=role,
                provider_id=provider.id,
                model=model,
                entry=entry,
            )
        )

    return priced_roles, issues


def _estimate_paper_cost(input_tokens: int, priced_roles: list[_PricedRole]) -> float:
    """Estimate one paper's paid-equivalent cost from its token estimate.

    Assumption: the per-paper input tokens are split evenly across the required
    roles, each call produces ``ESTIMATED_OUTPUT_TOKENS_PER_CALL`` tokens, and
    cached, reasoning, and image tokens are zero.
    """
    if not priced_roles:
        return 0.0

    base, extra = divmod(max(input_tokens, 0), len(priced_roles))
    total = 0.0
    for index, priced in enumerate(priced_roles):
        prompt_tokens = base + (1 if index < extra else 0)
        usage = TokenUsage(
            prompt_tokens=prompt_tokens,
            output_tokens=ESTIMATED_OUTPUT_TOKENS_PER_CALL,
        )
        total += entry_cost(priced.entry, usage)
    return total


def _priced_cost_note(papers: int, roles: int) -> str:
    """State the assumptions behind a priced plan estimate."""
    return (
        f"paid-equivalent estimate from pricing.json for {roles} priced role(s) "
        f"over {papers} paper(s); assumes {ESTIMATED_CALLS_PER_PAPER} calls/paper, "
        "input tokens split across roles, "
        f"{ESTIMATED_OUTPUT_TOKENS_PER_CALL} output tokens/call, "
        "0 cached/reasoning/image tokens"
    )


def _stale_warnings(
    priced_roles: list[_PricedRole],
    table: PricingTable,
    day: date,
) -> list[str]:
    """Return one warning per stale price entry."""
    seen: set[tuple[str, str, date]] = set()
    warnings: list[str] = []
    for priced in priced_roles:
        key = (priced.provider_id, priced.model, priced.entry.effective_from)
        if key in seen or not table.is_stale(priced.entry, day):
            continue
        seen.add(key)
        warnings.append(
            f"pricing for role '{priced.role.value}' "
            f"({priced.provider_id}/{priced.model}) is stale: effective "
            f"{priced.entry.effective_from.isoformat()} is older than "
            f"{table.freshness_days} days"
        )
    return warnings


def _pricing_check(
    config: AppConfig,
    *,
    mock: bool,
    pricing_path: str | Path | None,
) -> DoctorCheck:
    """Report unpriced or stale roles as a warning that never fails doctor."""
    if mock:
        return DoctorCheck(
            "pricing",
            True,
            "mock mode: calls are recorded at measured zero cost",
        )

    day = _utc_date()
    try:
        table = load_pricing_table(pricing_path)
    except PricingError as error:
        return DoctorCheck(
            "pricing",
            True,
            f"pricing table unavailable: {error}",
            "fix pricing.json; cost will be reported unavailable",
        )

    priced_roles, issues = _priced_roles(config, table, day)
    stale = _stale_warnings(priced_roles, table, day)
    if issues:
        return DoctorCheck(
            "pricing",
            True,
            "unpriced role(s): " + "; ".join(issues) + "; cost will be reported unavailable",
            "add a pricing.json entry for each named provider and model",
        )
    if stale:
        return DoctorCheck(
            "pricing",
            True,
            "; ".join(stale) + "; refresh the table to keep the estimate current",
            "add current price rows to pricing.json and update retrieved_at",
        )
    return DoctorCheck(
        "pricing",
        True,
        f"{len(priced_roles)} required roles have a paid-equivalent price",
    )


def _quota_check(config: AppConfig, *, mock: bool) -> DoctorCheck:
    """Report configured rate limits and whether any remaining quota is zero."""
    if mock:
        return DoctorCheck("quota", True, "mock mode: rate limits are not used")
    limited = [provider for provider in config.providers if _has_limits(provider)]
    if not limited:
        return DoctorCheck("quota", True, "no provider rate limits configured")
    limiter = RateLimiter(_data_root(config))
    problems: list[str] = []
    details: list[str] = []
    for role in REQUIRED_ROLES:
        try:
            provider, model = resolve_provider_config(config, role)
        except ProviderConfigError:
            continue
        if not _has_limits(provider):
            continue
        remaining = limiter.remaining(provider, model)
        parts: list[str] = []
        if remaining.rpd is not None:
            parts.append(f"RPD {remaining.rpd}")
            if remaining.rpd <= 0:
                problems.append(f"role '{role.value}': daily request quota is exhausted")
        if remaining.rpm is not None:
            parts.append(f"RPM {remaining.rpm}")
        if remaining.tpm is not None:
            parts.append(f"TPM {remaining.tpm}")
        details.append(f"role '{role.value}' ({provider.id}): " + ", ".join(parts))
    if problems:
        return DoctorCheck(
            "quota",
            False,
            "; ".join(problems),
            "wait for the daily counter to reset or raise the provider limit",
        )
    return DoctorCheck("quota", True, "; ".join(details))


def _quota_warnings(
    config: AppConfig,
    estimated_calls: int,
    estimated_tokens: int,
) -> list[str]:
    """Warn when the plan estimate cannot fit the remaining provider quota."""
    limited = [provider for provider in config.providers if _has_limits(provider)]
    if not limited:
        return []
    limiter = RateLimiter(_data_root(config))
    warnings: list[str] = []
    seen: set[tuple[str, str]] = set()
    for role in REQUIRED_ROLES:
        try:
            provider, model = resolve_provider_config(config, role)
        except ProviderConfigError:
            continue
        if not _has_limits(provider) or (provider.id, model) in seen:
            continue
        seen.add((provider.id, model))
        remaining = limiter.remaining(provider, model)
        if remaining.rpd is not None and estimated_calls > remaining.rpd:
            warnings.append(
                f"plan needs {estimated_calls} calls but provider '{provider.id}' "
                f"has {remaining.rpd} daily requests left; the run may stop early"
            )
        if remaining.tpm is not None and estimated_tokens > remaining.tpm:
            warnings.append(
                f"plan needs {estimated_tokens} tokens but provider '{provider.id}' "
                f"has {remaining.tpm} tokens left in the current minute"
            )
        if remaining.rpm is not None and estimated_calls > remaining.rpm:
            warnings.append(
                f"plan needs {estimated_calls} calls but provider '{provider.id}' "
                f"has {remaining.rpm} requests left in the current minute; the gateway "
                "will wait between calls"
            )
    return warnings


def _has_limits(provider: ProviderConfig) -> bool:
    """Whether a provider config carries at least one rate limit."""
    return provider.rpm is not None or provider.tpm is not None or provider.rpd is not None


def _data_root(config: AppConfig) -> Path:
    """Resolve the data root used by the limiter counters."""
    value = config.data_root or os.environ.get("AIVONY_DATA_ROOT") or "~/.aivony"
    return Path(value).expanduser()


def _utc_date() -> date:
    """Return today's UTC date for deterministic price lookups."""
    return datetime.now(UTC).date()


def _python_check() -> DoctorCheck:
    """Require the interpreter range declared by the project."""
    version = sys.version_info
    supported = (3, 12) <= (version.major, version.minor) < (3, 15)
    detail = f"Python {version.major}.{version.minor}.{version.micro}"
    if supported:
        return DoctorCheck("python", True, detail)
    return DoctorCheck(
        "python",
        False,
        f"{detail} is outside the supported range",
        "use Python 3.12, 3.13, or 3.14",
    )


def _imports_check() -> DoctorCheck:
    """Import every runtime dependency once and report missing ones."""
    failures: list[str] = []
    for module_name in RUNTIME_MODULES:
        try:
            _ = importlib.import_module(module_name)
        except Exception:  # noqa: BLE001 - a broken install must be reported, not raised
            failures.append(module_name)
    if failures:
        return DoctorCheck(
            "imports",
            False,
            "cannot import: " + ", ".join(failures),
            "run 'uv sync --extra dev' in the repository",
        )
    return DoctorCheck("imports", True, "all runtime packages import")


def _keys_check(config: AppConfig, *, mock: bool) -> DoctorCheck:
    """Check that every required role resolves and its key variable is set."""
    if mock:
        return DoctorCheck("keys", True, "mock mode: no provider key is required")
    problems: list[str] = []
    for role in REQUIRED_ROLES:
        try:
            _ = resolve_provider(config, role)
        except ProviderKeyError as error:
            problems.append(f"role '{role.value}': set {error.variable}")
        except ProviderConfigError as error:
            problems.append(str(error))
    if problems:
        return DoctorCheck(
            "keys",
            False,
            "; ".join(problems),
            "export the named variables or run the review with --mock",
        )
    return DoctorCheck("keys", True, "every required role has a provider key")


def _capabilities_check(config: AppConfig, *, mock: bool) -> DoctorCheck:
    """Check JSON output, context sizes, and the structured-output mode per role."""
    if mock:
        return DoctorCheck("capabilities", True, "mock mode: capabilities are not used")
    modes: list[str] = []
    problems = validate_capabilities(config, list(REQUIRED_ROLES), modes)
    if problems:
        return DoctorCheck(
            "capabilities",
            False,
            "; ".join(problems),
            "assign each role to a JSON-capable provider with a positive max_context; "
            'api_format = "anthropic" providers must set supports_json = true and leave '
            "supports_json_schema and supports_tools false",
        )
    detail = "required roles support structured output"
    if modes:
        detail += "; " + "; ".join(modes)
    return DoctorCheck("capabilities", True, detail)


def _execution_check(config: AppConfig, *, mock: bool) -> DoctorCheck:
    """Report the sandbox tier and whether the optional inspector can run."""
    tier = detect_isolation_tier()
    if mock:
        return DoctorCheck(
            "execution",
            True,
            "mock mode: no subprocess runs; tool calling is not simulated",
        )
    role, reason = tool_loop_role(config, allow_exec=True, mock=False)
    disclosure = (
        "process isolation is not a security boundary"
        if tier.value == "process"
        else "Docker --network=none with CPU/memory/time limits"
    )
    if role is not None:
        try:
            _ = resolve_provider(config, role)
        except ProviderKeyError as error:
            return DoctorCheck(
                "execution",
                True,
                f"{role.value} role configured but {error.variable} is not set; "
                f"--allow-exec will fall back (sandbox tier {tier.value})",
            )
        if role is Role.REVIEWER:
            return DoctorCheck(
                "execution",
                True,
                "reviewer role ready as the tool-loop fallback "
                f"(caps.reviewer_tool_calls = {config.caps.reviewer_tool_calls}); "
                f"sandbox tier {tier.value} ({disclosure})",
            )
        return DoctorCheck(
            "execution",
            True,
            f"inspector role ready; sandbox tier {tier.value} ({disclosure})",
        )
    if reason == "no_inspector_role":
        return DoctorCheck(
            "execution",
            True,
            "execution is opt-in; no inspector role configured "
            f"(deterministic fallback; sandbox tier {tier.value})",
        )
    return DoctorCheck(
        "execution",
        True,
        f"inspector fallback: {reason}; sandbox tier {tier.value} ({disclosure})",
    )


def _vision_check(config: AppConfig, *, mock: bool) -> DoctorCheck:
    """Report the optional vision role without ever making it a blocker."""
    if Role.VISION not in config.roles:
        return DoctorCheck(
            "vision",
            True,
            "vision is opt-in; no vision role configured",
        )
    ok, reason = vision_available(config)
    if ok:
        try:
            provider, model = resolve_provider_config(config, Role.VISION)
        except ProviderConfigError:
            return DoctorCheck("vision", True, "vision role cannot resolve its provider")
        mode = "mock mode: recorded responses" if mock else "image requests enabled per run"
        detail = f"vision role ready ({provider.id}/{model}); {mode}"
        if not mock:
            try:
                _ = resolve_provider(config, Role.VISION)
            except ProviderKeyError as error:
                detail = (
                    f"vision role configured ({provider.id}/{model}) but "
                    f"{error.variable} is not set; --vision will fail at preflight; {mode}"
                )
        return DoctorCheck("vision", True, detail)
    return DoctorCheck(
        "vision",
        True,
        f"vision role configured but not ready: {reason}; --vision will be refused",
        "set supports_vision = true, supports_json = true, and max_context >= 4096 "
        "or remove the vision role",
    )


def _output_check(out_root: Path) -> DoctorCheck:
    """Prove the output root is writable with a short-lived probe file."""
    probe = out_root / f".aivony-doctor-{os.getpid()}.tmp"
    try:
        out_root.mkdir(parents=True, exist_ok=True)
        _ = probe.write_text("ok\n", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        return DoctorCheck(
            "output",
            False,
            f"cannot write under {out_root}: {error.strerror or error}",
            "choose a writable --out directory or fix its permissions",
        )
    return DoctorCheck("output", True, f"writes under {out_root}")


def _mock_check() -> DoctorCheck:
    """Check the recorded responses file without reading any provider key."""
    path = mock_responses_path()
    if path is None:
        return DoctorCheck(
            "mock_responses",
            False,
            "no recorded responses file found",
            "set AIVONY_MOCK_RESPONSES or record tests/fixtures/mock_responses.json",
        )
    try:
        responses = load_mock_responses(path)
    except (OSError, TypeError, ValueError) as error:
        return DoctorCheck(
            "mock_responses",
            False,
            f"cannot read {path}: {error}",
            "re-record the mock responses as a JSON object keyed by prompt hash",
        )
    return DoctorCheck("mock_responses", True, f"{len(responses)} responses in {path}")


def _probe_check(config: AppConfig) -> DoctorCheck:
    """Run at most one cheap completion against the real gateway."""
    try:
        client = make_client(config, mock=False)
        request = LLMRequest(
            messages=[LLMMessage(role="user", content=PROBE_PROMPT)],
            temperature=0.0,
            max_output_tokens=PROBE_MAX_OUTPUT_TOKENS,
        )
        _ = client.complete(Role.EXTRACTOR, request)
    except (LLMError, ProviderKeyError, ProviderConfigError, QuotaExceeded) as error:
        message = getattr(error, "message", str(error))
        return DoctorCheck(
            "probe",
            False,
            f"capability probe failed: {message}",
            "check the provider key, base_url, and quota, or pass --no-probe",
        )
    return DoctorCheck("probe", True, "capability probe succeeded")


__all__ = [
    "COST_NOTE",
    "ESTIMATED_CALLS_PER_PAPER",
    "ESTIMATED_OUTPUT_TOKENS_PER_CALL",
    "REQUIRED_ROLES",
    "RUNTIME_MODULES",
    "DoctorCheck",
    "DoctorReport",
    "PlanPaper",
    "PlanReport",
    "doctor",
    "inspector_available",
    "mock_responses_path",
    "plan",
    "summarizer_configured",
    "tool_loop_role",
    "vision_available",
    "vision_role_configured",
]
