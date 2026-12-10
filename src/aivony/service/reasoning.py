"""Persist provider reasoning traces as bounded per-paper JSON artifacts.

The gateway captures the normalized reasoning of every call, but the run's
result must not depend on it: this recorder is a side channel around the
client. It delegates the completion unchanged, attributes the response to a
paper or to the run scope, and appends the trace to one artifact under
``<out_dir>/.reasoning``: per-paper files live under ``papers/`` and the run
summary in ``collection.json``. A resumable run keeps the calls already
written, and any filesystem failure is swallowed so an optional trace can
never fail a run.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from aivony.llm import LLMClient
from aivony.llm.reasoning import truncate_reasoning
from aivony.types import (
    MAX_REASONING_CHARS_PER_ARTIFACT,
    LLMRequest,
    LLMResponse,
    ProgressSink,
    ReasoningArtifact,
    ReasoningCall,
    ReasoningProgress,
    Role,
)

_REASONING_DIRNAME: Final[str] = ".reasoning"
_PAPERS_DIRNAME: Final[str] = "papers"
_COLLECTION_FILENAME: Final[str] = "collection.json"
# Paper identifiers that would alias the recorder's own directory or resolve
# outside ``papers/``. ``collection`` and ``reasoning`` are safe: they live
# under ``papers/`` and cannot collide with the run collection.
_UNSAFE_PAPER_SCOPES: Final[frozenset[str]] = frozenset({".", "..", _REASONING_DIRNAME})


class ReasoningRecorder:
    """Wrap a client and persist each response's reasoning next to the run.

    Attribution follows the request first and the current scope second:
    ``request.paper_id`` wins when set, otherwise the last ``begin_paper`` or
    ``begin_run_scope`` decides. The initial scope is run-level, so a call
    emitted before any scope switch lands in ``.reasoning/collection.json``.

    When an ``on_reasoning`` sink is configured, every recorded call is also
    reported live. The sink runs on the run's thread, so it must return
    quickly and must not block; a listener that raises is ignored.
    """

    def __init__(
        self,
        delegate: LLMClient,
        out_dir: Path,
        run_id: str,
        on_reasoning: ProgressSink | None = None,
    ) -> None:
        self._delegate: LLMClient = delegate
        self._out_dir: Path = Path(out_dir)
        self._run_id: str = run_id
        self._on_reasoning: ProgressSink | None = on_reasoning
        self._paper_id: str | None = None
        # Loaded lazily on the first write of a scope, so a resumed recorder
        # preserves what a previous process already wrote.
        self._artifacts: dict[str | None, ReasoningArtifact] = {}

    def begin_paper(self, paper_id: str) -> None:
        """Attribute calls without a paper identifier to ``paper_id``."""
        self._paper_id = paper_id

    def begin_run_scope(self) -> None:
        """Clear per-paper attribution before a run-level call such as the summary."""
        self._paper_id = None

    def complete(self, role: Role, request: LLMRequest) -> LLMResponse:
        """Delegate the call and record its reasoning without changing the response."""
        response = self._delegate.complete(role, request)
        try:
            self._record(request, response)
        except Exception:  # noqa: BLE001 - optional metadata must never break a run
            # Reasoning is a side channel: a serialization or filesystem problem
            # must leave the completion result and the run untouched.
            return response
        return response

    def _record(self, request: LLMRequest, response: LLMResponse) -> None:
        """Append one bounded reasoning trace to its scope's artifact.

        The service bounds every trace itself, so an injected or mocked client
        cannot bypass the per-call cap that the gateway also enforces. A paper
        scope that could escape its own file name is skipped without failing
        the run.
        """
        # Check the original text: truncating first would turn a huge
        # whitespace-only trace into a bounded, non-empty artifact.
        if not response.reasoning.strip():
            return
        reasoning, truncated = truncate_reasoning(response.reasoning)
        scope = request.paper_id if request.paper_id is not None else self._paper_id
        if scope is not None and not _is_safe_scope(scope):
            return
        artifact = self._artifacts.get(scope)
        if artifact is None:
            artifact = self._load(scope)
        call_id = response.call.call_id
        if any(call.call_id == call_id for call in artifact.calls):
            return
        if artifact.truncated:
            # The artifact is already at its cap; later calls are not written.
            return
        used = sum(len(call.reasoning) for call in artifact.calls)
        if used + len(reasoning) > MAX_REASONING_CHARS_PER_ARTIFACT:
            updated = artifact.model_copy(update={"truncated": True})
            self._write(scope, updated)
            self._artifacts[scope] = updated
            return
        call = ReasoningCall(
            call_id=call_id,
            role=response.call.role.value,
            provider_id=response.call.provider_id,
            model=response.provider_model_version or response.call.configured_model,
            created_at=response.call.created_at or datetime.now(UTC).isoformat(),
            reasoning=reasoning,
            reasoning_tokens=response.reasoning_tokens,
            truncated=truncated,
        )
        updated = artifact.model_copy(update={"calls": [*artifact.calls, call]})
        self._write(scope, updated)
        self._artifacts[scope] = updated
        self._emit(scope, call)

    def _emit(self, paper_id: str | None, call: ReasoningCall) -> None:
        """Report one recorded call without letting the listener affect the run."""
        if self._on_reasoning is None:
            return
        try:
            self._on_reasoning(ReasoningProgress(run_id=self._run_id, paper_id=paper_id, call=call))
        except Exception:  # noqa: BLE001 - a live listener must never break a run
            return

    def _load(self, scope: str | None) -> ReasoningArtifact:
        """Reuse the calls already on disk for this scope, or start fresh.

        A missing, unreadable, or invalid artifact is replaced instead of
        failing the call. The run and paper identifiers are always restamped
        so a foreign file cannot leak stale attribution into this run.
        """
        path = self._path(scope)
        try:
            stored = ReasoningArtifact.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ReasoningArtifact(run_id=self._run_id, paper_id=scope)
        return ReasoningArtifact(
            run_id=self._run_id,
            paper_id=scope,
            truncated=stored.truncated,
            calls=list(stored.calls),
        )

    def _path(self, scope: str | None) -> Path:
        """Return the artifact path for a paper scope or the run scope."""
        base = self._out_dir / _REASONING_DIRNAME
        if scope is None:
            return base / _COLLECTION_FILENAME
        return base / _PAPERS_DIRNAME / f"{scope}.json"

    def _write(self, scope: str | None, artifact: ReasoningArtifact) -> None:
        """Write the artifact atomically, ignoring every write failure."""
        path = self._path(scope)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(
                artifact.model_dump(mode="json"),
                indent=2,
                ensure_ascii=False,
            )
            descriptor, temporary = tempfile.mkstemp(
                dir=path.parent,
                prefix=f".{path.name}.",
                suffix=".tmp",
                text=True,
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
                    _ = handle.write(payload + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            except BaseException:
                _discard(Path(temporary))
                raise
        except OSError:
            # An optional artifact must not change the run's outcome, errors,
            # cost, or exit code. The next call rewrites the full artifact.
            return


def _is_safe_scope(scope: str) -> bool:
    """Return whether a paper identifier can name one file under ``papers/``."""
    if not scope or "/" in scope or "\\" in scope:
        return False
    return scope not in _UNSAFE_PAPER_SCOPES


def _discard(path: Path) -> None:
    """Remove a temporary file without masking the original failure."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
