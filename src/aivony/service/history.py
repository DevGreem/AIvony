"""Discover and reconstruct published runs from the output tree.

The module is read-only and service-side: it scans immediate children of the
configured ``out_root``, validates every path stays under that root, and rebuilds
the public ``RunResult`` from the published files. It never opens SQLite, never
calls a provider, and never reads a key, so a restarted UI can list and open
previous runs without weakening the service-only boundary.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from aivony.types import RunHistoryEntry, elapsed_ms, normalize_run_name

from .config import load_app_config
from .errors import ConfigError
from .review_service import PaperResult, RunResult

_DEFAULT_OUT_ROOT: Final[Path] = Path.home() / ".aivony" / "out"
_OUT_ENV: Final[str] = "AIVONY_OUT"
_MAX_RUNS: Final[int] = 200
_PUBLISHED_STATUS: Final[str] = "published"
_VALIDATION_FAILED: Final[str] = "validation_failed"
_RUN_LOG: Final[str] = "run_log.json"
_INDEX: Final[str] = "index.md"
_COLLECTION_SUMMARY: Final[str] = "collection_summary.md"
_DOSSIER_JSON: Final[str] = "dossier.json"
_DOSSIER_MARKDOWN: Final[str] = "dossier.md"
_VALIDATION_JSON: Final[str] = "validation.json"
_EXECUTIONS_JSON: Final[str] = "executions.json"


class DefaultRunHistory:
    """List and load the runs published under the output root.

    ``root`` is an optional explicit output root for tests and embedding. When
    it is ``None`` the root is resolved exactly like the service does it:
    ``config.out_root``, then ``AIVONY_OUT``, then ``~/.aivony/out``.
    """

    def __init__(self, root: str | Path | None = None) -> None:
        self._root: Path | None = None if root is None else Path(root).expanduser()

    def out_root(self) -> Path:
        """Return the configured output root with ``~`` expanded."""
        if self._root is not None:
            return self._root
        config_root = self._config_root()
        if config_root:
            return Path(config_root).expanduser()
        environment = os.environ.get(_OUT_ENV, "").strip()
        if environment:
            return Path(environment).expanduser()
        return _DEFAULT_OUT_ROOT

    def list_runs(self) -> list[RunHistoryEntry]:
        """Return up to 200 published runs, newest first.

        Only immediate children of the output root are considered. A directory
        qualifies when it has ``run_log.json`` or at least one paper
        subdirectory with a published dossier. Hidden directories (including
        ``.staging``) are skipped, and an unreadable root yields an empty list
        rather than an exception.
        """
        root = self._resolved_root()
        try:
            children = list(root.iterdir())
        except OSError:
            return []

        found: list[tuple[float, str, RunHistoryEntry]] = []
        for child in children:
            if child.name.startswith("."):
                continue
            try:
                if not child.is_dir():
                    continue
                mtime = child.stat().st_mtime
            except OSError:
                continue
            entry = self._entry(child, mtime)
            if entry is not None:
                found.append((mtime, child.name, entry))

        found.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item[2] for item in found[:_MAX_RUNS]]

    def load_run(self, out_dir: str) -> RunResult | None:
        """Rebuild one published run, or return ``None`` when it is not safe.

        The directory must resolve inside the output root. A run log is parsed
        first; a malformed or absent log falls back to the dossier files, which
        is what older runs have. No database is opened.
        """
        root = self._resolved_root()
        try:
            candidate = Path(out_dir).expanduser()
            if not candidate.is_absolute():
                candidate = root / candidate
            resolved = candidate.resolve(strict=False)
        except (OSError, RuntimeError):
            return None
        if not resolved.is_relative_to(root):
            return None
        if not resolved.is_dir():
            return None
        return self._load_run_dir(resolved)

    def _config_root(self) -> str | None:
        """Read ``out_root`` from the configuration, ignoring an invalid file."""
        try:
            return load_app_config().out_root
        except ConfigError:
            return None

    def _resolved_root(self) -> Path:
        """Resolve the output root without requiring it to exist."""
        root = self.out_root()
        try:
            return root.resolve(strict=False)
        except (OSError, RuntimeError):
            return root

    def _entry(self, run_dir: Path, mtime: float) -> RunHistoryEntry | None:
        """Describe one candidate directory, or dismiss it when it has no run."""
        has_run_log = (run_dir / _RUN_LOG).is_file()
        dossier_dirs = _dossier_dirs(run_dir)
        if not has_run_log and not dossier_dirs:
            return None

        document = _read_json_object(run_dir / _RUN_LOG) if has_run_log else None
        if document is not None:
            papers = _log_papers(document)
            status = _text(document.get("status")) or "unknown"
            paper_count = len(papers) if papers else len(dossier_dirs)
            created_at = _text(document.get("started_at")) or _mtime_text(mtime)
            name = _run_name(document.get("name"))
            elapsed = _document_elapsed_ms(document)
        else:
            status = _PUBLISHED_STATUS
            paper_count = len(dossier_dirs)
            created_at = _mtime_text(mtime)
            name = None
            elapsed = None

        return RunHistoryEntry(
            run_id=run_dir.name,
            name=name,
            out_dir=str(run_dir),
            status=status,
            paper_count=paper_count,
            created_at=created_at,
            elapsed_ms=elapsed,
            has_run_log=has_run_log,
            has_index=(run_dir / _INDEX).is_file(),
            has_collection_summary=(run_dir / _COLLECTION_SUMMARY).is_file(),
        )

    def _load_run_dir(self, run_dir: Path) -> RunResult | None:
        """Build the public result from a run log, a dossier fallback, or both."""
        document = _read_json_object(run_dir / _RUN_LOG)
        if document is not None:
            papers = _papers_from_log(run_dir, document)
            if not papers:
                papers = _papers_from_dossiers(run_dir)
        else:
            papers = _papers_from_dossiers(run_dir)
        if document is None and not papers:
            return None

        artifacts: dict[str, str] = {}
        for key, name in (
            ("run_log", _RUN_LOG),
            ("index", _INDEX),
            ("collection_summary", _COLLECTION_SUMMARY),
        ):
            path = run_dir / name
            if path.is_file():
                artifacts[key] = str(path)

        name = None if document is None else _run_name(document.get("name"))
        elapsed = None if document is None else _document_elapsed_ms(document)
        return RunResult(
            run_id=run_dir.name,
            out_dir=str(run_dir),
            papers=papers,
            exit_code=_exit_code(papers),
            errors=[],
            name=name,
            elapsed_ms=elapsed,
            checks_enabled=True,
            artifacts=artifacts,
        )


def _dossier_dirs(run_dir: Path) -> list[Path]:
    """Return the immediate paper directories with a published dossier."""
    try:
        children = sorted(
            (
                child
                for child in run_dir.iterdir()
                if child.is_dir() and not child.name.startswith(".")
            ),
            key=lambda child: child.name,
        )
    except OSError:
        return []
    return [
        child
        for child in children
        if (child / _DOSSIER_JSON).is_file() or (child / _DOSSIER_MARKDOWN).is_file()
    ]


def _papers_from_log(run_dir: Path, document: dict[str, Any]) -> list[PaperResult]:
    """Build one paper result per valid entry of ``run_log.json``."""
    papers: list[PaperResult] = []
    for record in _log_papers(document):
        paper_id = _safe_name(record.get("paper_id"))
        if paper_id is None:
            continue
        papers.append(
            PaperResult(
                paper_id=paper_id,
                status=_text(record.get("status")) or "failed",
                validation_status=_text(record.get("validation_status")) or "ok",
                dossier_paths=_dossier_paths(run_dir / paper_id),
                error=_text(record.get("failure_reason")),
                elapsed_ms=elapsed_ms(
                    _text(record.get("started_at")),
                    _text(record.get("ended_at")),
                ),
            )
        )
    return papers


def _papers_from_dossiers(run_dir: Path) -> list[PaperResult]:
    """Synthesize paper results from dossiers when no usable run log exists."""
    papers: list[PaperResult] = []
    for paper_dir in _dossier_dirs(run_dir):
        document = _read_json_object(paper_dir / _DOSSIER_JSON)
        validation_failed = (paper_dir / _VALIDATION_JSON).is_file()
        papers.append(
            PaperResult(
                paper_id=paper_dir.name,
                status=(_text(document.get("status")) if document is not None else None) or "ok",
                validation_status=_VALIDATION_FAILED if validation_failed else "ok",
                dossier_paths=_dossier_paths(paper_dir),
                error=(_text(document.get("failure_reason")) if document is not None else None),
            )
        )
    return papers


def _dossier_paths(paper_dir: Path) -> dict[str, str]:
    """Return the published dossier file paths that exist for one paper."""
    paths: dict[str, str] = {}
    for key, name in (
        ("json", _DOSSIER_JSON),
        ("markdown", _DOSSIER_MARKDOWN),
        ("validation", _VALIDATION_JSON),
        ("executions", _EXECUTIONS_JSON),
    ):
        path = paper_dir / name
        if path.is_file():
            paths[key] = str(path)
    return paths


def _exit_code(papers: list[PaperResult]) -> int:
    """Map the reconstructed papers to the service exit-code contract."""
    if any(paper.validation_status == _VALIDATION_FAILED for paper in papers):
        return 4
    if all(paper.status == "ok" for paper in papers):
        return 0
    return 3


def _log_papers(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the run-log paper records whose identifier is a safe name."""
    raw = document.get("papers")
    if not isinstance(raw, list):
        return []
    records: list[dict[str, Any]] = []
    for item in cast(list[object], raw):
        if not isinstance(item, dict):
            continue
        record = cast(dict[str, Any], item)
        if _safe_name(record.get("paper_id")) is not None:
            records.append(record)
    return records


def _safe_name(value: object) -> str | None:
    """Accept only a plain subdirectory name, never a path fragment."""
    if not isinstance(value, str):
        return None
    name = value.strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        return None
    return name


def _read_json_object(path: Path) -> dict[str, Any] | None:
    """Read a JSON object, returning ``None`` for any read or parse problem."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    try:
        document: object = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(document, dict):
        return None
    return cast(dict[str, Any], document)


def _text(value: object) -> str | None:
    """Return a trimmed non-empty string, or ``None``."""
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _run_name(value: object) -> str | None:
    """Return a usable run label, degrading malformed text to ``None``."""
    text = _text(value)
    if text is None:
        return None
    try:
        return normalize_run_name(text)
    except ValueError:
        return None


def _document_elapsed_ms(document: dict[str, Any]) -> int | None:
    """Derive a run's elapsed time from its logged ISO-8601 timestamps."""
    return elapsed_ms(_text(document.get("started_at")), _text(document.get("ended_at")))


def _mtime_text(mtime: float) -> str:
    """Render a directory mtime as a UTC ISO timestamp."""
    return datetime.fromtimestamp(mtime, tz=UTC).isoformat(timespec="seconds")


__all__ = ["DefaultRunHistory"]
