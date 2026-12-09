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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from aivony.classify import classify_pages
from aivony.ingest import FileManifest, PaperFolder, ingest_files, load_manifest
from aivony.llm import (
    ENV_MOCK_RESPONSES,
    LLMError,
    LLMRequest,
    ProviderConfigError,
    ProviderKeyError,
    load_mock_responses,
    make_client,
    resolve_provider,
    validate_capabilities,
)
from aivony.parse import parse_folder
from aivony.types import AppConfig, LLMMessage, Role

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
PROBE_PROMPT: Final[str] = "Reply with the single word ok."
PROBE_MAX_OUTPUT_TOKENS: Final[int] = 8
ESTIMATED_CALLS_PER_PAPER: Final[int] = 3
ESTIMATED_TOKEN_BASE: Final[int] = 2000
COST_NOTE: Final[str] = "pricing deferred"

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


@dataclass(frozen=True, slots=True)
class PlanReport:
    """The full inventory plan for a collection or a single paper folder."""

    papers: list[PlanPaper]
    estimated_calls: int
    estimated_tokens: int
    estimated_cost_usd: float | None = None
    cost_note: str = COST_NOTE
    warnings: list[str] = field(default_factory=list[str])


def mock_responses_path() -> Path | None:
    """Resolve the mock responses file from the environment or the repository."""
    env_path = os.environ.get(ENV_MOCK_RESPONSES, "").strip()
    if env_path:
        return Path(env_path).expanduser()
    candidate = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "mock_responses.json"
    return candidate if candidate.is_file() else None


def doctor(
    config: AppConfig,
    out_root: str | Path,
    *,
    mock: bool = False,
    no_probe: bool = False,
) -> DoctorReport:
    """Check the environment before any spend.

    Exactly one provider probe runs unless ``mock`` or ``no_probe`` is set, and
    the mock path never reads a provider key.
    """
    output_root = Path(out_root).expanduser()
    checks: list[DoctorCheck] = [
        _python_check(),
        _imports_check(),
        _keys_check(config, mock=mock),
        _capabilities_check(config, mock=mock),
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
) -> PlanReport:
    """Inventory every paper and estimate calls and tokens without a model.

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
    papers: list[PlanPaper] = []
    for paper in ingested.papers:
        entry, paper_warnings = _plan_paper(paper, ingested, config)
        papers.append(entry)
        warnings.extend(paper_warnings)

    estimated_calls = sum(entry.estimated_calls for entry in papers)
    estimated_tokens = sum(entry.estimated_tokens for entry in papers)
    return PlanReport(
        papers=papers,
        estimated_calls=estimated_calls,
        estimated_tokens=estimated_tokens,
        estimated_cost_usd=None,
        cost_note=COST_NOTE,
        warnings=warnings,
    )


def _plan_paper(
    paper: PaperFolder,
    ingested: FileManifest,
    config: AppConfig,
) -> tuple[PlanPaper, list[str]]:
    """Inventory one paper, degrading to a warning when parsing fails."""
    files = [record.path for record in paper.files]
    detected_code = any(_is_code_file(record.path) for record in paper.files)
    execution_available = detected_code and config.execution_policy.strip().lower() != "disabled"
    try:
        parsed = parse_folder(paper.files, paper.paper_id, paper.path)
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
            ),
            [warning],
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
    """Check JSON output and context sizes for every required role."""
    if mock:
        return DoctorCheck("capabilities", True, "mock mode: capabilities are not used")
    problems = validate_capabilities(config, list(REQUIRED_ROLES))
    if problems:
        return DoctorCheck(
            "capabilities",
            False,
            "; ".join(problems),
            "assign each role to a JSON-capable provider with a positive max_context",
        )
    return DoctorCheck("capabilities", True, "required roles support structured output")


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
    except (LLMError, ProviderKeyError, ProviderConfigError) as error:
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
    "REQUIRED_ROLES",
    "RUNTIME_MODULES",
    "DoctorCheck",
    "DoctorReport",
    "PlanPaper",
    "PlanReport",
    "doctor",
    "mock_responses_path",
    "plan",
]
