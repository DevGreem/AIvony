"""Price-table lookup, tier/date selection, aliases, and cost arithmetic."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from aivony.llm import (
    PriceEntry,
    PricingError,
    PricingTable,
    TokenUsage,
    attempt_cost,
    entry_cost,
    load_pricing_table,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_COMMITTED = _REPO_ROOT / "pricing.json"
_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "pricing_fixture.json"
_DAY = date(2026, 6, 1)


def _table() -> PricingTable:
    """Load the fictional test table."""
    return PricingTable.load(_FIXTURE)


def _usage() -> TokenUsage:
    """A usage with every token category populated."""
    return TokenUsage(
        prompt_tokens=11,
        cached_tokens=4,
        output_tokens=7,
        reasoning_tokens=3,
        image_tokens=2,
    )


def _entry(model: str, tier: str = "paid") -> PriceEntry:
    """Return the current fixture entry for a model, or fail the test."""
    entry = _table().lookup("fixture", model, "paid" if tier == "paid" else "free", _DAY)
    assert entry is not None
    return entry


def test_committed_table_has_valid_provenance_and_no_router_price() -> None:
    table = load_pricing_table(_COMMITTED)
    raw = _COMMITTED.read_text(encoding="utf-8")

    assert "api_key" not in raw
    assert "sk-" not in raw
    assert table.currency == "USD"
    assert table.unit == "per_million_tokens"
    assert table.entries
    for entry in table.entries:
        assert entry.source_url.startswith("https://")
        assert entry.retrieved_at <= date(2026, 12, 9)
        assert entry.input_usd_per_mtok >= 0
        assert entry.cached_usd_per_mtok >= 0
        assert entry.output_usd_per_mtok >= 0
        assert entry.reasoning_usd_per_mtok >= 0
        assert entry.image_usd_per_mtok >= 0

    # A generic router has no fixed public price and must stay unavailable.
    assert table.lookup("openrouter", "openrouter/auto", "paid", date(2026, 12, 9)) is None

    # A dated snapshot resolves through the committed exact alias.
    aliased = table.lookup("openrouter", "qwen/qwen4-35b-a3b-20261203", "paid", date(2026, 12, 9))
    assert aliased is not None
    assert aliased.model == "qwen/qwen4-35b-a3b"


def test_exact_lookup_uses_provider_model_and_tier() -> None:
    table = _table()

    paid = table.lookup("fixture", "fixture-model", "paid", _DAY)
    free = table.lookup("fixture", "fixture-model", "free", _DAY)

    assert paid is not None
    assert free is not None
    assert paid.input_usd_per_mtok == 2.0
    assert free.input_usd_per_mtok == 0.0
    assert table.lookup("other-provider", "fixture-model", "paid", _DAY) is None


def test_effective_date_selects_latest_prior_entry() -> None:
    table = _table()

    old = table.lookup("fixture", "fixture-model", "paid", date(2025, 6, 1))
    current = table.lookup("fixture", "fixture-model", "paid", date(2026, 1, 1))
    before_any = table.lookup("fixture", "fixture-model", "paid", date(2024, 6, 1))

    assert old is not None
    assert old.input_usd_per_mtok == 1.0
    assert current is not None
    assert current.input_usd_per_mtok == 2.0
    assert before_any is None


def test_future_entry_is_not_used_before_its_effective_date() -> None:
    table = _table()

    assert table.lookup("fixture", "future-model", "paid", _DAY) is None
    assert table.lookup("fixture", "future-model", "paid", date(2027, 1, 1)) is not None


def test_alias_is_exact_and_scoped_to_its_provider() -> None:
    table = _table()

    aliased = table.lookup("fixture", "fixture-snapshot-2026-01-01", "paid", _DAY)
    other_provider = table.lookup("other", "fixture-snapshot-2026-01-01", "paid", _DAY)

    assert table.alias_target("fixture", "fixture-snapshot-2026-01-01") == "fixture-alias"
    assert aliased is not None
    assert aliased.model == "fixture-alias"
    assert aliased.input_usd_per_mtok == 10.0
    assert other_provider is None


def test_unknown_provider_model_or_date_is_unavailable() -> None:
    table = _table()

    assert table.lookup("fixture", "absent-model", "paid", _DAY) is None
    assert table.lookup("absent", "fixture-model", "paid", _DAY) is None
    assert table.lookup("fixture", "", "paid", _DAY) is None


def test_router_falls_back_to_the_returned_model() -> None:
    table = _table()
    usage = _usage()

    free, paid = attempt_cost(
        table,
        provider_id="fixture",
        configured_model="fixture-router/auto",
        provider_model="fixture-returned",
        tier="paid",
        usage=usage,
        on_date=_DAY,
    )

    assert free == pytest.approx(0.0032)
    assert paid == pytest.approx(0.0032)


def test_attempt_cost_keeps_free_and_paid_separate() -> None:
    table = _table()
    usage = _usage()

    paid_free, paid_paid = attempt_cost(
        table,
        provider_id="fixture",
        configured_model="fixture-model",
        provider_model=None,
        tier="paid",
        usage=usage,
        on_date=_DAY,
    )
    free_free, free_paid = attempt_cost(
        table,
        provider_id="fixture",
        configured_model="fixture-model",
        provider_model=None,
        tier="free",
        usage=usage,
        on_date=_DAY,
    )

    assert paid_free == pytest.approx(0.000064)
    assert paid_paid == pytest.approx(0.000064)
    assert free_free == 0.0
    assert free_paid == pytest.approx(0.000064)


def test_missing_paid_entry_is_unavailable_not_zero() -> None:
    table = _table()
    usage = _usage()

    free_only = attempt_cost(
        table,
        provider_id="fixture",
        configured_model="fixture-free-only",
        provider_model=None,
        tier="free",
        usage=usage,
        on_date=_DAY,
    )
    paid_only_as_free = attempt_cost(
        table,
        provider_id="fixture",
        configured_model="fixture-paid-only",
        provider_model=None,
        tier="free",
        usage=usage,
        on_date=_DAY,
    )
    unknown = attempt_cost(
        table,
        provider_id="fixture",
        configured_model="absent-model",
        provider_model=None,
        tier="paid",
        usage=usage,
        on_date=_DAY,
    )

    assert free_only == (0.0, None)
    assert paid_only_as_free == (0.0, pytest.approx(0.000096))
    assert unknown == (None, None)


def test_cache_hit_costs_zero_even_without_a_price() -> None:
    table = _table()

    assert attempt_cost(
        table,
        provider_id="fixture",
        configured_model="absent-model",
        provider_model=None,
        tier="paid",
        usage=_usage(),
        on_date=_DAY,
        cache_hit=True,
    ) == (0.0, 0.0)


def test_entry_cost_splits_cached_image_and_reasoning_tokens() -> None:
    entry = _entry("fixture-model")

    # 5 fresh input, 4 cached, 2 image, 4 visible output, 3 reasoning.
    assert entry_cost(entry, _usage()) == pytest.approx(0.000064)


def test_staleness_uses_the_freshness_window() -> None:
    table = _table()
    stale = _entry("stale-model")
    current = _entry("fixture-model")

    assert table.is_stale(stale, _DAY)
    assert not table.is_stale(current, _DAY)
    assert table.is_stale(current, date(2026, 8, 1))


def test_invalid_table_is_rejected(tmp_path: Path) -> None:
    bad = {
        "entries": [
            {
                "provider_id": "fixture",
                "model": "dup",
                "tier": "paid",
                "effective_from": "2026-01-01",
                "input_usd_per_mtok": 1.0,
                "cached_usd_per_mtok": 1.0,
                "output_usd_per_mtok": 1.0,
                "reasoning_usd_per_mtok": 1.0,
                "image_usd_per_mtok": 1.0,
                "source_url": "https://example.invalid/a",
                "retrieved_at": "2026-01-01",
            },
            {
                "provider_id": "fixture",
                "model": "dup",
                "tier": "paid",
                "effective_from": "2026-01-01",
                "input_usd_per_mtok": 1.0,
                "cached_usd_per_mtok": 1.0,
                "output_usd_per_mtok": 1.0,
                "reasoning_usd_per_mtok": 1.0,
                "image_usd_per_mtok": 1.0,
                "source_url": "https://example.invalid/b",
                "retrieved_at": "2026-01-01",
            },
        ]
    }
    path = tmp_path / "pricing.json"
    _ = path.write_text(json.dumps(bad), encoding="utf-8")

    with pytest.raises(PricingError):
        _ = PricingTable.load(path)


def test_missing_or_negative_price_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "pricing.json"
    _ = path.write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "provider_id": "fixture",
                        "model": "negative",
                        "tier": "paid",
                        "effective_from": "2026-01-01",
                        "input_usd_per_mtok": -1.0,
                        "cached_usd_per_mtok": 1.0,
                        "output_usd_per_mtok": 1.0,
                        "reasoning_usd_per_mtok": 1.0,
                        "image_usd_per_mtok": 1.0,
                        "source_url": "https://example.invalid/negative",
                        "retrieved_at": "2026-01-01",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(PricingError):
        _ = PricingTable.load(path)
    with pytest.raises(PricingError):
        _ = PricingTable.load(tmp_path / "absent.json")
