"""Local provider rate limiting for the gateway.

The limiter keeps three limits per provider/model:

* RPM and TPM use an in-process token bucket that refills continuously.
* RPD uses a daily counter persisted as one JSON file under the data root, so a
  resumed run or a new process cannot exceed the provider's daily allowance.

A call that would exceed a hard limit is refused with :class:`QuotaExceeded`
instead of being sent and rejected by the provider. ``plan`` and ``doctor`` read
the same daily counters to compare an estimate with the remaining quota.

No limit is inferred: a provider without configured limits is never throttled
and never reads or writes counter files.
"""

from __future__ import annotations

import json
import os
import random
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from typing import Final, cast

from ..types import ProviderConfig

RATE_LIMIT_DIRNAME: Final[str] = "rate_limits"
DEFAULT_MAX_WAIT_SECONDS: Final[float] = 60.0
_DEFAULT_JITTER_MAX: Final[float] = 0.25


class QuotaExceeded(RuntimeError):
    """A call cannot start without exceeding a configured provider limit."""

    scope: str
    provider_id: str
    model: str
    retry_after: float | None
    message: str

    def __init__(
        self,
        scope: str,
        provider_id: str,
        model: str,
        *,
        retry_after: float | None = None,
        message: str = "",
    ) -> None:
        self.scope = scope
        self.provider_id = provider_id
        self.model = model
        self.retry_after = retry_after
        self.message = message or (
            f"provider '{provider_id}' model '{model}' reached its {scope.upper()} limit"
        )
        super().__init__(self.message)


@dataclass(frozen=True, slots=True)
class QuotaRemaining:
    """Remaining quota for one provider/model; ``None`` means not configured."""

    rpm: int | None = None
    tpm: int | None = None
    rpd: int | None = None

    @property
    def configured(self) -> bool:
        """Whether any limit is configured."""
        return self.rpm is not None or self.tpm is not None or self.rpd is not None


@dataclass(slots=True)
class _Bucket:
    """A continuously refilling token bucket."""

    capacity: float
    refill_per_second: float
    tokens: float
    updated: float

    @classmethod
    def full(cls, capacity: int, now: float) -> _Bucket:
        """Create a full bucket at ``now``."""
        return cls(
            capacity=float(capacity),
            refill_per_second=float(capacity) / 60.0,
            tokens=float(capacity),
            updated=now,
        )

    def refill(self, now: float) -> None:
        """Add the tokens earned since the last update."""
        if now <= self.updated:
            return
        elapsed = now - self.updated
        self.tokens = min(self.capacity, self.tokens + elapsed * self.refill_per_second)
        self.updated = now

    def wait_seconds(self, needed: float) -> float:
        """Return the seconds until ``needed`` tokens are available."""
        if self.tokens >= needed:
            return 0.0
        if self.refill_per_second <= 0:
            return float("inf")
        return (needed - self.tokens) / self.refill_per_second

    def consume(self, amount: float) -> None:
        """Remove ``amount`` tokens from the bucket."""
        self.tokens = max(0.0, self.tokens - amount)


class RateLimiter:
    """Enforce optional RPM, TPM, and RPD limits before a model call."""

    def __init__(
        self,
        data_root: str | Path,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        today: Callable[[], date] | None = None,
        jitter: Callable[[float], float] | None = None,
        max_wait_seconds: float = DEFAULT_MAX_WAIT_SECONDS,
    ) -> None:
        self._root: Path = Path(data_root).expanduser() / RATE_LIMIT_DIRNAME
        self._clock: Callable[[], float] = clock
        self._sleep: Callable[[float], None] = sleep
        self._today: Callable[[], date] = today or _utc_today
        self._jitter: Callable[[float], float] = jitter or _default_jitter
        self._max_wait_seconds: float = max_wait_seconds
        self._buckets: dict[str, _Bucket] = {}
        self._blocked_until: dict[str, float] = {}

    @property
    def root(self) -> Path:
        """Directory that holds the persisted daily counters."""
        return self._root

    def acquire(
        self,
        provider: ProviderConfig,
        model: str,
        *,
        tokens: int = 0,
        wait: bool = True,
    ) -> None:
        """Reserve one request and ``tokens`` tokens, waiting or refusing.

        Raises:
            QuotaExceeded: when a daily limit is exhausted or a bucket would
                need a wait longer than the configured maximum.
        """
        if provider.rpm is None and provider.tpm is None and provider.rpd is None:
            return
        key = _key(provider.id, model)
        now = self._clock()
        self._wait_for_retry_after(key, provider, model, now, wait=wait)

        if provider.rpd is not None:
            used = self._read_daily(provider.id, model)
            if used >= provider.rpd:
                raise QuotaExceeded(
                    "rpd",
                    provider.id,
                    model,
                    retry_after=_seconds_until_tomorrow(self._today()),
                )

        rpm_bucket = self._bucket(
            f"{key}:rpm",
            provider.rpm,
            now,
        )
        tpm_bucket = self._bucket(
            f"{key}:tpm",
            provider.tpm,
            now,
        )
        self._reserve_bucket(rpm_bucket, 1.0, "rpm", provider, model, wait=wait)
        if tpm_bucket is not None:
            self._reserve_bucket(
                tpm_bucket,
                float(max(tokens, 1)),
                "tpm",
                provider,
                model,
                wait=wait,
            )
        if provider.rpd is not None:
            self._increment_daily(provider.id, model)

    def remaining(self, provider: ProviderConfig, model: str) -> QuotaRemaining:
        """Return the remaining quota using the persisted daily counter."""
        if provider.rpm is None and provider.tpm is None and provider.rpd is None:
            return QuotaRemaining()
        now = self._clock()
        key = _key(provider.id, model)
        rpm = self._remaining_bucket(f"{key}:rpm", provider.rpm, now)
        tpm = self._remaining_bucket(f"{key}:tpm", provider.tpm, now)
        rpd: int | None = None
        if provider.rpd is not None:
            rpd = max(0, provider.rpd - self._read_daily(provider.id, model))
        return QuotaRemaining(rpm=rpm, tpm=tpm, rpd=rpd)

    def note_retry_after(
        self,
        provider: ProviderConfig,
        model: str,
        seconds: float,
    ) -> None:
        """Honor a provider ``Retry-After`` before the next attempt."""
        if seconds <= 0:
            return
        key = _key(provider.id, model)
        deadline = self._clock() + seconds
        self._blocked_until[key] = max(self._blocked_until.get(key, 0.0), deadline)

    def _wait_for_retry_after(
        self,
        key: str,
        provider: ProviderConfig,
        model: str,
        now: float,
        *,
        wait: bool,
    ) -> None:
        """Sleep until a previous ``Retry-After`` deadline, or refuse."""
        deadline = self._blocked_until.get(key)
        if deadline is None or deadline <= now:
            return
        delay = deadline - now
        if not wait or delay > self._max_wait_seconds:
            raise QuotaExceeded(
                "retry_after",
                provider.id,
                model,
                retry_after=delay,
            )
        self._sleep(delay)

    def _reserve_bucket(
        self,
        bucket: _Bucket | None,
        amount: float,
        scope: str,
        provider: ProviderConfig,
        model: str,
        *,
        wait: bool,
    ) -> None:
        """Consume from one bucket, waiting only when the wait is bounded."""
        if bucket is None:
            return
        now = self._clock()
        bucket.refill(now)
        delay = bucket.wait_seconds(amount)
        if delay > 0:
            if not wait or delay > self._max_wait_seconds:
                raise QuotaExceeded(
                    scope,
                    provider.id,
                    model,
                    retry_after=delay,
                )
            self._sleep(delay + self._jitter(delay))
            bucket.refill(self._clock())
        bucket.consume(amount)

    def _bucket(self, key: str, capacity: int | None, now: float) -> _Bucket | None:
        """Return a bucket for ``key``, creating it when a limit is configured."""
        if capacity is None:
            return None
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket.full(capacity, now)
            self._buckets[key] = bucket
        return bucket

    def _remaining_bucket(self, key: str, capacity: int | None, now: float) -> int | None:
        """Return the integer remaining amount in a bucket."""
        if capacity is None:
            return None
        bucket = self._bucket(key, capacity, now)
        if bucket is None:
            return None
        bucket.refill(now)
        return max(0, int(bucket.tokens))

    def _read_daily(self, provider_id: str, model: str) -> int:
        """Read today's request count, resetting a stale counter."""
        state = self._read_state(provider_id, model)
        today = self._today().isoformat()
        if state.get("date") != today:
            return 0
        return _int(state.get("requests"))

    def _increment_daily(self, provider_id: str, model: str) -> None:
        """Persist one more request for today's counter."""
        state = self._read_state(provider_id, model)
        today = self._today().isoformat()
        requests = _int(state.get("requests")) if state.get("date") == today else 0
        tokens = _int(state.get("tokens")) if state.get("date") == today else 0
        self._write_state(
            provider_id,
            model,
            {"date": today, "requests": requests + 1, "tokens": tokens},
        )

    def add_tokens(self, provider_id: str, model: str, tokens: int) -> None:
        """Record observed tokens for the daily counter, when one is enabled."""
        if tokens <= 0:
            return
        state = self._read_state(provider_id, model)
        today = self._today().isoformat()
        requests = _int(state.get("requests")) if state.get("date") == today else 0
        used = _int(state.get("tokens")) if state.get("date") == today else 0
        self._write_state(
            provider_id,
            model,
            {"date": today, "requests": requests, "tokens": used + tokens},
        )

    def _read_state(self, provider_id: str, model: str) -> dict[str, object]:
        """Read one persisted state file, treating corruption as empty."""
        path = self._state_path(provider_id, model)
        try:
            payload: object = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return cast(dict[str, object], payload) if isinstance(payload, dict) else {}

    def _write_state(self, provider_id: str, model: str, payload: dict[str, object]) -> None:
        """Write one state file atomically."""
        self._root.mkdir(parents=True, exist_ok=True)
        target = self._state_path(provider_id, model)
        fd, temporary = tempfile.mkstemp(
            dir=self._root,
            prefix=".rate-",
            suffix=".tmp",
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, sort_keys=True)
                _ = handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except BaseException:
            try:
                Path(temporary).unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def _state_path(self, provider_id: str, model: str) -> Path:
        """Return the daily-counter path for one provider/model."""
        digest = sha256(_key(provider_id, model).encode("utf-8")).hexdigest()
        return self._root / f"{digest}.json"


def _key(provider_id: str, model: str) -> str:
    """Build the internal provider/model key without exposing credentials."""
    return f"{provider_id}|{model}"


def _utc_today() -> date:
    """Return the current UTC date."""
    return datetime.now(UTC).date()


def _default_jitter(maximum: float) -> float:
    """Return a small non-negative jitter bounded by ``maximum``."""
    if maximum <= 0:
        return 0.0
    return random.uniform(0.0, min(_DEFAULT_JITTER_MAX, maximum))


def _seconds_until_tomorrow(today: date) -> float:
    """Return a conservative delay until the persisted daily counter resets."""
    del today
    return 86_400.0


def _int(value: object) -> int:
    """Read a non-negative integer, defaulting to zero."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)


__all__ = [
    "DEFAULT_MAX_WAIT_SECONDS",
    "RATE_LIMIT_DIRNAME",
    "QuotaExceeded",
    "QuotaRemaining",
    "RateLimiter",
]
