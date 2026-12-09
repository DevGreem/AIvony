"""Versioned model prices and per-attempt cost computation.

Prices live in the committed ``pricing.json``; this module never embeds a
price or a fallback constant. An entry is keyed by provider, model, tier, and
effective date. Model matching tries the configured model first, then the
provider-returned model version, then an exact alias.

The unavailable contract is explicit: ``None`` means no price is known. A
``0.0`` is reserved for a measured zero (a free tier, a cache hit, or usage
that consumed no billable tokens).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, Literal, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, ValidationError, field_validator, model_validator

ENV_PRICING = "AIVONY_PRICING"
DEFAULT_FRESHNESS_DAYS: Final[int] = 180
DEFAULT_PRICING_PATH: Final[Path] = Path(__file__).resolve().parents[3] / "pricing.json"
PER_MILLION: Final[float] = 1_000_000.0

Tier = Literal["free", "paid"]


class PricingError(Exception):
    """Raised when the price table cannot be read or validated."""


class PriceEntry(BaseModel):
    """One price row for a provider, model, tier, and effective date."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: str
    model: str
    tier: Tier
    effective_from: date
    input_usd_per_mtok: float
    cached_usd_per_mtok: float
    output_usd_per_mtok: float
    reasoning_usd_per_mtok: float
    image_usd_per_mtok: float
    source_url: str
    retrieved_at: date
    note: str | None = None

    @field_validator("provider_id", "model")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        """Reject empty provider and model identifiers."""
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator(
        "input_usd_per_mtok",
        "cached_usd_per_mtok",
        "output_usd_per_mtok",
        "reasoning_usd_per_mtok",
        "image_usd_per_mtok",
    )
    @classmethod
    def _non_negative(cls, value: float) -> float:
        """Reject negative prices: they are not a documented discount."""
        if value < 0:
            raise ValueError("must not be negative")
        return value

    @field_validator("source_url")
    @classmethod
    def _https_source(cls, value: str) -> str:
        """Require an https source so provenance is auditable."""
        try:
            parts = urlsplit(value)
        except ValueError as exc:
            raise ValueError("source_url must be a valid URL") from exc
        if parts.scheme != "https" or not parts.hostname:
            raise ValueError("source_url must be an absolute https URL")
        return value


class PricingAlias(BaseModel):
    """One exact alias, for example a dated snapshot to its base model."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: str
    model: str
    alias_of: str

    @field_validator("provider_id", "model", "alias_of")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        """Reject empty identifiers."""
        if not value.strip():
            raise ValueError("must not be empty")
        return value


class PricingTable(BaseModel):
    """The committed price table with provenance and an exact alias map."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int = 1
    description: str = ""
    currency: Literal["USD"] = "USD"
    unit: Literal["per_million_tokens"] = "per_million_tokens"
    freshness_days: int = DEFAULT_FRESHNESS_DAYS
    entries: list[PriceEntry] = []
    aliases: list[PricingAlias] = []

    @field_validator("freshness_days")
    @classmethod
    def _positive_window(cls, value: int) -> int:
        """Reject a non-positive freshness window."""
        if value <= 0:
            raise ValueError("freshness_days must be positive")
        return value

    @model_validator(mode="after")
    def _validate_keys(self) -> PricingTable:
        """Reject duplicate rows, duplicate aliases, and alias chains."""
        keys: set[tuple[str, str, str, date]] = set()
        for entry in self.entries:
            key = (entry.provider_id, entry.model, entry.tier, entry.effective_from)
            if key in keys:
                raise ValueError(
                    "duplicate price entry for "
                    f"{entry.provider_id}/{entry.model} tier {entry.tier} "
                    f"effective {entry.effective_from.isoformat()}"
                )
            keys.add(key)

        alias_keys: set[tuple[str, str]] = set()
        for alias in self.aliases:
            key = (alias.provider_id, alias.model)
            if key in alias_keys:
                raise ValueError(f"duplicate alias for {alias.provider_id}/{alias.model}")
            if alias.model == alias.alias_of:
                raise ValueError(f"alias {alias.provider_id}/{alias.model} points to itself")
            alias_keys.add(key)

        for alias in self.aliases:
            for other in self.aliases:
                if other.provider_id == alias.provider_id and other.model == alias.alias_of:
                    raise ValueError(
                        "alias chains are not supported: "
                        f"{alias.provider_id}/{alias.model} -> {alias.alias_of} -> "
                        f"{other.alias_of}"
                    )
        return self

    @classmethod
    def load(cls, path: str | Path | None = None) -> PricingTable:
        """Read and validate a table, or raise :class:`PricingError`.

        The explicit path wins, then ``AIVONY_PRICING``, then the repository's
        ``pricing.json``. A missing or invalid file is an error; callers that
        can continue without prices must catch it.
        """
        resolved = resolve_pricing_path(path)
        try:
            raw_text = resolved.read_text(encoding="utf-8")
        except OSError as exc:
            raise PricingError(f"cannot read price table '{resolved}': {exc}") from exc

        try:
            decoded: object = json.loads(raw_text)
        except json.JSONDecodeError as exc:
            raise PricingError(f"invalid JSON in price table '{resolved}': {exc}") from exc
        if not isinstance(decoded, dict):
            raise PricingError(f"price table '{resolved}' must be a JSON object")

        try:
            return cls.model_validate(cast(dict[str, object], decoded))
        except ValidationError as exc:
            details: list[str] = []
            for error in exc.errors():
                location = ".".join(str(part) for part in error["loc"])
                details.append(f"{location}: {error['msg']}")
            raise PricingError(f"invalid price table '{resolved}': " + "; ".join(details)) from exc

    def lookup(
        self,
        provider_id: str,
        model: str,
        tier: Tier,
        on_date: date | None = None,
    ) -> PriceEntry | None:
        """Return the latest exact or aliased entry not after ``on_date``."""
        day = _as_date(on_date)
        entry = self._exact(provider_id, model, tier, day)
        if entry is not None:
            return entry
        target = self.alias_target(provider_id, model)
        if target is None:
            return None
        return self._exact(provider_id, target, tier, day)

    def entry_for(
        self,
        provider_id: str,
        models: tuple[str | None, ...],
        tier: Tier,
        on_date: date | None = None,
    ) -> PriceEntry | None:
        """Resolve the first priced model, exact before alias.

        Candidates are tried in order for exact matches, then again in order
        through the alias map. A router model with no entry therefore falls
        back to the returned model version without inventing a router price.
        """
        day = _as_date(on_date)
        for model in models:
            if not model:
                continue
            entry = self._exact(provider_id, model, tier, day)
            if entry is not None:
                return entry

        for model in models:
            if not model:
                continue
            target = self.alias_target(provider_id, model)
            if target is None:
                continue
            entry = self._exact(provider_id, target, tier, day)
            if entry is not None:
                return entry
        return None

    def alias_target(self, provider_id: str, model: str) -> str | None:
        """Return the exact alias target for one provider and model."""
        for alias in self.aliases:
            if alias.provider_id == provider_id and alias.model == model:
                return alias.alias_of
        return None

    def is_stale(self, entry: PriceEntry, on_date: date | None = None) -> bool:
        """Whether the entry's effective date is older than the freshness window."""
        day = _as_date(on_date)
        return (day - entry.effective_from).days > self.freshness_days

    def _exact(
        self,
        provider_id: str,
        model: str,
        tier: Tier,
        day: date,
    ) -> PriceEntry | None:
        """Return the latest exact entry on or before ``day``."""
        if not model:
            return None
        candidates = [
            entry
            for entry in self.entries
            if entry.provider_id == provider_id
            and entry.model == model
            and entry.tier == tier
            and entry.effective_from <= day
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda entry: entry.effective_from)


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Token categories normalized from one provider response."""

    prompt_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    image_tokens: int = 0


def entry_cost(entry: PriceEntry, usage: TokenUsage) -> float:
    """Return the USD cost of one usage under one price entry.

    Provider usage is nested: ``cached_tokens`` and ``image_tokens`` are
    subsets of the prompt tokens, and ``reasoning_tokens`` is a subset of the
    output tokens. Splitting the categories avoids double billing.
    """
    prompt_tokens = max(usage.prompt_tokens, 0)
    cached_tokens = min(max(usage.cached_tokens, 0), prompt_tokens)
    image_tokens = min(max(usage.image_tokens, 0), prompt_tokens - cached_tokens)
    fresh_input_tokens = prompt_tokens - cached_tokens - image_tokens

    output_tokens = max(usage.output_tokens, 0)
    reasoning_tokens = min(max(usage.reasoning_tokens, 0), output_tokens)
    visible_output_tokens = output_tokens - reasoning_tokens

    total = (
        fresh_input_tokens * entry.input_usd_per_mtok
        + cached_tokens * entry.cached_usd_per_mtok
        + visible_output_tokens * entry.output_usd_per_mtok
        + reasoning_tokens * entry.reasoning_usd_per_mtok
        + image_tokens * entry.image_usd_per_mtok
    )
    return total / PER_MILLION


def attempt_cost(
    table: PricingTable,
    *,
    provider_id: str,
    configured_model: str | None,
    provider_model: str | None,
    tier: Tier,
    usage: TokenUsage,
    on_date: date | None = None,
    cache_hit: bool = False,
) -> tuple[float | None, float | None]:
    """Return ``(free, paid)`` costs for one attempt.

    ``free`` uses the configured provider tier; ``paid`` always uses the paid
    entry. A cache hit costs nothing because no provider call happens. A paid
    view with no entry yields ``None``, never zero; a free tier is a measured
    zero even when no free row exists.
    """
    if cache_hit:
        return 0.0, 0.0

    models = (configured_model, provider_model)
    free_entry = table.entry_for(provider_id, models, tier, on_date)
    paid_entry = table.entry_for(provider_id, models, "paid", on_date)
    if free_entry is not None:
        free_cost: float | None = entry_cost(free_entry, usage)
    elif tier == "free":
        # A free tier is a measured zero even when the table has no free row;
        # the paid-equivalent view still needs its own entry.
        free_cost = 0.0
    else:
        free_cost = None
    paid_cost = None if paid_entry is None else entry_cost(paid_entry, usage)
    return free_cost, paid_cost


def resolve_pricing_path(path: str | Path | None = None) -> Path:
    """Resolve the explicit, environment, or repository price-table path."""
    if path is not None:
        return Path(path).expanduser()
    env_path = os.environ.get(ENV_PRICING, "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_PRICING_PATH


def load_pricing_table(path: str | Path | None = None) -> PricingTable:
    """Load a price table from the explicit, environment, or default path."""
    return PricingTable.load(path)


def _as_date(value: date | None) -> date:
    """Return the given date or today's UTC date."""
    return value if value is not None else datetime.now(UTC).date()


__all__ = [
    "DEFAULT_FRESHNESS_DAYS",
    "DEFAULT_PRICING_PATH",
    "ENV_PRICING",
    "PER_MILLION",
    "PriceEntry",
    "PricingAlias",
    "PricingError",
    "PricingTable",
    "Tier",
    "TokenUsage",
    "attempt_cost",
    "entry_cost",
    "load_pricing_table",
    "resolve_pricing_path",
]
