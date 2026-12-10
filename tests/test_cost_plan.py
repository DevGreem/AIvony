"""Plan estimates and doctor warnings driven by the price table."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

import aivony.service.preflight as preflight_module
from aivony.llm import Tier
from aivony.service import DoctorReport, doctor, plan
from aivony.types import AppConfig, ProviderConfig, Role, RoleConfig

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_PRICING = Path(__file__).resolve().parent / "fixtures" / "pricing_fixture.json"
_KEY = "AIVONY_PLAN_COST_KEY"


def _config(model: str, *, tier: Tier = "paid") -> AppConfig:
    """A provider and the three required roles pointing at one model."""
    return AppConfig(
        providers=[
            ProviderConfig(
                id="fixture",
                base_url="https://stub.example/v1",
                api_key_env=_KEY,
                tier=tier,
            )
        ],
        roles={
            Role.EXTRACTOR: RoleConfig(provider_id="fixture", model=model),
            Role.CLASSIFIER: RoleConfig(provider_id="fixture", model=model),
            Role.REVIEWER: RoleConfig(provider_id="fixture", model=model),
        },
    )


def _pricing_check(report: DoctorReport) -> str:
    """Return the detail of the pricing check."""
    return next(check for check in report.checks if check.name == "pricing").detail


def test_plan_estimates_per_paper_and_collection_when_all_roles_are_priced() -> None:
    config = _config("fixture-current")

    report = plan(_FIXTURE, None, config, pricing_path=_PRICING)

    assert len(report.papers) == 1
    paper = report.papers[0]
    assert paper.estimated_cost_usd is not None
    assert paper.estimated_cost_usd > 0
    assert report.estimated_cost_usd == pytest.approx(paper.estimated_cost_usd)
    assert "paid-equivalent estimate" in report.cost_note
    assert "assumes" in report.cost_note
    assert not any("stale" in warning for warning in report.warnings)


def test_plan_sums_two_papers_for_the_collection(tmp_path: Path) -> None:
    collection = tmp_path / "collection"
    for paper_id in ("paper-a", "paper-b"):
        _ = shutil.copytree(_FIXTURE, collection / paper_id)

    report = plan(collection, None, _config("fixture-current"), pricing_path=_PRICING)

    assert len(report.papers) == 2
    per_paper = [paper.estimated_cost_usd for paper in report.papers]
    assert all(cost is not None for cost in per_paper)
    assert report.estimated_cost_usd == pytest.approx(sum(cost or 0.0 for cost in per_paper))


def test_plan_names_unpriced_roles_and_marks_cost_unavailable() -> None:
    config = _config("absent-model")

    report = plan(_FIXTURE, None, config, pricing_path=_PRICING)

    assert report.estimated_cost_usd is None
    assert report.papers[0].estimated_cost_usd is None
    assert "cost unavailable" in report.cost_note
    assert "role 'extractor'" in report.cost_note
    assert "role 'classifier'" in report.cost_note
    assert "role 'reviewer'" in report.cost_note
    assert "fixture/absent-model" in report.cost_note


def test_plan_without_roles_reports_unavailable() -> None:
    report = plan(_FIXTURE, None, AppConfig(), pricing_path=_PRICING)

    assert report.estimated_cost_usd is None
    assert "cost unavailable" in report.cost_note
    assert "no provider configured" in report.cost_note


def test_plan_reports_a_missing_price_table_as_unavailable(tmp_path: Path) -> None:
    report = plan(
        _FIXTURE,
        None,
        _config("fixture-current"),
        pricing_path=tmp_path / "absent.json",
    )

    assert report.estimated_cost_usd is None
    assert "cannot read price table" in report.cost_note


def test_plan_adds_a_warning_for_a_stale_price() -> None:
    report = plan(_FIXTURE, None, _config("stale-model"), pricing_path=_PRICING)

    assert report.estimated_cost_usd is not None
    assert any("stale" in warning and "stale-model" in warning for warning in report.warnings)


def test_plan_makes_no_model_call(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_client(*args: object, **kwargs: object) -> None:
        raise AssertionError("plan must not build a model client")

    monkeypatch.setattr(preflight_module, "make_client", fail_client)

    report = plan(_FIXTURE, None, _config("fixture-current"), pricing_path=_PRICING)

    assert report.estimated_cost_usd is not None


def test_doctor_reports_unpriced_roles_as_a_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, "test-value")

    report = doctor(
        _config("absent-model"),
        tmp_path / "out",
        no_probe=True,
        pricing_path=_PRICING,
    )

    pricing = next(check for check in report.checks if check.name == "pricing")
    assert report.ok is True
    assert pricing.ok is True
    assert "unpriced role(s)" in pricing.detail
    assert "extractor" in pricing.detail
    assert "cost will be reported unavailable" in pricing.detail


def test_doctor_priced_roles_pass_without_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, "test-value")

    report = doctor(
        _config("fixture-current"),
        tmp_path / "out",
        no_probe=True,
        pricing_path=_PRICING,
    )

    assert report.ok is True
    assert "3 required roles" in _pricing_check(report)


def test_doctor_reports_stale_prices_as_a_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY, "test-value")

    report = doctor(
        _config("stale-model"),
        tmp_path / "out",
        no_probe=True,
        pricing_path=_PRICING,
    )

    pricing = next(check for check in report.checks if check.name == "pricing")
    assert report.ok is True
    assert pricing.ok is True
    assert "stale" in pricing.detail


def test_doctor_mock_skips_the_pricing_check(tmp_path: Path) -> None:
    report = doctor(
        _config("absent-model"),
        tmp_path / "out",
        mock=True,
        pricing_path=_PRICING,
    )

    assert "mock mode" in _pricing_check(report)
