#!/usr/bin/env python3
"""Check the submission package for links, secrets, data, and the mock quickstart.

The check reads tracked files only and never prints a matched credential value.
Exit codes:
    0  clean
    1  violations found
    2  usage or environment error
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_DOCS: tuple[str, ...] = (
    "README.md",
    "CREDITS.md",
    "docs/FAILURE.md",
    "docs/RUN_DETAILS.md",
    "docs/QUALITY_RUBRIC.md",
    "docs/QUALITY_SCORE.md",
    "docs/WRITEUP.md",
    "docs/VIDEO_SCRIPT.md",
    "docs/SUBMISSION.md",
)
TEXT_SUFFIXES: frozenset[str] = frozenset(
    {
        ".cfg",
        ".csv",
        ".example",
        ".ini",
        ".json",
        ".jsonl",
        ".md",
        ".py",
        ".sh",
        ".toml",
        ".txt",
        ".yaml",
        ".yml",
    }
)
PDF_SUFFIXES: frozenset[str] = frozenset({".pdf"})
DATA_PREFIXES: tuple[tuple[str, ...], ...] = (
    (".ai", "data"),
    ("docs", "competition", "data"),
)
FIXTURE_PREFIX: tuple[str, ...] = ("examples", "mini_paper")
MAX_SCAN_BYTES = 2_000_000

MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "env-key-value",
        re.compile(
            r"\bAIVONY_[A-Z0-9_]*_KEY\s*=\s*"
            r"(?!\s*(?:$|\.\.\.|<|your|YOUR|xxx|XXX|changeme|placeholder))(\S+)"
        ),
    ),
)


class CheckError(Exception):
    """Fatal error that prevents the check from running."""


def _run_git(root: Path, *arguments: str) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(root), *arguments],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        raise CheckError(message or "git command failed")
    return result.stdout


def _tracked_files(root: Path) -> list[PurePosixPath]:
    inside = _run_git(root, "rev-parse", "--is-inside-work-tree").decode().strip()
    if inside != "true":
        raise CheckError(f"{root} is not a git work tree")
    listing = _run_git(root, "ls-files", "-z").decode("utf-8", errors="replace")
    return [PurePosixPath(entry) for entry in listing.split("\0") if entry]


def _check_required_docs(root: Path) -> list[str]:
    return [
        f"missing required document: {path}"
        for path in REQUIRED_DOCS
        if not (root / path).is_file()
    ]


def _markdown_files(root: Path) -> list[Path]:
    files = [root / "README.md", root / "CREDITS.md"]
    files.extend(sorted((root / "docs").rglob("*.md")))
    return [path for path in files if path.is_file()]


def _is_external(target: str) -> bool:
    lowered = target.lower()
    if lowered.startswith(("#", "http://", "https://", "mailto:", "tel:", "data:")):
        return True
    return "<" in target or ">" in target


def _check_links(root: Path) -> list[str]:
    violations: list[str] = []
    for document in _markdown_files(root):
        text = document.read_text(encoding="utf-8", errors="replace")
        text = FENCED_CODE.sub("", text)
        for match in MARKDOWN_LINK.finditer(text):
            target = match.group(1).strip()
            if _is_external(target) or not target:
                continue
            path_part = unquote(target.split("#", maxsplit=1)[0])
            if not path_part or path_part == "-":
                continue
            candidate = Path(path_part)
            resolved = candidate if candidate.is_absolute() else document.parent / candidate
            if not resolved.exists():
                relative = document.relative_to(root)
                violations.append(f"broken link in {relative}: {target}")
    return violations


def _is_data_path(relative: PurePosixPath) -> bool:
    return any(relative.parts[: len(prefix)] == prefix for prefix in DATA_PREFIXES)


def _is_fixture_pdf(relative: PurePosixPath) -> bool:
    if relative.suffix.lower() not in PDF_SUFFIXES:
        return False
    return relative.parts[: len(FIXTURE_PREFIX)] == FIXTURE_PREFIX


def _check_tracked_data(root: Path, tracked: list[PurePosixPath]) -> list[str]:
    violations: list[str] = []
    for relative in tracked:
        if _is_data_path(relative):
            violations.append(f"tracked competition data path: {relative}")
        elif relative.suffix.lower() in PDF_SUFFIXES and not _is_fixture_pdf(relative):
            violations.append(f"tracked PDF outside examples/mini_paper: {relative}")
    return violations


def _scan_secrets(root: Path, tracked: list[PurePosixPath]) -> list[str]:
    violations: list[str] = []
    for relative in tracked:
        if relative.suffix.lower() not in TEXT_SUFFIXES and relative.name != ".env.example":
            continue
        path = root / Path(*relative.parts)
        try:
            if path.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line_number, line in enumerate(text.splitlines(), start=1):
            for rule, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    violations.append(f"possible {rule} in {relative}:{line_number}")
    return violations


def _check_todos(root: Path) -> list[str]:
    violations: list[str] = []
    for relative in ("README.md", "docs/WRITEUP.md"):
        path = root / relative
        if not path.is_file():
            continue
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "TODO" in line:
                violations.append(f"unresolved TODO in {relative}:{line_number}")
    return violations


def _check_mock(root: Path) -> list[str]:
    violations: list[str] = []
    parent = Path("/tmp/opencode")
    if not parent.is_dir():
        parent = None
    temporary = Path(tempfile.mkdtemp(prefix="aivony-submission-", dir=parent))
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "aivony",
                "review",
                str(root / "examples" / "mini_paper"),
                "--mock",
                "--out",
                str(temporary),
            ],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip().splitlines()
            tail = detail[-3:] if detail else ["no output"]
            violations.append(
                f"mock quickstart failed with exit {result.returncode}: {' | '.join(tail)}"
            )
            return violations
        expected = (
            temporary / "mini_paper" / "dossier.json",
            temporary / "mini_paper" / "dossier.md",
            temporary / "index.md",
            temporary / "collection_summary.md",
            temporary / "run_log.json",
        )
        for path in expected:
            if not path.is_file():
                violations.append(f"mock quickstart did not produce {path.name}")
        run_log = temporary / "run_log.json"
        if run_log.is_file():
            try:
                payload = json.loads(run_log.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                violations.append("mock run_log.json is not valid JSON")
            else:
                if payload.get("status") != "complete":
                    violations.append(
                        f"mock run_log.json status is {payload.get('status')!r}, expected 'complete'"
                    )
    finally:
        import shutil

        shutil.rmtree(temporary, ignore_errors=True)
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the AIvony submission package without reading secrets."
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument(
        "--skip-mock",
        action="store_true",
        help="skip the offline mock quickstart check",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="treat unresolved TODO markers as violations",
    )
    args = parser.parse_args(argv)
    root = args.root.resolve()

    try:
        tracked = _tracked_files(root)
    except CheckError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    violations: list[str] = []
    violations.extend(_check_required_docs(root))
    violations.extend(_check_links(root))
    violations.extend(_check_tracked_data(root, tracked))
    violations.extend(_scan_secrets(root, tracked))
    if args.strict:
        violations.extend(_check_todos(root))
    if not args.skip_mock:
        violations.extend(_check_mock(root))

    print(f"Checked {len(tracked)} tracked file(s), {len(_markdown_files(root))} Markdown file(s).")
    if violations:
        for violation in violations:
            print(f"FAIL {violation}")
        print(f"Submission check failed with {len(violations)} violation(s).")
        return 1

    print("Submission check passed.")
    if not args.strict:
        print("Note: TODO markers were not treated as failures; use --strict before submitting.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
