"""Tests for manifest resolution, file allowlisting, and visible persistence."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

import aivony.ingest as ingest_module
from aivony.classify import classify_pages
from aivony.ingest import (
    FileManifest,
    ManifestRow,
    PaperFolder,
    ingest_files,
    load_manifest,
    persist_visible,
    resolve_manifest,
)
from aivony.parse import parse_folder
from aivony.store import Database, Repository
from aivony.types import EvidenceTier, FileRecord

FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
EMBEDDED_CANARY = "CORRECTION-CANARY-BODY-9f3a"
SEPARATE_CANARY = "SEPARATE-CORRECTION-BODY-1c7b"
MANIFEST_HEADER = "file,material_type,source_url,description,sha256\n"


def _copy_paper(destination: Path) -> Path:
    """Copy the fixture paper, README, and data file into a temp paper folder."""
    destination.mkdir(parents=True, exist_ok=True)
    _ = shutil.copy2(FIXTURE / "paper.pdf", destination / "paper.pdf")
    _ = shutil.copy2(FIXTURE / "README.md", destination / "README.md")
    (destination / "data").mkdir(exist_ok=True)
    _ = shutil.copy2(
        FIXTURE / "data" / "measurements.csv", destination / "data" / "measurements.csv"
    )
    (destination / "supplements").mkdir(exist_ok=True)
    _ = shutil.copy2(
        FIXTURE / "supplements" / "correction.pdf",
        destination / "supplements" / "correction.pdf",
    )
    return destination


def _write_manifest(path: Path, rows: list[str]) -> Path:
    """Write a minimal manifest with the canonical header."""
    path.write_text(MANIFEST_HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def _by_path(manifest: FileManifest) -> dict[str, FileRecord]:
    """Return the file records of a one-paper manifest keyed by relative path."""
    paper = manifest.papers[0]
    return {record.path: record for record in paper.files}


def test_resolve_manifest_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "paper"
    folder.mkdir()
    folder_manifest = _write_manifest(folder / "sources.csv", [])
    explicit = _write_manifest(tmp_path / "explicit.csv", [])
    from_env = _write_manifest(tmp_path / "env.csv", [])
    monkeypatch.setenv("AIVONY_MANIFEST", str(from_env))

    assert resolve_manifest(folder, explicit) == explicit
    assert resolve_manifest(folder, None) == from_env

    monkeypatch.delenv("AIVONY_MANIFEST")
    assert resolve_manifest(folder, None) == folder_manifest

    folder_manifest.unlink()
    assert resolve_manifest(folder, None) is None


def test_ingest_prefers_explicit_manifest_over_env_and_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    _ = _write_manifest(paper_dir / "sources.csv", ["paper.pdf,Data documentation,,,"])
    from_env = _write_manifest(tmp_path / "env.csv", ["paper.pdf,Correction PDF,,,"])
    explicit = _write_manifest(tmp_path / "explicit.csv", ["paper.pdf,Author workbook,,,"])
    monkeypatch.setenv("AIVONY_MANIFEST", str(from_env))

    manifest = ingest_files(paper_dir, explicit)

    assert manifest.manifest_path == explicit
    records = _by_path(manifest)
    assert records["paper.pdf"].material_type == "Author workbook"
    assert records["paper.pdf"].label == "data"
    assert records["paper.pdf"].tier is EvidenceTier.AUTHOR_DATA


def test_ingest_uses_environment_manifest_when_no_explicit_one(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    _ = _write_manifest(paper_dir / "sources.csv", ["paper.pdf,Data documentation,,,"])
    from_env = _write_manifest(tmp_path / "env.csv", ["paper.pdf,Author workbook,,,"])
    monkeypatch.setenv("AIVONY_MANIFEST", str(from_env))

    manifest = ingest_files(paper_dir)

    assert manifest.manifest_path == from_env
    assert _by_path(manifest)["paper.pdf"].material_type == "Author workbook"


def test_ingest_uses_folder_manifest_when_environment_is_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    folder_manifest = _write_manifest(paper_dir / "sources.csv", ["paper.pdf,Author workbook,,,"])
    monkeypatch.delenv("AIVONY_MANIFEST", raising=False)

    manifest = ingest_files(paper_dir)

    assert manifest.manifest_path == folder_manifest
    assert _by_path(manifest)["paper.pdf"].material_type == "Author workbook"
    assert "sources.csv" not in _by_path(manifest)


def test_ingest_single_paper_folder() -> None:
    manifest = ingest_files(FIXTURE)

    assert len(manifest.papers) == 1
    paper = manifest.papers[0]
    assert paper.paper_id == "mini_paper"
    assert paper.path == FIXTURE.resolve()
    assert manifest.collection_root == FIXTURE.resolve()
    assert manifest.manifest_path is None

    records = _by_path(manifest)
    assert set(records) == {
        "paper.pdf",
        "README.md",
        "data/measurements.csv",
        "supplements/correction.pdf",
    }
    assert records["paper.pdf"].label == "paper"
    assert records["paper.pdf"].visible
    assert records["paper.pdf"].tier is EvidenceTier.PAPER_TABLE
    assert records["README.md"].label == "metadata"
    assert records["README.md"].visible
    assert records["README.md"].tier is EvidenceTier.NONE
    assert records["data/measurements.csv"].label == "data"
    assert records["data/measurements.csv"].tier is EvidenceTier.AUTHOR_DATA
    assert records["supplements/correction.pdf"].label == "correction"
    assert not records["supplements/correction.pdf"].visible


def test_ingest_collection_of_papers(tmp_path: Path) -> None:
    collection = tmp_path / "collection"
    _ = _copy_paper(collection / "paper_b")
    _ = _copy_paper(collection / "paper_a")
    (collection / "notes").mkdir()

    manifest = ingest_files(collection)

    assert manifest.collection_root == collection.resolve()
    assert [paper.paper_id for paper in manifest.papers] == ["paper_a", "paper_b"]
    for paper in manifest.papers:
        assert paper.path == (collection / paper.paper_id).resolve()
        assert {record.path for record in paper.files} == {
            "paper.pdf",
            "README.md",
            "data/measurements.csv",
            "supplements/correction.pdf",
        }


def test_ingest_maps_material_types(tmp_path: Path) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    manifest_path = _write_manifest(
        tmp_path / "sources.csv",
        [
            "paper.pdf,Article PDF,,,",
            "README.md,Data documentation,,,",
            "data/measurements.csv,Author workbook,,,",
            "supplements/correction.pdf,Correction PDF,,,",
        ],
    )

    manifest = ingest_files(paper_dir, manifest_path)
    records = _by_path(manifest)

    assert records["paper.pdf"].label == "paper"
    assert records["paper.pdf"].tier is EvidenceTier.PAPER_TABLE
    assert records["paper.pdf"].visible
    assert records["README.md"].label == "metadata"
    assert records["README.md"].tier is EvidenceTier.NONE
    assert records["README.md"].visible
    assert records["data/measurements.csv"].label == "data"
    assert records["data/measurements.csv"].tier is EvidenceTier.AUTHOR_DATA
    assert records["supplements/correction.pdf"].label == "correction"
    assert not records["supplements/correction.pdf"].visible
    assert records["supplements/correction.pdf"].reason == "prohibited_type"
    assert manifest.warnings == []


def test_unknown_material_type_falls_back_with_a_warning(tmp_path: Path) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    manifest_path = _write_manifest(tmp_path / "sources.csv", ["paper.pdf,Mystery PDF,,,"])

    manifest = ingest_files(paper_dir, manifest_path)
    record = _by_path(manifest)["paper.pdf"]

    assert record.material_type == "Mystery PDF"
    assert record.label == "paper"
    assert record.visible
    assert any("unknown material type 'Mystery PDF'" in warning for warning in manifest.warnings)


def test_hashes_are_computed_and_mismatches_are_reported(tmp_path: Path) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    expected = hashlib.sha256((paper_dir / "paper.pdf").read_bytes()).hexdigest()
    manifest_path = _write_manifest(
        tmp_path / "sources.csv",
        [
            f"paper.pdf,Article PDF,,,{expected}",
            f"README.md,Data documentation,,,{'0' * 64}",
        ],
    )

    manifest = ingest_files(paper_dir, manifest_path)
    records = _by_path(manifest)

    assert records["paper.pdf"].sha256 == expected
    assert all(len(record.sha256) == 64 for record in records.values())
    assert any("sha256 mismatch for README.md" in warning for warning in manifest.warnings)


def test_unknown_file_is_excluded_with_reason(tmp_path: Path) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    (paper_dir / "notes.bin").write_bytes(b"not a paper file")

    manifest = ingest_files(paper_dir)
    records = _by_path(manifest)

    assert not records["notes.bin"].visible
    assert records["notes.bin"].label == "unknown"
    assert records["notes.bin"].reason == "unrecognized_file"
    assert any("unrecognized file notes.bin" in warning for warning in manifest.warnings)


def test_load_manifest_reads_optional_columns(tmp_path: Path) -> None:
    manifest_path = tmp_path / "sources.csv"
    manifest_path.write_text(
        "file,material_type\npapers/one/paper.pdf,Article PDF\npapers/one/data/table.csv,\n",
        encoding="utf-8",
    )

    rows = load_manifest(manifest_path)

    assert rows == [
        ManifestRow(file="papers/one/paper.pdf", material_type="Article PDF"),
        ManifestRow(file="papers/one/data/table.csv"),
    ]


def test_load_manifest_requires_a_file_column(tmp_path: Path) -> None:
    manifest_path = tmp_path / "sources.csv"
    manifest_path.write_text("path,material_type\npaper.pdf,Article PDF\n", encoding="utf-8")

    with pytest.raises(ValueError, match="no 'file' column"):
        _ = load_manifest(manifest_path)


def test_ingest_skips_a_symlinked_file_without_hashing_the_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    paper_dir = _copy_paper(tmp_path / "mini")
    outside = tmp_path / "outside.csv"
    _ = outside.write_text("secret\n1\n", encoding="utf-8")
    link = paper_dir / "data" / "linked.csv"
    try:
        _ = link.symlink_to(outside)
    except OSError as error:
        pytest.skip(f"symlinks are not supported: {error}")

    hashed: list[Path] = []
    original = ingest_module._sha256  # pyright: ignore[reportPrivateUsage]

    def spy(path: Path) -> str:
        hashed.append(path)
        return original(path)

    monkeypatch.setattr(ingest_module, "_sha256", spy)

    manifest = ingest_files(paper_dir)

    assert "data/linked.csv" not in _by_path(manifest)
    assert any("symlink skipped: data/linked.csv" in warning for warning in manifest.warnings)
    assert link not in hashed
    assert outside not in hashed


def test_ingest_ignores_a_symlinked_paper_directory(tmp_path: Path) -> None:
    collection = tmp_path / "collection"
    _ = _copy_paper(collection / "real")
    outside = _copy_paper(tmp_path / "outside")
    try:
        _ = (collection / "linked").symlink_to(outside, target_is_directory=True)
    except OSError as error:
        pytest.skip(f"symlinks are not supported: {error}")

    manifest = ingest_files(collection)

    assert [paper.paper_id for paper in manifest.papers] == ["real"]


def test_ingest_returns_typed_paper_folders(tmp_path: Path) -> None:
    collection = tmp_path / "collection"
    _ = _copy_paper(collection / "one")

    manifest = ingest_files(collection)

    assert isinstance(manifest, FileManifest)
    paper = manifest.papers[0]
    assert isinstance(paper, PaperFolder)
    assert isinstance(paper.files[0], FileRecord)


def test_persist_visible_writes_only_visible_spans_and_quarantine_metadata(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "run.db")
    database.migrate()
    repository = Repository(database)
    manifest = ingest_files(FIXTURE)
    paper = manifest.papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)
    manifests = classify_pages(parsed)

    persist_visible(parsed, manifests, repository, "run-1")
    stored = repository.get_spans("run-1", paper.paper_id)
    try:
        assert [span.span_id for span in stored] == [
            span.span_id for span in manifests.visible_spans
        ]
        assert all(span.page != 3 for span in stored if span.file == "paper.pdf")

        page_three_spans = [span for span in parsed.spans if span.page == 3]
        assert page_three_spans
        for span in page_three_spans:
            assert repository.get_span(span.span_id) is None
            assert repository.is_quarantined(span_id=span.span_id)

        assert repository.is_quarantined(file="paper.pdf", page=3)
        assert repository.is_quarantined(file="supplements/correction.pdf")
        assert not repository.is_quarantined(file="paper.pdf", page=1)

        quality = repository.get_parse_quality("run-1", paper.paper_id)
        assert [page_quality.page for page_quality in quality] == [1, 2, 3]

        stored_text = "\n".join(span.text for span in stored)
        assert EMBEDDED_CANARY not in stored_text
        assert SEPARATE_CANARY not in stored_text

        rows = database.connect().execute("SELECT record_json FROM quarantine").fetchall()
        quarantine_json = "\n".join(str(row["record_json"]) for row in rows)
        assert EMBEDDED_CANARY not in quarantine_json
        assert SEPARATE_CANARY not in quarantine_json
        assert '"page": 3' in quarantine_json
        assert '"label": "correction"' in quarantine_json
    finally:
        database.close()


def test_persist_visible_never_stores_a_span_that_is_still_quarantined(
    tmp_path: Path,
) -> None:
    database = Database(tmp_path / "run.db")
    database.migrate()
    repository = Repository(database)
    manifest = ingest_files(FIXTURE)
    paper = manifest.papers[0]
    parsed = parse_folder(paper.files, paper.paper_id, paper.path)
    manifests = classify_pages(parsed)

    persist_visible(parsed, manifests, repository, "run-2")
    try:
        quarantined_span_ids = {
            record.span_id for record in manifests.quarantine if record.span_id is not None
        }
        stored_span_ids = {span.span_id for span in repository.get_spans("run-2", paper.paper_id)}
        assert quarantined_span_ids
        assert stored_span_ids.isdisjoint(quarantined_span_ids)
    finally:
        database.close()
