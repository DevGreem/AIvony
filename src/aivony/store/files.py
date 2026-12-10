"""Data and output roots, run directories, lockfiles, and atomic publish.

``--out`` names the output run directory; the data root defaults to
``~/.aivony`` and the run database lives at
``<data_root>/runs/<run_id>/run.sqlite``. Both roots and the output directory
are refused inside a git root unless ``allow_in_repo`` is set, and a non-empty
run directory is refused because ``--resume`` is out of scope for this slice.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from aivony.types import ValidationReport

DEFAULT_DATA_ROOT: Final[str] = "~/.aivony"
DEFAULT_OUT_DIRNAME: Final[str] = "out"
RUNS_DIRNAME: Final[str] = "runs"
RUN_DB_FILENAME: Final[str] = "run.sqlite"
LOCK_FILENAME: Final[str] = ".aivony.lock"
STAGING_DIRNAME: Final[str] = ".staging"
VALIDATION_FILENAME: Final[str] = "validation.json"


class LockError(RuntimeError):
    """Raised when the run directory is already locked by another writer."""


class UnsafePathError(ValueError):
    """Raised when a root or output path violates the storage guard."""


@dataclass(frozen=True, slots=True)
class Roots:
    """Resolved data and output roots shared by a run."""

    data_root: Path
    out_root: Path


@dataclass(frozen=True, slots=True)
class RunPaths:
    """Every path a single run needs."""

    run_id: str
    data_dir: Path
    run_db: Path
    out_dir: Path
    staging_dir: Path
    lock_path: Path


def find_git_root(start: str | Path) -> Path | None:
    """Walk up from ``start`` and return the first directory containing ``.git``."""
    current = _resolve_path(start)
    while True:
        if (current / ".git").exists():
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent


def resolve_roots(
    data_root: str | None,
    out_root: str | None,
    allow_in_repo: bool,
) -> Roots:
    """Resolve the data and output roots and enforce the git-root guard.

    Precedence for each root is the explicit argument, then
    ``AIVONY_DATA_ROOT``/``AIVONY_OUT``, then ``~/.aivony`` and its ``out/``.

    Raises:
        UnsafePathError: if a root is inside a git root and ``allow_in_repo``
            is false.
    """
    if data_root is not None:
        data = _resolve_path(data_root)
    else:
        data = _resolve_path(os.environ.get("AIVONY_DATA_ROOT") or DEFAULT_DATA_ROOT)
    if out_root is not None:
        out = _resolve_path(out_root)
    else:
        out = _resolve_path(os.environ.get("AIVONY_OUT") or (data / DEFAULT_OUT_DIRNAME))
    if not allow_in_repo:
        _reject_inside_git_root(data, "data root")
        _reject_inside_git_root(out, "output root")
    return Roots(data_root=data, out_root=out)


def prepare_run(
    out_dir: str | Path,
    data_root: str | None,
    allow_in_repo: bool,
) -> RunPaths:
    """Create the run directories and take the run lock.

    The run ID is the output directory name; the per-run database lives under
    ``<data_root>/runs/<run_id>/``. A non-empty output directory is refused,
    an existing run database for the same run ID is refused (never deleted
    automatically), and a lock file that already exists raises
    :class:`LockError`.

    Raises:
        UnsafePathError: if the output directory is inside a git root without
            ``allow_in_repo``, if it is not empty, or if an earlier run already
            owns ``<data_root>/runs/<run_id>/run.sqlite``.
        LockError: if another process holds the run lock.
    """
    data_root_resolved = (
        _resolve_path(data_root)
        if data_root is not None
        else _resolve_path(os.environ.get("AIVONY_DATA_ROOT") or DEFAULT_DATA_ROOT)
    )
    if not allow_in_repo:
        _reject_inside_git_root(data_root_resolved, "data root")
    out = _resolve_path(out_dir)
    if not allow_in_repo:
        _reject_inside_git_root(out, "output directory")

    run_id = out.name
    if not run_id:
        raise UnsafePathError(f"cannot derive a run ID from: {out}")
    data_dir = data_root_resolved / RUNS_DIRNAME / run_id
    run_db = data_dir / RUN_DB_FILENAME
    if run_db.exists():
        raise UnsafePathError(
            f"data directory for run {run_id!r} is not empty: found an existing run "
            f"database at {run_db}. Use a new --out name or delete {data_dir} if you "
            "do not need it."
        )

    lock_path = out / LOCK_FILENAME
    if out.exists():
        if lock_path.exists():
            raise LockError(f"run directory is already locked: {out}")
        if any(out.iterdir()):
            raise UnsafePathError(f"run directory is not empty: {out}")
    out.mkdir(parents=True, exist_ok=True)

    acquire_lock(lock_path)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        staging_dir = out / STAGING_DIRNAME
        staging_dir.mkdir(parents=True, exist_ok=True)
    except BaseException:
        release_lock(lock_path)
        raise

    return RunPaths(
        run_id=run_id,
        data_dir=data_dir,
        run_db=run_db,
        out_dir=out,
        staging_dir=staging_dir,
        lock_path=lock_path,
    )


def prepare_resume(
    out_dir: str | Path,
    data_root: str | None,
    allow_in_repo: bool,
) -> RunPaths:
    """Open an existing run directory and take its lock.

    Unlike :func:`prepare_run` this never creates a new run ID and never deletes
    anything. It requires the output directory and its run database to exist; a
    missing database is reported so the service can explain the fix.

    Raises:
        UnsafePathError: if the output directory or database is missing, or the
            output is inside a git root without ``allow_in_repo``.
        LockError: if another process already holds the run lock.
    """
    data_root_resolved = (
        _resolve_path(data_root)
        if data_root is not None
        else _resolve_path(os.environ.get("AIVONY_DATA_ROOT") or DEFAULT_DATA_ROOT)
    )
    if not allow_in_repo:
        _reject_inside_git_root(data_root_resolved, "data root")
    out = _resolve_path(out_dir)
    if not allow_in_repo:
        _reject_inside_git_root(out, "output directory")
    if not out.is_dir():
        raise UnsafePathError(f"run directory does not exist: {out}")

    run_id = out.name
    if not run_id:
        raise UnsafePathError(f"cannot derive a run ID from: {out}")
    data_dir = data_root_resolved / RUNS_DIRNAME / run_id
    run_db = data_dir / RUN_DB_FILENAME
    if not run_db.is_file():
        raise UnsafePathError(
            f"no run database for {run_id!r} at {run_db}; --resume needs an "
            "existing run created under the same data root"
        )

    lock_path = out / LOCK_FILENAME
    if lock_path.exists():
        raise LockError(f"run directory is already locked: {out}")
    acquire_lock(lock_path)
    try:
        staging_dir = out / STAGING_DIRNAME
        staging_dir.mkdir(parents=True, exist_ok=True)
    except BaseException:
        release_lock(lock_path)
        raise

    return RunPaths(
        run_id=run_id,
        data_dir=data_dir,
        run_db=run_db,
        out_dir=out,
        staging_dir=staging_dir,
        lock_path=lock_path,
    )


def acquire_lock(path: Path) -> None:
    """Create the lock file exclusively and record the owning process.

    Raises:
        LockError: if the lock file already exists.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise LockError(f"lock file already exists: {path}") from exc
    payload = json.dumps({"pid": os.getpid(), "created_at": datetime.now(UTC).isoformat()})
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        _ = handle.write(payload + "\n")


def release_lock(path: Path) -> None:
    """Remove the lock file if it is present."""
    path.unlink(missing_ok=True)


def compute_file_hashes(folder: Path) -> dict[str, str]:
    """Hash every file under ``folder``, keyed by its POSIX relative path."""
    root = folder.resolve()
    hashes: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        hashes[path.relative_to(root).as_posix()] = digest
    return hashes


def publish_dossier(
    paths: RunPaths,
    paper_id: str,
    files: dict[str, str],
    *,
    replace_existing: bool = False,
) -> None:
    """Write a dossier to staging and publish it with one atomic rename.

    The whole paper directory is moved with a single ``os.replace``, so a
    failure while writing never leaves a half-published dossier. Each paper is
    published at most once per run unless ``replace_existing`` is set, which a
    resume uses to replace a previously failed paper. ``validation.json`` is
    added afterwards with :func:`write_validation`.

    Raises:
        UnsafePathError: if a path component could escape the output tree or
            if the paper's dossier directory already exists without
            ``replace_existing``.
    """
    paper_dirname = _safe_component(paper_id)
    staged_dir = paths.staging_dir / paper_dirname
    final_dir = paths.out_dir / paper_dirname
    if final_dir.exists() and not replace_existing:
        raise UnsafePathError(
            f"dossier for paper {paper_id!r} is already published at {final_dir}; "
            "a paper is published at most once per run"
        )
    if staged_dir.exists():
        shutil.rmtree(staged_dir)
    staged_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        staged = staged_dir / _safe_component(name)
        _ = staged.write_text(content, encoding="utf-8", newline="\n")
    if not final_dir.exists():
        try:
            os.replace(staged_dir, final_dir)
        except OSError as exc:
            if final_dir.exists():
                raise UnsafePathError(
                    f"dossier for paper {paper_id!r} is already published at {final_dir}; "
                    "a paper is published at most once per run"
                ) from exc
            raise
        return

    # Resume path: keep the old directory until the new one is in place so a
    # crash never removes the only published copy.
    backup = paths.staging_dir / f".previous-{paper_dirname}"
    if backup.exists():
        shutil.rmtree(backup)
    os.replace(final_dir, backup)
    try:
        os.replace(staged_dir, final_dir)
    except BaseException:
        if not final_dir.exists():
            os.replace(backup, final_dir)
        raise
    shutil.rmtree(backup, ignore_errors=True)


def write_validation(paths: RunPaths, paper_id: str, report: ValidationReport) -> Path:
    """Add ``validation.json`` to a paper's directory and return its path.

    Called after :func:`publish_dossier`; the published dossier files are
    never deleted or rewritten here.
    """
    paper_dirname = _safe_component(paper_id)
    target_dir = paths.out_dir / paper_dirname
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / VALIDATION_FILENAME
    temporary = target.with_name(f"{VALIDATION_FILENAME}.tmp")
    payload = json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False)
    _ = temporary.write_text(payload + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, target)
    return target


def _resolve_path(value: str | Path) -> Path:
    """Expand ``~`` and return an absolute path without requiring it to exist."""
    return Path(value).expanduser().resolve()


def _reject_inside_git_root(path: Path, label: str) -> None:
    """Raise when ``path`` sits inside a git working tree."""
    git_root = find_git_root(path)
    if git_root is None:
        return
    if path == git_root or git_root in path.parents:
        raise UnsafePathError(
            f"{label} {path} is inside the git root {git_root}; pass --allow-in-repo to allow it"
        )


def _safe_component(value: str) -> str:
    """Reject a path component that could escape its parent directory."""
    if value in {"", ".", ".."} or "/" in value or "\\" in value:
        raise UnsafePathError(f"unsafe path component: {value!r}")
    return value
