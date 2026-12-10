"""Content-addressed response cache for the real gateway client.

One JSON file per request identity under ``<data_root>/cache/responses/``. The
key covers the provider, configured model, prompt hash, schema version, and
temperature, so a prompt or policy change invalidates old entries without a
manual purge. Files never contain the prompt, messages, or provider keys.

Reads are defensive: a missing, truncated, or malformed entry is a miss and is
removed so the next successful call replaces it. Writes are atomic: the entry
is written to a sibling temporary file and moved into place with ``os.replace``.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, cast

DEFAULT_CACHE_MAX_ENTRIES: Final[int] = 20_000
DEFAULT_CACHE_MAX_AGE_DAYS: Final[int] = 30
CACHE_DIRNAME: Final[str] = "cache"
RESPONSES_DIRNAME: Final[str] = "responses"
KEY_SEPARATOR: Final[str] = "|"


@dataclass(frozen=True, slots=True)
class CacheEntry:
    """The normalized response stored for one request identity."""

    text: str
    data: dict[str, Any] | None
    finish_reason: str
    provider_model_version: str
    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    # Captured reasoning text. The field defaults to empty so a cache entry
    # written before this feature stays a valid, non-corrupt hit.
    reasoning: str = ""
    created_at: str = ""

    def to_json(self) -> dict[str, Any]:
        """Serialize the entry without the prompt or any secret material."""
        return {
            "text": self.text,
            "data": self.data,
            "finish_reason": self.finish_reason,
            "provider_model_version": self.provider_model_version,
            "prompt_tokens": self.prompt_tokens,
            "cached_tokens": self.cached_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "reasoning": self.reasoning,
            "created_at": self.created_at or datetime.now(UTC).isoformat(),
        }

    @classmethod
    def from_json(cls, payload: object) -> CacheEntry | None:
        """Rebuild an entry, returning ``None`` for anything malformed."""
        if not isinstance(payload, dict):
            return None
        item = cast(dict[str, object], payload)
        text = item.get("text")
        finish_reason = item.get("finish_reason")
        model_version = item.get("provider_model_version")
        if not isinstance(text, str) or not isinstance(finish_reason, str):
            return None
        if not isinstance(model_version, str) or not model_version:
            return None
        data = item.get("data")
        if data is not None and not isinstance(data, dict):
            return None
        return cls(
            text=text,
            data=None if data is None else cast(dict[str, Any], data),
            finish_reason=finish_reason,
            provider_model_version=model_version,
            prompt_tokens=_int(item.get("prompt_tokens")),
            cached_tokens=_int(item.get("cached_tokens")),
            output_tokens=_int(item.get("output_tokens")),
            reasoning_tokens=_int(item.get("reasoning_tokens")),
            reasoning=_str(item.get("reasoning")),
            created_at=_str(item.get("created_at")),
        )


class ResponseCache:
    """A small, atomic, content-addressed file cache."""

    def __init__(
        self,
        root: str | Path,
        *,
        max_entries: int = DEFAULT_CACHE_MAX_ENTRIES,
        max_age_days: int = DEFAULT_CACHE_MAX_AGE_DAYS,
    ) -> None:
        self._root: Path = Path(root).expanduser()
        self._max_entries: int = max_entries
        self._max_age_days: int = max_age_days

    @property
    def root(self) -> Path:
        """Directory that holds the cache entries."""
        return self._root

    @classmethod
    def under_data_root(cls, data_root: str | Path) -> ResponseCache:
        """Build a cache rooted at ``<data_root>/cache/responses``."""
        base = Path(data_root).expanduser()
        return cls(base / CACHE_DIRNAME / RESPONSES_DIRNAME)

    @staticmethod
    def key(
        provider_id: str,
        model: str,
        prompt_hash_value: str,
        schema_version: str,
        temperature: float,
    ) -> str:
        """Return the stable content address for one request identity."""
        material = KEY_SEPARATOR.join(
            (
                provider_id,
                model,
                prompt_hash_value,
                schema_version,
                f"{temperature:.6f}",
            )
        )
        return sha256(material.encode("utf-8")).hexdigest()

    def get(self, key: str) -> CacheEntry | None:
        """Return the cached entry, or ``None`` when absent or corrupt."""
        path = self._path(key)
        try:
            raw = path.read_text(encoding="utf-8")
            payload: object = json.loads(raw)
        except (OSError, json.JSONDecodeError):
            self._discard(path)
            return None
        entry = CacheEntry.from_json(payload)
        if entry is None:
            self._discard(path)
        return entry

    def put(self, key: str, entry: CacheEntry) -> Path:
        """Write one entry atomically and return its path."""
        self._root.mkdir(parents=True, exist_ok=True)
        target = self._path(key)
        fd, temporary = tempfile.mkstemp(
            dir=self._root,
            prefix=f".{key}.",
            suffix=".tmp",
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(entry.to_json(), handle, sort_keys=True, ensure_ascii=False)
                _ = handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            self._discard(Path(temporary))
            raise
        return target

    def prune(self, *, now: float | None = None) -> int:
        """Drop expired entries and enforce the entry cap.

        Returns the number of removed files. A missing cache directory is not an
        error: the next write creates it.
        """
        if not self._root.is_dir():
            return 0
        current = time.time() if now is None else now
        files: list[tuple[float, Path]] = []
        removed = 0
        for path in self._root.iterdir():
            if not path.is_file():
                continue
            try:
                modified = path.stat().st_mtime
            except OSError:
                continue
            if path.name.endswith(".tmp"):
                if current - modified > 3_600:
                    self._discard(path)
                    removed += 1
                continue
            if current - modified > self._max_age_days * 86_400:
                self._discard(path)
                removed += 1
                continue
            files.append((modified, path))
        if len(files) > self._max_entries:
            files.sort(key=lambda item: item[0])
            for _, path in files[: len(files) - self._max_entries]:
                self._discard(path)
                removed += 1
        return removed

    def _path(self, key: str) -> Path:
        """Resolve one key to a file name, rejecting path separators."""
        if not key or "/" in key or "\\" in key or key in {".", ".."}:
            raise ValueError(f"unsafe cache key: {key!r}")
        return self._root / f"{key}.json"

    @staticmethod
    def _discard(path: Path) -> None:
        """Remove a corrupt or expired entry, ignoring races."""
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _int(value: object) -> int:
    """Read a non-negative integer, defaulting to zero."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)


def _str(value: object) -> str:
    """Read an optional string, defaulting to empty."""
    return value if isinstance(value, str) else ""


__all__ = [
    "CACHE_DIRNAME",
    "DEFAULT_CACHE_MAX_AGE_DAYS",
    "DEFAULT_CACHE_MAX_ENTRIES",
    "RESPONSES_DIRNAME",
    "CacheEntry",
    "ResponseCache",
]
