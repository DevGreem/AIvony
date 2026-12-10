"""Cooperative cancellation: token checks, partial results, and clean stops."""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from pathlib import Path

from aivony.llm import LLMClient, LLMRequest, LLMResponse
from aivony.service import ReviewService
from aivony.types import AppConfig, CancelToken, PaperStatus, Role

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"


class _CountingLLM:
    """Record every completion before delegating to the fixture client."""

    def __init__(self, delegate: LLMClient) -> None:
        self._delegate: LLMClient = delegate
        self.calls: list[tuple[Role, LLMRequest]] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Record the call, then delegate."""
        self.calls.append((role, request))
        return self._delegate.complete(role, request)


class _CancelAfterFirstCall:
    """Delegate each call and trip the token once the first one returns."""

    def __init__(self, delegate: LLMClient, token: threading.Event) -> None:
        self._delegate: LLMClient = delegate
        self._token: threading.Event = token
        self.calls: list[tuple[Role, LLMRequest]] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Finish the call, record it, and cancel before the next one."""
        response = self._delegate.complete(role, request)
        self.calls.append((role, request))
        if len(self.calls) == 1:
            self._token.set()
        return response


class _CancelAfterLastCall:
    """Delegate every call and trip the token once the last one returns."""

    def __init__(self, delegate: LLMClient, token: threading.Event, last_call: int) -> None:
        self._delegate: LLMClient = delegate
        self._token: threading.Event = token
        self._last_call: int = last_call
        self.calls: list[tuple[Role, LLMRequest]] = []

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Finish the call, record it, and cancel when it was the last one."""
        response = self._delegate.complete(role, request)
        self.calls.append((role, request))
        if len(self.calls) == self._last_call:
            self._token.set()
        return response


def _config(tmp_path: Path) -> AppConfig:
    """A configuration with a temporary data root and no providers needed."""
    return AppConfig(data_root=str(tmp_path / "data"))


def _collection(tmp_path: Path, *names: str) -> Path:
    """Copy the fixture into a multi-paper collection."""
    collection = tmp_path / "collection"
    for name in names:
        _ = shutil.copytree(_FIXTURE, collection / name)
    return collection


def _event_count(db_path: Path, kind: str) -> int:
    """Count events of one kind in a run database."""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT COUNT(*) FROM events WHERE kind = ?",
            (kind,),
        ).fetchone()
        assert row is not None
        return int(row[0])
    finally:
        connection.close()


def _run_row_status(db_path: Path) -> str:
    """Read the status recorded for the run row."""
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute("SELECT status FROM runs LIMIT 1").fetchone()
        assert row is not None
        return str(row[0])
    finally:
        connection.close()


def test_cancel_before_start_makes_no_model_call(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "one", "two")
    out = tmp_path / "run"
    token = threading.Event()
    token.set()
    llm = _CountingLLM(fixture_llm)

    result = ReviewService(_config(tmp_path), out=out, llm=llm).start(
        collection,
        cancel=token,
    )

    assert llm.calls == []
    assert result.exit_code == 3
    assert result.stop_reason == "stopped_by_user"
    assert [paper.paper_id for paper in result.papers] == ["one", "two"]
    assert {paper.status for paper in result.papers} == {"not_reviewed"}
    assert not (out / ".aivony.lock").exists()
    db_path = tmp_path / "data" / "runs" / "run" / "run.sqlite"
    assert _event_count(db_path, "run_cancelled") == 1
    assert _event_count(db_path, "run_stopped") == 1
    assert any("stopped_by_user" in error for error in result.errors)


def test_cancel_after_the_first_call_stops_before_the_next(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    collection = _collection(tmp_path, "one", "two")
    out = tmp_path / "run"
    token = threading.Event()
    llm = _CancelAfterFirstCall(fixture_llm, token)

    result = ReviewService(_config(tmp_path), out=out, llm=llm).start(
        collection,
        cancel=token,
    )

    # The in-flight call finished and was recorded; the next one never started.
    assert token.is_set()
    assert len(llm.calls) == 1
    assert llm.calls[0][1].paper_id == "one"
    assert result.exit_code == 3
    assert result.stop_reason == "stopped_by_user"
    assert [paper.status for paper in result.papers] == ["not_reviewed", "not_reviewed"]
    assert not (out / "one" / "dossier.json").exists()
    assert not (out / "two" / "dossier.json").exists()
    assert "one: stopped_by_user" in result.errors


def test_cancel_after_the_last_call_still_marks_the_run_stopped(
    tmp_path: Path,
    fixture_llm: LLMClient,
) -> None:
    """The token trips on the last call: every paper publishes but the run stops."""
    out = tmp_path / "run"
    token = threading.Event()
    llm = _CancelAfterLastCall(fixture_llm, token, last_call=3)

    result = ReviewService(_config(tmp_path), out=out, llm=llm).start(
        _FIXTURE,
        cancel=token,
    )

    # The three fixture calls ran; the summary fell back to its deterministic
    # record instead of calling the model after the stop.
    assert token.is_set()
    assert [role for role, _ in llm.calls] == [Role.EXTRACTOR, Role.CLASSIFIER, Role.REVIEWER]
    assert result.stop_reason == "stopped_by_user"
    assert result.exit_code == 3
    assert [paper.status for paper in result.papers] == [PaperStatus.OK.value]
    assert Path(result.papers[0].dossier_paths["json"]).is_file()
    assert "collection_summary" in result.artifacts
    assert Path(result.artifacts["collection_summary"]).is_file()
    stopped_errors = [error for error in result.errors if error.startswith("run stopped:")]
    assert stopped_errors == ["run stopped: stopped_by_user: the user stopped the run"]

    db_path = tmp_path / "data" / "runs" / "run" / "run.sqlite"
    assert _run_row_status(db_path) == "partial"
    assert _event_count(db_path, "run_stopped") == 1
    assert _event_count(db_path, "run_cancelled") == 1
    run_log = json.loads(Path(result.artifacts["run_log"]).read_text(encoding="utf-8"))
    assert run_log["status"] == "partial"


def test_cancel_none_keeps_the_mock_run_published(tmp_path: Path) -> None:
    out = tmp_path / "run"

    result = ReviewService(_config(tmp_path), mock=True, out=out).start(
        _FIXTURE,
        cancel=None,
    )

    assert result.exit_code == 0
    assert result.stop_reason is None
    assert len(result.papers) == 1
    assert result.papers[0].status == PaperStatus.OK.value
    assert Path(result.papers[0].dossier_paths["json"]).is_file()
    assert set(result.artifacts) == {"index", "collection_summary", "run_log"}
    assert not (out / ".aivony.lock").exists()


def test_threading_event_satisfies_cancel_token() -> None:
    event = threading.Event()
    token: CancelToken = event

    assert token.is_set() is False
    event.set()
    assert token.is_set() is True
