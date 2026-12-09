"""Debug log for a review run: an append-only JSONL stream and a JSON snapshot.

The log is local and optional. ``debug.jsonl`` records one event per line so a
machine can stream it while the run is in progress; ``debug.json`` is written
once when the run closes and holds the same events indented for reading.
Callers pass sanitized payloads: no prompts and no API keys are written here.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


class DebugLog:
    """Append JSONL events and write a readable JSON snapshot on close."""

    def __init__(self, path: Path) -> None:
        self._path: Path = path
        self._json_path: Path = path.with_suffix(".json")
        self._events: list[dict[str, Any]] = []
        path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        """Return the JSONL log file path."""
        return self._path

    @property
    def json_path(self) -> Path:
        """Return the indented JSON snapshot path."""
        return self._json_path

    def write(self, event: str, paper_id: str | None, payload: dict[str, Any]) -> None:
        """Append one event and flush it to disk."""
        record = {
            "ts": datetime.now(UTC).isoformat(),
            "event": event,
            "paper_id": paper_id,
            "data": payload,
        }
        self._events.append(record)
        with self._path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str))
            handle.write("\n")
            handle.flush()

    def close(self) -> None:
        """Write ``debug.json`` with every event kept in memory."""
        payload = json.dumps(
            {"events": self._events},
            indent=4,
            ensure_ascii=False,
            default=str,
        )
        self._json_path.write_text(payload + "\n", encoding="utf-8", newline="\n")


__all__ = ["DebugLog"]
