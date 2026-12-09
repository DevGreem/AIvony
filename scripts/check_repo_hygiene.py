#!/usr/bin/env python3
"""Repository hygiene check for AIvony.

Fails when the git index contains competition data, credentials, paper PDFs
outside the synthetic fixture, workbooks, R data files, archives, or files
larger than 1 MB. When a manifest is available, local SHA-256 hashes are
compared against it.

Exit codes:
    0  clean
    1  violations found
    2  usage or git error
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

FIXTURE_PREFIX: tuple[str, ...] = ("examples", "mini_paper")
DATA_PREFIXES: tuple[tuple[str, ...], ...] = (
    (".ai", "data"),
    ("docs", "competition", "data"),
)
MAX_FILE_BYTES = 1_000_000
DOCUMENT_SUFFIXES: frozenset[str] = frozenset({".pdf", ".xlsx", ".xls", ".rda"})
ARCHIVE_SUFFIXES: frozenset[str] = frozenset({".zip"})
SECRET_SUFFIXES: frozenset[str] = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".ovpn", ".kdbx"}
)
SECRET_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        ".envrc",
        ".git-credentials",
        ".netrc",
        ".npmrc",
        ".pgpass",
        ".pypirc",
        "credentials.json",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
    }
)


class HygieneError(Exception):
    """Fatal error that prevents the check from running."""


@dataclass(frozen=True)
class Violation:
    path: str
    reason: str
    fix: str


@dataclass(frozen=True)
class ManifestRow:
    path: str
    sha256: str


def _under_fixture(relative: PurePosixPath) -> bool:
    return relative.parts[: len(FIXTURE_PREFIX)] == FIXTURE_PREFIX


def _under_data_dir(relative: PurePosixPath) -> bool:
    return any(relative.parts[: len(prefix)] == prefix for prefix in DATA_PREFIXES)


def _is_secret(relative: PurePosixPath) -> bool:
    name = relative.name.lower()
    if name in SECRET_NAMES:
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    if relative.suffix.lower() in SECRET_SUFFIXES:
        return True
    return "secrets" in (part.lower() for part in relative.parts[:-1])


def _is_archive(relative: PurePosixPath) -> bool:
    name = relative.name.lower()
    return relative.suffix.lower() in ARCHIVE_SUFFIXES or name.endswith(".tar.gz")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tracked_files(root: Path) -> list[PurePosixPath]:
    probe = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0 or probe.stdout.strip() != "true":
        raise HygieneError(f"{root} is not a git work tree")

    listing = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True,
        text=True,
        check=False,
    )
    if listing.returncode != 0:
        message = listing.stderr.strip() or "git ls-files failed"
        raise HygieneError(f"cannot read the git index: {message}")
    return [PurePosixPath(entry) for entry in listing.stdout.split("\0") if entry]


def _check_file(root: Path, relative: PurePosixPath) -> list[Violation]:
    path = str(relative)
    violations: list[Violation] = []

    if _under_data_dir(relative):
        violations.append(
            Violation(
                path=path,
                reason="competition data must never be tracked",
                fix=(
                    f'git rm -r --cached -- "{path}" and keep it under the ignored '
                    "local data root; only synthetic fixtures may be committed"
                ),
            )
        )
        return violations

    if _is_secret(relative):
        violations.append(
            Violation(
                path=path,
                reason="credential or environment file must not be tracked",
                fix=(
                    f'git rm --cached -- "{path}"; rotate the credential if it was '
                    "pushed and keep only variable names in .env.example"
                ),
            )
        )
        return violations

    if not _under_fixture(relative):
        if relative.suffix.lower() in DOCUMENT_SUFFIXES:
            violations.append(
                Violation(
                    path=path,
                    reason="paper PDF, workbook, or R data file outside the synthetic fixture",
                    fix=(
                        f'git rm --cached -- "{path}" and keep the source in an ignored '
                        "data root; only examples/mini_paper/ may be committed"
                    ),
                )
            )
            return violations

        if _is_archive(relative):
            violations.append(
                Violation(
                    path=path,
                    reason="archive outside the synthetic fixture",
                    fix=(f'git rm --cached -- "{path}" and store archives outside the repository'),
                )
            )
            return violations

    local = root / Path(*relative.parts)
    try:
        size = local.stat().st_size
    except OSError:
        return violations
    if size > MAX_FILE_BYTES:
        violations.append(
            Violation(
                path=path,
                reason=f"tracked file is {size} bytes (limit {MAX_FILE_BYTES})",
                fix=(
                    f'git rm --cached -- "{path}"; large files belong in an external '
                    "data root, not in the repository"
                ),
            )
        )
    return violations


def _resolve_manifest(root: Path, explicit: str | None) -> Path | None:
    if explicit is not None:
        candidate = Path(explicit).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        if not candidate.is_file():
            raise HygieneError(f"manifest not found: {candidate}")
        return candidate

    from_env = os.environ.get("AIVONY_MANIFEST", "").strip()
    if from_env:
        candidate = Path(from_env).expanduser()
        if not candidate.is_file():
            print(f"WARNING: AIVONY_MANIFEST points to a missing file: {candidate}")
            return None
        return candidate

    default = root / ".ai" / "data" / "sources.csv"
    if default.is_file():
        return default
    print(f"WARNING: no manifest found at {default}; hash comparison skipped")
    return None


def _read_manifest(path: Path) -> list[ManifestRow]:
    rows: list[ManifestRow] = []
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            fields = set(reader.fieldnames or [])
            if "file" not in fields or "sha256" not in fields:
                print(
                    f"WARNING: manifest {path} lacks 'file' or 'sha256' columns; "
                    "hash comparison skipped"
                )
                return rows
            for record in reader:
                file_value = (record.get("file") or "").strip()
                hash_value = (record.get("sha256") or "").strip().lower()
                if file_value and hash_value:
                    rows.append(ManifestRow(path=file_value, sha256=hash_value))
    except OSError as error:
        raise HygieneError(f"cannot read manifest {path}: {error}") from error
    return rows


def _check_manifest(root: Path, manifest: Path) -> tuple[list[Violation], list[str]]:
    violations: list[Violation] = []
    warnings: list[str] = []
    collection_root = manifest.parent

    for row in _read_manifest(manifest):
        local = collection_root / row.path
        if not local.is_file():
            warnings.append(f"manifest lists a missing local file: {row.path}")
            continue
        actual = _sha256_file(local)
        if actual == row.sha256:
            continue
        try:
            display = str(local.resolve().relative_to(root.resolve()))
        except ValueError:
            display = str(local)
        violations.append(
            Violation(
                path=display,
                reason=f"sha256 mismatch for manifest entry {row.path}",
                fix="restore the file from its source or refresh the manifest hash",
            )
        )
    return violations, warnings


def _print_violations(violations: list[Violation]) -> None:
    for violation in sorted(violations, key=lambda item: item.path):
        print(f"FAIL {violation.path}: {violation.reason}")
        print(f"  fix: {violation.fix}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check repository hygiene for AIvony.")
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="repository root (default: current directory)",
    )
    parser.add_argument(
        "--manifest",
        type=str,
        default=None,
        help="sources.csv manifest used for hash comparison",
    )
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()

    try:
        tracked = _tracked_files(root)
    except HygieneError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    violations: list[Violation] = []
    for relative in tracked:
        violations.extend(_check_file(root, relative))

    warnings: list[str] = []
    try:
        manifest = _resolve_manifest(root, args.manifest)
        if manifest is not None:
            manifest_violations, manifest_warnings = _check_manifest(root, manifest)
            violations.extend(manifest_violations)
            warnings.extend(manifest_warnings)
    except HygieneError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    for warning in warnings:
        print(f"WARNING: {warning}")

    print(f"Checked {len(tracked)} tracked file(s).")
    if violations:
        _print_violations(violations)
        print(f"Hygiene check failed with {len(violations)} violation(s).")
        return 1

    print("Hygiene check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
