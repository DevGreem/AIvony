"""File allowlisting and visible-only persistence for paper ingestion.

Ingestion is the first of the four ordered phases: resolve the manifest, map
material types, apply deterministic filename rules, and build the file
allowlist. It never parses and never writes to the store; parsing, page
classification, and :func:`persist_visible` handle the remaining phases.
"""

from __future__ import annotations

import csv
import hashlib
import os
import posixpath
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from aivony.classify import PageManifests, classify_file
from aivony.parse import ParsedDocument
from aivony.policy import MATERIAL_TYPE_MAP
from aivony.store import Repository
from aivony.types import FileRecord

MANIFEST_ENV_VAR: Final[str] = "AIVONY_MANIFEST"
FOLDER_MANIFEST_NAME: Final[str] = "sources.csv"
PAPER_PDF_NAME: Final[str] = "paper.pdf"


@dataclass(frozen=True, slots=True)
class ManifestRow:
    """One collection-manifest row describing a paper file."""

    file: str
    material_type: str | None = None
    source_url: str = ""
    description: str = ""
    sha256: str = ""


@dataclass(frozen=True, slots=True)
class PaperFolder:
    """One paper directory and its classified files."""

    paper_id: str
    path: Path
    files: list[FileRecord]


@dataclass(frozen=True)
class FileManifest:
    """The allowlist for a collection or a single-paper folder."""

    collection_root: Path
    papers: list[PaperFolder]
    manifest_path: Path | None
    warnings: list[str] = field(default_factory=list[str])


def load_manifest(path: Path) -> list[ManifestRow]:
    """Read a ``sources.csv`` manifest.

    The ``file`` column is required; ``material_type``, ``source_url``,
    ``description``, and ``sha256`` are optional and may be absent.

    Raises:
        ValueError: if the file cannot be read or has no ``file`` column.
    """
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if header is None:
                return []
            columns = {name.strip().lower(): index for index, name in enumerate(header)}
            if "file" not in columns:
                raise ValueError(f"manifest {path} has no 'file' column")
            rows: list[ManifestRow] = []
            for values in reader:
                file_value = _column(values, columns, "file")
                if not file_value:
                    continue
                rows.append(
                    ManifestRow(
                        file=file_value.replace("\\", "/"),
                        material_type=_column(values, columns, "material_type") or None,
                        source_url=_column(values, columns, "source_url"),
                        description=_column(values, columns, "description"),
                        sha256=_column(values, columns, "sha256").lower(),
                    )
                )
            return rows
    except OSError as error:
        raise ValueError(f"cannot read manifest {path}: {error}") from error


def resolve_manifest(folder: Path, explicit: Path | None) -> Path | None:
    """Resolve the manifest by fixed precedence.

    The order is the explicit path, ``AIVONY_MANIFEST``, then
    ``<folder>/sources.csv``. A configured but missing explicit or environment
    path is returned as-is so ingestion can report it instead of silently
    falling back to another manifest.
    """
    if explicit is not None:
        return explicit.expanduser()
    from_env = os.environ.get(MANIFEST_ENV_VAR, "").strip()
    if from_env:
        return Path(from_env).expanduser()
    candidate = folder / FOLDER_MANIFEST_NAME
    return candidate if candidate.is_file() else None


def ingest_files(folder: Path, manifest: Path | None = None) -> FileManifest:
    """Build the file allowlist for a collection or a single paper folder.

    A folder with ``paper.pdf`` at its root is a one-paper collection whose
    paper ID is the folder name. Otherwise every immediate subdirectory with a
    ``paper.pdf`` is a paper.

    Raises:
        NotADirectoryError: if ``folder`` is not a directory.
        ValueError: if neither the folder nor its immediate subdirectories
            contain a ``paper.pdf``.
    """
    root = folder.expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"paper folder not found: {folder}")

    paper_dirs = _paper_directories(root)
    resolved_manifest = resolve_manifest(root, manifest)
    warnings: list[str] = []
    rows: list[ManifestRow] = []
    if resolved_manifest is not None:
        if resolved_manifest.is_file():
            try:
                rows = load_manifest(resolved_manifest)
            except ValueError as error:
                warnings.append(str(error))
        else:
            warnings.append(f"manifest not found: {resolved_manifest}")

    rows_by_path, rows_by_absolute = _index_rows(rows, resolved_manifest)
    papers: list[PaperFolder] = []
    for paper_dir in paper_dirs:
        files, file_warnings = _classify_folder_files(
            paper_dir,
            rows_by_path,
            rows_by_absolute,
            resolved_manifest,
        )
        warnings.extend(file_warnings)
        papers.append(PaperFolder(paper_id=paper_dir.name, path=paper_dir, files=files))

    return FileManifest(
        collection_root=root,
        papers=papers,
        manifest_path=resolved_manifest,
        warnings=warnings,
    )


def persist_visible(
    parsed: ParsedDocument,
    manifests: PageManifests,
    repository: Repository,
    run_id: str,
) -> None:
    """Persist quarantine metadata first, then only the visible spans.

    Quarantine rows carry identifiers, hash, label, reason, and a redacted
    header; the body text is never passed to the repository. Parse quality is
    stored for every parsed page, including quarantined ones.
    """
    for record in manifests.quarantine:
        repository.insert_quarantine(record)
    repository.insert_spans(run_id, parsed.paper_id, manifests.visible_spans)
    for quality in parsed.parse_quality:
        repository.insert_parse_quality(run_id, parsed.paper_id, quality)


def _paper_directories(root: Path) -> list[Path]:
    """Return the paper directories of a collection or single-paper folder."""
    if (root / PAPER_PDF_NAME).is_file():
        return [root]
    candidates = sorted(
        child
        for child in root.iterdir()
        if child.is_dir()
        and not child.is_symlink()
        and not child.name.startswith(".")
        and (child / PAPER_PDF_NAME).is_file()
    )
    if not candidates:
        raise ValueError(f"no {PAPER_PDF_NAME} found in {root} or its immediate subdirectories")
    return candidates


def _index_rows(
    rows: list[ManifestRow],
    manifest_path: Path | None,
) -> tuple[dict[str, ManifestRow], dict[str, ManifestRow]]:
    """Index manifest rows by collection-relative path and absolute path."""
    by_path: dict[str, ManifestRow] = {}
    by_absolute: dict[str, ManifestRow] = {}
    manifest_dir = None if manifest_path is None else manifest_path.parent
    for row in rows:
        key = posixpath.normpath(row.file)
        by_path.setdefault(key, row)
        if manifest_dir is not None:
            absolute = (manifest_dir / row.file).resolve()
            by_absolute.setdefault(str(absolute), row)
    return by_path, by_absolute


def _classify_folder_files(
    paper_dir: Path,
    rows_by_path: dict[str, ManifestRow],
    rows_by_absolute: dict[str, ManifestRow],
    manifest_path: Path | None,
) -> tuple[list[FileRecord], list[str]]:
    """Classify every allowlisted file of one paper directory."""
    files: list[FileRecord] = []
    warnings: list[str] = []
    resolved_manifest = None if manifest_path is None else manifest_path.resolve()

    for path in sorted(paper_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.is_symlink():
            warnings.append(f"symlink skipped: {path.relative_to(paper_dir).as_posix()}")
            continue
        if resolved_manifest is not None and path.resolve() == resolved_manifest:
            continue
        relative = path.relative_to(paper_dir).as_posix()
        if relative == FOLDER_MANIFEST_NAME:
            continue
        if _is_ignored(relative):
            continue

        digest = _sha256(path)
        row = _match_row(path, relative, rows_by_path, rows_by_absolute)
        material_type = None if row is None else row.material_type
        if material_type is not None and material_type not in MATERIAL_TYPE_MAP:
            warnings.append(
                f"unknown material type '{material_type}' for {relative}; "
                "falling back to filename and header rules"
            )
        if row is not None and row.sha256 and row.sha256 != digest:
            warnings.append(
                f"sha256 mismatch for {relative}: manifest {row.sha256}, computed {digest}"
            )

        provisional = FileRecord(
            path=relative,
            name=path.name,
            sha256=digest,
            material_type=material_type,
        )
        classification = classify_file(provisional)
        if classification.label == "unknown" and not classification.visible:
            warnings.append(f"unrecognized file {relative}; excluded from the visible manifest")
        files.append(
            FileRecord(
                path=relative,
                name=path.name,
                sha256=digest,
                material_type=material_type,
                label=classification.label,
                tier=classification.tier,
                visible=classification.visible,
                reason=classification.reason,
            )
        )
    return files, warnings


def _match_row(
    path: Path,
    relative: str,
    rows_by_path: dict[str, ManifestRow],
    rows_by_absolute: dict[str, ManifestRow],
) -> ManifestRow | None:
    """Match a file to a manifest row.

    The primary key is the path relative to the collection root. As a fallback
    for a manifest stored next to the collection (or for a single paper folder
    passed with a collection-level manifest), the row is resolved against the
    manifest directory and compared as an absolute path.
    """
    exact = rows_by_path.get(relative)
    if exact is not None:
        return exact
    absolute = rows_by_absolute.get(str(path.resolve()))
    if absolute is not None:
        return absolute
    suffix_matches = [row for key, row in rows_by_path.items() if key.endswith(f"/{relative}")]
    unique: dict[str, ManifestRow] = {row.file: row for row in suffix_matches}
    return next(iter(unique.values()), None) if len(unique) == 1 else None


def _column(values: list[str], columns: dict[str, int], name: str) -> str:
    """Read one trimmed column value from a CSV row."""
    index = columns.get(name)
    if index is None or index >= len(values):
        return ""
    return values[index].strip()


def _is_ignored(relative: str) -> bool:
    """Whether a paper-relative path is metadata noise, not paper content."""
    parts = Path(relative).parts
    return any(part.startswith(".") for part in parts) or "__pycache__" in parts


def _sha256(path: Path) -> str:
    """Return the SHA-256 digest of a file's bytes."""
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
