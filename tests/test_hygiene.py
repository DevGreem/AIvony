"""Offline tests for scripts/check_repo_hygiene.py."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_repo_hygiene.py"


def _git(repo: Path, *args: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _init_repo(path: Path) -> None:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "hygiene@example.com")
    _git(path, "config", "user.name", "Hygiene Test")
    _git(path, "config", "commit.gpgsign", "false")


def _run_hygiene(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    environment = dict(os.environ)
    environment["AIVONY_MANIFEST"] = ""
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=repo,
        env=environment,
    )


def test_rejects_pdf_outside_fixture(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    papers = repo / "papers"
    papers.mkdir()
    (papers / "paper.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    _git(repo, "add", "-A")

    result = _run_hygiene(repo)

    assert result.returncode == 1
    assert "papers/paper.pdf" in result.stdout
    assert "examples/mini_paper" in result.stdout
    assert "Hygiene check failed" in result.stdout


def test_rejects_tracked_competition_data(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    data_dir = repo / ".ai" / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "notes.txt").write_text("local notes\n", encoding="utf-8")
    _git(repo, "add", "-f", ".ai/data/notes.txt")

    result = _run_hygiene(repo)

    assert result.returncode == 1
    assert ".ai/data/notes.txt" in result.stdout
    assert "competition data" in result.stdout


def test_accepts_fixture_pdf(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    fixture = repo / "examples" / "mini_paper"
    fixture.mkdir(parents=True)
    (fixture / "paper.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    _git(repo, "add", "-A")

    result = _run_hygiene(repo)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Hygiene check passed" in result.stdout


def test_rejects_large_file_inside_fixture(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    fixture = repo / "examples" / "mini_paper"
    fixture.mkdir(parents=True)
    oversized = b"x" * 1_000_001
    (fixture / "paper.pdf").write_bytes(oversized)
    (fixture / "measurements.bin").write_bytes(oversized)
    _git(repo, "add", "-A")

    result = _run_hygiene(repo)

    assert result.returncode == 1
    assert "examples/mini_paper/paper.pdf" in result.stdout
    assert "examples/mini_paper/measurements.bin" in result.stdout
    assert "limit 1000000" in result.stdout
    assert "Hygiene check failed" in result.stdout


def test_rejects_ssh_private_key(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    (repo / "id_rsa").write_text("placeholder key material\n", encoding="utf-8")
    _git(repo, "add", "-A")

    result = _run_hygiene(repo)

    assert result.returncode == 1
    assert "id_rsa" in result.stdout
    assert "credential" in result.stdout


def test_reports_manifest_hash_mismatch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _init_repo(repo)
    data_dir = repo / ".ai" / "data"
    data_dir.mkdir(parents=True)
    (data_dir / "table.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (data_dir / "sources.csv").write_text(
        "file,material_type,source_url,description,sha256\n"
        "table.csv,Processed study data,,,deadbeef\n",
        encoding="utf-8",
    )

    result = _run_hygiene(repo)

    assert result.returncode == 1
    assert "sha256 mismatch" in result.stdout
    assert "table.csv" in result.stdout
