"""Quarantine release controls, manifest versions, and the armed guard."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Final

import httpx
import pypdfium2 as pdfium  # pyright: ignore[reportMissingTypeStubs]
import pytest
from reportlab.pdfgen import canvas  # pyright: ignore[reportMissingTypeStubs]
from test_end_to_end import PromptAwareLLM
from typer.testing import CliRunner

import aivony.cli.main as main_module
from aivony.classify import classify_pages
from aivony.cli.main import app
from aivony.llm import LLMClient, LLMError, LLMRequest, LLMResponse
from aivony.llm.gateway import (
    OpenAICompatibleClient,
    _contains_quarantined_text,  # pyright: ignore[reportPrivateUsage]
)
from aivony.parse import PageText, ParsedDocument, text_hash
from aivony.service import PreflightError, ReleaseHeldService, ReleaseResult, ReviewService
from aivony.service.review_service import _quarantine_texts  # pyright: ignore[reportPrivateUsage]
from aivony.types import (
    AppConfig,
    FileRecord,
    LLMCall,
    LLMMessage,
    LocatorKind,
    ProviderConfig,
    Role,
    RoleConfig,
    Span,
)

REPO_ROOT: Final[Path] = Path(__file__).resolve().parents[1]
FIXTURE: Final[Path] = REPO_ROOT / "examples" / "mini_paper"
HELD_PAGE_LINES: Final[tuple[str, ...]] = (
    "Corrections",
    "The following correction is ambiguous.",
)
HELD_SPAN_LINES: Final[tuple[str, ...]] = (
    "Abstract",
    "Corrections",
    "The following correction is ambiguous.",
)
EMBEDDED_CANARY: Final[str] = "CORRECTION-CANARY-BODY-9f3a"


def _write_pdf(path: Path, lines: tuple[str, ...]) -> None:
    """Write a one-page PDF with deterministic text."""
    document = canvas.Canvas(str(path))
    text = document.beginText(72, 720)
    for line in lines:
        text.textLine(line)
    document.drawText(text)
    document.showPage()
    document.save()


def _append_pdf_page(source: Path, destination: Path, lines: tuple[str, ...]) -> None:
    """Copy ``source`` and append one crafted page at the end."""
    extra_path = destination.with_name(f".extra-{destination.name}")
    _write_pdf(extra_path, lines)
    document = pdfium.PdfDocument(str(source))
    merged = pdfium.PdfDocument.new()
    extra = pdfium.PdfDocument(str(extra_path))
    try:
        merged.import_pages(  # pyright: ignore[reportUnknownMemberType]
            document,
            pages=list(range(len(document))),
        )
        merged.import_pages(extra, pages=[0])  # pyright: ignore[reportUnknownMemberType]
        merged.save(str(destination))  # pyright: ignore[reportUnknownMemberType]
    finally:
        extra.close()
        merged.close()
        document.close()


def _replace_last_pdf_page(source: Path, destination: Path, lines: tuple[str, ...]) -> None:
    """Copy ``source`` and replace its last page with crafted text."""
    extra_path = destination.with_name(f".extra-{destination.name}")
    _write_pdf(extra_path, lines)
    document = pdfium.PdfDocument(str(source))
    merged = pdfium.PdfDocument.new()
    extra = pdfium.PdfDocument(str(extra_path))
    try:
        merged.import_pages(  # pyright: ignore[reportUnknownMemberType]
            document,
            pages=list(range(len(document) - 1)),
        )
        merged.import_pages(extra, pages=[0])  # pyright: ignore[reportUnknownMemberType]
        merged.save(str(destination))  # pyright: ignore[reportUnknownMemberType]
    finally:
        extra.close()
        merged.close()
        document.close()


def _held_collection(
    tmp_path: Path,
    *,
    lines: tuple[str, ...],
    papers: tuple[str, ...] = ("paper-a",),
    held_papers: tuple[str, ...] | None = None,
) -> Path:
    """Build a collection whose selected papers end with one held page."""
    collection = tmp_path / "collection"
    for name in papers:
        folder = collection / name
        folder.parent.mkdir(parents=True, exist_ok=True)
        for path in FIXTURE.rglob("*"):
            if not path.is_file():
                continue
            target = folder / path.relative_to(FIXTURE)
            target.parent.mkdir(parents=True, exist_ok=True)
            _ = target.write_bytes(path.read_bytes())
        if held_papers is not None and name not in held_papers:
            continue
        merged = tmp_path / f".merged-{name}.pdf"
        _append_pdf_page(folder / "paper.pdf", merged, lines)
        _ = (folder / "paper.pdf").write_bytes(merged.read_bytes())
    return collection


def _run_collection(
    tmp_path: Path,
    collection: Path,
) -> tuple[AppConfig, Path, PromptAwareLLM]:
    """Run the real service over a crafted collection with the adaptive client."""
    config = AppConfig(data_root=str(tmp_path / "data"))
    client = PromptAwareLLM()
    out = tmp_path / "run"
    result = ReviewService(config, out=out, llm=client).start(collection)
    assert result.exit_code == 0, result.errors
    return config, out, client


def _db_rows(
    config: AppConfig,
    out: Path,
    query: str,
    parameters: tuple[object, ...] = (),
) -> list[sqlite3.Row]:
    """Run one read-only query against the run database."""
    database = config.data_root
    assert database is not None
    path = Path(database) / "runs" / out.name / "run.sqlite"
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(query, parameters).fetchall()
        connection.commit()
        return rows
    finally:
        connection.close()


def _manifest_rows(config: AppConfig, out: Path, paper_id: str) -> list[sqlite3.Row]:
    """Return every manifest version row for one paper, oldest first."""
    return _db_rows(
        config,
        out,
        """
        SELECT version, hash, visible_json, held_json, reason, actor, active
        FROM manifest_versions WHERE paper_id = ? ORDER BY version
        """,
        (paper_id,),
    )


def _active_held(config: AppConfig, out: Path, paper_id: str) -> dict[str, Any]:
    """Return the first held record of the active manifest version."""
    rows = _manifest_rows(config, out, paper_id)
    active = [row for row in rows if int(row["active"]) == 1]
    assert len(active) == 1
    held: list[dict[str, Any]] = json.loads(str(active[0]["held_json"]))
    assert held
    return held[0]


def _events(config: AppConfig, out: Path, kind: str) -> list[dict[str, Any]]:
    """Return the decoded payloads of one event kind."""
    rows = _db_rows(
        config,
        out,
        "SELECT record_json FROM events WHERE kind = ? ORDER BY seq",
        (kind,),
    )
    return [json.loads(str(row["record_json"])) for row in rows]


def _dossier_hash(path: Path) -> str:
    """Return the sha256 of a published dossier file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_initial_manifest_version_matches_the_visible_event(
    tmp_path: Path,
    mini_paper_dir: Path,
) -> None:
    config, out, _client = _run_collection(tmp_path, mini_paper_dir)

    rows = _manifest_rows(config, out, "mini_paper")
    assert len(rows) == 1
    assert int(rows[0]["version"]) == 1
    assert int(rows[0]["active"]) == 1
    events = _events(config, out, "visible_manifest")
    assert [event["visible_hash"] for event in events] == [str(rows[0]["hash"])]
    visible: dict[str, list[str]] = json.loads(str(rows[0]["visible_json"]))
    assert "paper.pdf" in visible["files"]
    assert visible["spans"]
    assert "paper.pdf:3" not in visible["pages"]
    assert json.loads(str(rows[0]["held_json"])) == []


def test_release_held_page_creates_a_version_and_only_rereviews_that_paper(
    tmp_path: Path,
) -> None:
    collection = _held_collection(
        tmp_path,
        lines=HELD_PAGE_LINES,
        papers=("paper-a", "paper-b"),
        held_papers=("paper-a",),
    )
    config, out, client = _run_collection(tmp_path, collection)
    paper_a = out / "paper-a" / "dossier.json"
    paper_b = out / "paper-b" / "dossier.json"
    hash_a = _dossier_hash(paper_a)
    hash_b = _dossier_hash(paper_b)
    held = _active_held(config, out, "paper-a")
    assert held["held_id"] == "H1"
    assert held["span_id"] is None
    old_hash = str(_manifest_rows(config, out, "paper-a")[0]["hash"])

    result = ReleaseHeldService(config, llm=client).release(
        out,
        held=str(held["held_id"]),
        actor="tester",
        reason="checked the ambiguous header manually",
    )

    assert result.exit_code == 0
    assert result.decision == "released"
    assert result.paper_id == "paper-a"
    assert result.version == 2
    assert result.old_manifest_hash == old_hash
    assert result.new_manifest_hash != old_hash
    assert result.prior_dossier_hash == hash_a
    assert result.dossier_paths["json"] == str(paper_a)
    assert _dossier_hash(paper_a) != hash_a
    assert _dossier_hash(paper_b) == hash_b

    rows_a = _manifest_rows(config, out, "paper-a")
    assert [(int(row["version"]), int(row["active"])) for row in rows_a] == [(1, 0), (2, 1)]
    assert str(rows_a[0]["hash"]) == old_hash
    active_visible: dict[str, list[str]] = json.loads(str(rows_a[1]["visible_json"]))
    assert "paper.pdf:4" in active_visible["pages"]
    assert json.loads(str(rows_a[1]["held_json"])) == []
    rows_b = _manifest_rows(config, out, "paper-b")
    assert [(int(row["version"]), int(row["active"])) for row in rows_b] == [(1, 1)]

    completed = _events(config, out, "release_completed")
    assert len(completed) == 1
    assert completed[0]["old_manifest_hash"] == old_hash
    assert completed[0]["new_manifest_hash"] == result.new_manifest_hash
    assert completed[0]["decision"] == "released"
    assert EMBEDDED_CANARY not in json.dumps(completed[0])
    released = json.loads(paper_a.read_text(encoding="utf-8"))["metadata"]["release"]
    assert released["old_manifest_hash"] == old_hash
    assert released["new_manifest_hash"] == result.new_manifest_hash


def test_release_held_span_adds_the_span_to_the_visible_manifest(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_SPAN_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    held = _active_held(config, out, "paper-a")
    span_id = held["span_id"]
    assert isinstance(span_id, str)

    result = ReleaseHeldService(config, llm=client).release(out, span=span_id)

    assert result.exit_code == 0
    assert result.decision == "released"
    assert result.span_id == span_id
    active = next(row for row in _manifest_rows(config, out, "paper-a") if int(row["active"]) == 1)
    visible: dict[str, list[str]] = json.loads(str(active["visible_json"]))
    assert span_id in visible["spans"]
    assert json.loads(str(active["held_json"])) == []


def test_release_held_id_of_a_span_releases_only_the_span(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_SPAN_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    held = _active_held(config, out, "paper-a")
    span_id = held["span_id"]
    assert held["held_id"] == "H1"
    assert isinstance(span_id, str)

    # Addressing the record by its held ID must still release the span, not
    # the page that contains it.
    result = ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert result.exit_code == 0, result.reason
    assert result.decision == "released"
    assert result.held_id == "H1"
    assert result.span_id == span_id
    active = next(row for row in _manifest_rows(config, out, "paper-a") if int(row["active"]) == 1)
    visible: dict[str, list[str]] = json.loads(str(active["visible_json"]))
    assert span_id in visible["spans"]
    still_held: list[dict[str, Any]] = json.loads(str(active["held_json"]))
    assert all(record.get("held_id") != "H1" for record in still_held)
    released = json.loads((out / "paper-a" / "dossier.json").read_text(encoding="utf-8"))[
        "metadata"
    ]["release"]
    assert released["span_id"] == span_id
    assert released["held_id"] == "H1"


def test_release_without_a_recorded_input_root_is_rejected(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    _db_rows(config, out, "DELETE FROM events WHERE kind = 'run_started'")

    with pytest.raises(PreflightError) as excinfo:
        ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert excinfo.value.exit_code == 2
    assert "does not record its input folder" in str(excinfo.value)
    assert "start a new review" in excinfo.value.fix


def test_release_ambiguous_id_across_papers_is_rejected(tmp_path: Path) -> None:
    collection = _held_collection(
        tmp_path,
        lines=HELD_PAGE_LINES,
        papers=("paper-a", "paper-b"),
    )
    config, out, client = _run_collection(tmp_path, collection)

    with pytest.raises(PreflightError) as excinfo:
        ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert excinfo.value.exit_code == 2
    assert "ambiguous across papers" in str(excinfo.value)
    assert all(
        [int(row["version"]) for row in _manifest_rows(config, out, paper)] == [1]
        for paper in ("paper-a", "paper-b")
    )


def test_release_missing_source_is_refused(tmp_path: Path) -> None:
    collection = _held_collection(
        tmp_path,
        lines=HELD_PAGE_LINES,
        papers=("paper-a", "paper-b"),
        held_papers=("paper-a",),
    )
    config, out, client = _run_collection(tmp_path, collection)
    dossier = out / "paper-a" / "dossier.json"
    before = _dossier_hash(dossier)
    shutil.move(str(collection / "paper-a"), str(tmp_path / "moved-paper"))

    result = ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert result.exit_code == 2
    assert result.decision == "refused"
    assert _dossier_hash(dossier) == before
    assert [int(row["version"]) for row in _manifest_rows(config, out, "paper-a")] == [1]
    assert _events(config, out, "release_refused")[-1]["detail"] == "source_missing"


def test_release_legacy_run_without_versions_is_rejected(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    _db_rows(config, out, "DELETE FROM manifest_versions")

    with pytest.raises(PreflightError) as excinfo:
        ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert excinfo.value.exit_code == 2
    assert "manifest versions" in str(excinfo.value)
    assert "review the collection again" in excinfo.value.fix


def test_release_fails_cleanly_when_another_writer_holds_the_lock(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    _ = (out / ".aivony.lock").write_text('{"pid": 1}\n', encoding="utf-8")

    with pytest.raises(PreflightError) as excinfo:
        ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert excinfo.value.exit_code == 2
    assert "already locked" in str(excinfo.value)
    assert "another writer" in excinfo.value.cause


def test_release_unknown_held_changes_nothing(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    dossier = out / "paper-a" / "dossier.json"
    before = _dossier_hash(dossier)

    result = ReleaseHeldService(config, llm=client).release(out, held="H99")

    assert result.exit_code == 2
    assert result.decision == "refused"
    assert result.reason == "unknown_held"
    assert _dossier_hash(dossier) == before
    assert [int(row["version"]) for row in _manifest_rows(config, out, "paper-a")] == [1]
    refused = _events(config, out, "release_refused")
    assert len(refused) == 1
    assert refused[0]["detail"] == "unknown_held"


def test_release_prohibited_source_is_refused(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    dossier = out / "paper-a" / "dossier.json"
    before = _dossier_hash(dossier)
    paper = collection / "paper-a" / "paper.pdf"
    changed = tmp_path / "changed.pdf"
    _replace_last_pdf_page(paper, changed, ("Correction to: Synthetic Cohort Study", "Body"))
    _ = paper.write_bytes(changed.read_bytes())

    result = ReleaseHeldService(config, llm=client).release(out, held="H1")

    assert result.exit_code == 2
    assert result.decision == "refused"
    assert _dossier_hash(dossier) == before
    assert [int(row["version"]) for row in _manifest_rows(config, out, "paper-a")] == [1]
    refused = _events(config, out, "release_refused")
    assert refused[-1]["detail"] == "prohibited:correction"


class _FailingReleaseClient:
    """Fail every re-review call without touching the network."""

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        del role, request
        raise LLMError("model_unavailable", "simulated provider failure")


def test_failed_rereview_keeps_the_dossier_and_active_version(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, _client = _run_collection(tmp_path, collection)
    dossier = out / "paper-a" / "dossier.json"
    before = _dossier_hash(dossier)

    result = ReleaseHeldService(
        config,
        llm=_FailingReleaseClient(),
    ).release(out, held="H1")

    assert result.exit_code == 3
    assert result.decision == "failed"
    assert _dossier_hash(dossier) == before
    rows = _manifest_rows(config, out, "paper-a")
    assert [(int(row["version"]), int(row["active"])) for row in rows] == [(1, 1)]
    failed = _events(config, out, "release_failed")
    assert len(failed) == 1
    assert "model_unavailable" in str(failed[0]["detail"])


class _InvalidReleaseClient:
    """Delegate but return a reviewer recommendation the linter rejects."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        response = self._delegate.complete(role, request)
        if role is not Role.REVIEWER:
            return response
        payload: dict[str, Any] | None = copy.deepcopy(response.data)
        if payload is not None:
            recommendation = payload.get("recommendation")
            if isinstance(recommendation, dict):
                recommendation["decision"] = "Minor revision"
        return response.model_copy(
            update={"data": payload, "text": json.dumps(payload, sort_keys=True)}
        )


def test_validation_failure_keeps_the_dossier_and_exits_four(tmp_path: Path) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    dossier = out / "paper-a" / "dossier.json"
    before = _dossier_hash(dossier)

    result = ReleaseHeldService(
        config,
        llm=_InvalidReleaseClient(client),
    ).release(out, held="H1")

    assert result.exit_code == 4
    assert result.decision == "failed"
    assert _dossier_hash(dossier) == before
    assert [int(row["version"]) for row in _manifest_rows(config, out, "paper-a")] == [1]
    assert _events(config, out, "release_failed")[-1]["detail"] == "validation_failed"


def test_short_quarantined_cells_are_not_registered_with_the_guard() -> None:
    file = "paper.pdf"
    longer_body = "QUARANTINE-LONG-CELL-" + "x" * 80
    page_text = "Correction to: Synthetic Cohort Study\n" + "Synthetic filler sentence. " * 10
    page_span = Span(
        span_id="S1",
        file=file,
        kind=LocatorKind.PAGE_SPAN,
        page=1,
        char_start=0,
        char_end=len(page_text),
        text=page_text,
        text_hash=text_hash(page_text),
    )
    short_cell = Span(
        span_id="S2",
        file=file,
        kind=LocatorKind.TABLE_CELL,
        page=1,
        text="0",
        text_hash=text_hash("0"),
        table_id="T1",
        row=1,
        col=1,
    )
    long_cell = Span(
        span_id="S3",
        file=file,
        kind=LocatorKind.TABLE_CELL,
        page=1,
        text=longer_body,
        text_hash=text_hash(longer_body),
        table_id="T1",
        row=2,
        col=1,
    )
    parsed = ParsedDocument(
        paper_id="crafted",
        files=[FileRecord(path=file, name=file, sha256="0" * 64)],
        pages=[PageText(page=1, text=page_text)],
        tables=[],
        figures=[],
        spans=[page_span, short_cell, long_cell],
        parse_quality=[],
        data_documents=[],
        text_docs=[],
        warnings=[],
    )
    manifests = classify_pages(parsed)
    assert any(record.page == 1 and record.label == "correction" for record in manifests.quarantine)

    texts = _quarantine_texts(parsed, manifests)

    assert "0" not in texts
    assert longer_body in texts


def test_guard_ignores_the_page_span_that_carries_a_prohibited_body() -> None:
    file = "paper.pdf"
    body = "Replication of genome-wide association studies in type 2 diabetes: synthetic cohort."
    filler = "Synthetic filler sentence. " * 30
    other_text = "Discussion\nThe synthetic cohort was small."
    page_text = f"Results\n{filler}\n{body}\n{other_text}\n"
    page_span = Span(
        span_id="S1",
        file=file,
        kind=LocatorKind.PAGE_SPAN,
        page=1,
        char_start=0,
        char_end=len(page_text),
        text=page_text,
        text_hash=text_hash(page_text),
    )
    prohibited_span = Span(
        span_id="S2",
        file=file,
        kind=LocatorKind.SECTION_SPAN,
        page=1,
        char_start=page_text.index(body),
        char_end=page_text.index(body) + len(body),
        text=body,
        text_hash=text_hash(body),
        section="Results",
    )
    other_span = Span(
        span_id="S3",
        file=file,
        kind=LocatorKind.SECTION_SPAN,
        page=1,
        text=other_text,
        text_hash=text_hash(other_text),
        section="Discussion",
    )
    parsed = ParsedDocument(
        paper_id="crafted",
        files=[FileRecord(path=file, name=file, sha256="0" * 64)],
        pages=[PageText(page=1, text=page_text)],
        tables=[],
        figures=[],
        spans=[page_span, prohibited_span, other_span],
        parse_quality=[],
        data_documents=[],
        text_docs=[],
        warnings=[],
    )
    manifests = classify_pages(parsed)

    visible_text = "\n".join(span.text for span in manifests.visible_spans)
    assert visible_text == other_text
    texts = _quarantine_texts(parsed, manifests)
    assert body in texts

    request = LLMRequest(
        messages=[LLMMessage(role="user", content=visible_text)],
        quarantine_texts=texts,
    )

    assert not _contains_quarantined_text(request)


def test_guard_rejects_a_registered_quarantine_body_before_the_network(
    tmp_path: Path,
    mini_paper_dir: Path,
) -> None:
    _config, _out, client = _run_collection(tmp_path, mini_paper_dir)
    texts = [text for request in client.requests for text in request.quarantine_texts]
    assert texts
    assert any(EMBEDDED_CANARY in text for text in texts)

    network_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        return httpx.Response(200, json={"choices": []})

    gateway_config = AppConfig(
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env="AIVONY_QUARANTINE_TEST_KEY",
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )
    leak = next(text for text in texts if EMBEDDED_CANARY in text)
    request = LLMRequest(
        messages=[LLMMessage(role="user", content=f"leaked body: {leak}")],
        quarantine_texts=texts,
    )
    calls: list[LLMCall] = []
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        gateway = OpenAICompatibleClient(
            gateway_config,
            call_sink=calls.append,
            http_client=http_client,
        )
        with pytest.raises(LLMError) as excinfo:
            gateway.complete(Role.REVIEWER, request)

    assert excinfo.value.failure_class == "quarantined_text"
    assert network_calls == 0
    assert leak not in str(excinfo.value)
    assert calls[0].error_class == "quarantined_text"
    assert leak not in json.dumps(calls[0].model_dump(mode="json"))


def test_guard_allows_a_request_without_a_registered_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_QUARANTINE_TEST_KEY", "sk-test")
    network_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal network_calls
        network_calls += 1
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "stub-model",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "{}"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            },
        )

    gateway_config = AppConfig(
        providers=[
            ProviderConfig(
                id="stub",
                base_url="https://stub.example/v1",
                api_key_env="AIVONY_QUARANTINE_TEST_KEY",
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="stub", model="stub-model")},
    )
    request = LLMRequest(
        messages=[LLMMessage(role="user", content="visible text only")],
        quarantine_texts=["a quarantined body that is absent"],
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        gateway = OpenAICompatibleClient(gateway_config, http_client=http_client)
        response = gateway.complete(Role.REVIEWER, request)

    assert network_calls == 1
    assert response.text == "{}"


def _write_cli_config(tmp_path: Path) -> Path:
    """Write a provider-free configuration sharing the run's data root."""
    path = tmp_path / "config.toml"
    _ = path.write_text(
        f'data_root = "{(tmp_path / "data").as_posix()}"\n'
        f'out_root = "{(tmp_path / "out").as_posix()}"\n',
        encoding="utf-8",
    )
    return path


def test_release_held_cli_text_and_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    collection = _held_collection(tmp_path, lines=HELD_PAGE_LINES)
    config, out, client = _run_collection(tmp_path, collection)
    _ = config
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_cli_config(tmp_path)))

    def factory(config: AppConfig, debug: bool = False) -> ReleaseHeldService:
        return ReleaseHeldService(config, llm=client, debug=debug)

    monkeypatch.setattr(main_module, "ReleaseHeldService", factory)
    runner = CliRunner()

    text_result = runner.invoke(
        app,
        [
            "release-held",
            "--run",
            str(out),
            "--held",
            "H1",
            "--actor",
            "tester",
            "--reason",
            "manual review",
        ],
    )

    assert text_result.exit_code == 0, text_result.output
    assert "decision: released" in text_result.stdout
    dossier = out / "paper-a" / "dossier.json"
    assert f"dossier: {dossier}" in text_result.stdout

    json_result = runner.invoke(
        app,
        ["release-held", "--run", str(out), "--held", "H1", "--json"],
    )

    assert json_result.exit_code == 2
    payload: dict[str, Any] = json.loads(json_result.stdout)
    assert payload["decision"] == "refused"
    assert payload["reason"] == "unknown_held"
    assert payload["exit_code"] == 2


class _FakeReleaseService:
    """Return one prepared release result without touching a run."""

    def __init__(self, result: ReleaseResult) -> None:
        self._result: ReleaseResult = result

    def release(
        self,
        run: str | Path,
        *,
        held: str | None = None,
        span: str | None = None,
        actor: str | None = None,
        reason: str | None = None,
    ) -> ReleaseResult:
        del run, held, span, actor, reason
        return self._result


@pytest.mark.parametrize(
    ("exit_code", "reason"), [(3, "model_unavailable"), (4, "validation_failed")]
)
def test_release_held_cli_maps_review_and_validation_exit_codes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    reason: str,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(_write_cli_config(tmp_path)))
    prepared = ReleaseResult(
        run_id="run",
        out_dir=str(tmp_path / "out" / "run"),
        paper_id="paper-a",
        held_id="H1",
        span_id=None,
        decision="failed",
        old_manifest_hash="a" * 64,
        new_manifest_hash="b" * 64,
        version=None,
        prior_dossier_hash="c" * 64,
        reason=reason,
        exit_code=exit_code,
    )

    def factory(config: AppConfig, debug: bool = False) -> _FakeReleaseService:
        del config, debug
        return _FakeReleaseService(prepared)

    monkeypatch.setattr(main_module, "ReleaseHeldService", factory)
    result = CliRunner().invoke(
        app,
        ["release-held", "--run", str(tmp_path / "out" / "run"), "--held", "H1", "--json"],
    )

    assert result.exit_code == exit_code
    payload: dict[str, Any] = json.loads(result.stdout)
    assert payload["decision"] == "failed"
    assert payload["exit_code"] == exit_code
