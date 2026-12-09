"""Doctor checks and the no-model inventory plan."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from aivony.service import DoctorReport, PreflightError, doctor, plan
from aivony.service.preflight import inspector_available
from aivony.types import AppConfig, ProviderConfig, Role, RoleConfig

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_KEY_VAR = "AIVONY_TEST_KEY"


def _config(
    tmp_path: Path,
    *,
    supports_json: bool = True,
    supports_json_schema: bool = False,
) -> AppConfig:
    """A provider/role configuration whose endpoint is deliberately unreachable."""
    return AppConfig(
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                supports_json=supports_json,
                supports_json_schema=supports_json_schema,
                max_context=8192,
            )
        ],
        roles={
            Role.EXTRACTOR: RoleConfig(provider_id="local", model="test-model"),
            Role.CLASSIFIER: RoleConfig(provider_id="local", model="test-model"),
            Role.REVIEWER: RoleConfig(provider_id="local", model="test-model"),
        },
        data_root=str(tmp_path / "data"),
        out_root=str(tmp_path / "out"),
    )


def _checks(report: DoctorReport) -> dict[str, bool]:
    """Index the report checks by name."""
    return {check.name: check.ok for check in report.checks}


def test_doctor_mock_checks_recorded_responses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = tmp_path / "mock.json"
    _ = responses.write_text('{"abc": {"text": "ok"}}\n', encoding="utf-8")
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(responses))
    monkeypatch.delenv(_KEY_VAR, raising=False)

    report = doctor(_config(tmp_path), tmp_path / "out", mock=True)

    checks = _checks(report)
    assert report.ok
    assert checks["keys"] is True
    assert checks["capabilities"] is True
    assert checks["mock_responses"] is True
    assert "probe" not in checks


def test_doctor_reports_missing_mock_responses(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_MOCK_RESPONSES", str(tmp_path / "absent.json"))

    report = doctor(_config(tmp_path), tmp_path / "out", mock=True)

    checks = _checks(report)
    assert report.ok is False
    assert checks["mock_responses"] is False


def test_doctor_no_probe_checks_keys_without_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")
    monkeypatch.delenv("AIVONY_MOCK_RESPONSES", raising=False)

    report = doctor(_config(tmp_path), tmp_path / "out", no_probe=True)

    checks = _checks(report)
    assert report.ok
    assert checks["keys"] is True
    assert checks["capabilities"] is True
    assert "probe" not in checks


def test_doctor_reports_missing_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(_KEY_VAR, raising=False)

    report = doctor(_config(tmp_path), tmp_path / "out", no_probe=True)

    keys = next(check for check in report.checks if check.name == "keys")
    assert report.ok is False
    assert keys.ok is False
    assert _KEY_VAR in keys.detail
    assert keys.fix


def test_doctor_reports_json_object_mode_per_role(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(_config(tmp_path), tmp_path / "out", no_probe=True)

    capabilities = next(check for check in report.checks if check.name == "capabilities")
    assert capabilities.ok is True
    assert "json_object" in capabilities.detail
    assert "strict json_schema" not in capabilities.detail
    for role in (Role.EXTRACTOR, Role.CLASSIFIER, Role.REVIEWER):
        assert f"role '{role.value}'" in capabilities.detail


def test_doctor_reports_strict_mode_per_role(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(
        _config(tmp_path, supports_json_schema=True),
        tmp_path / "out",
        no_probe=True,
    )

    capabilities = next(check for check in report.checks if check.name == "capabilities")
    assert report.ok
    assert capabilities.ok is True
    assert "strict json_schema" in capabilities.detail
    assert "json_object" not in capabilities.detail


def test_doctor_still_fails_without_json_support(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(
        _config(tmp_path, supports_json=False, supports_json_schema=True),
        tmp_path / "out",
        no_probe=True,
    )

    capabilities = next(check for check in report.checks if check.name == "capabilities")
    assert report.ok is False
    assert capabilities.ok is False
    assert "supports_json" in capabilities.detail


def test_doctor_reports_unwritable_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")
    blocker = tmp_path / "blocked"
    _ = blocker.write_text("not a directory\n", encoding="utf-8")

    report = doctor(_config(tmp_path), blocker / "out", no_probe=True)

    output = next(check for check in report.checks if check.name == "output")
    assert output.ok is False
    assert "cannot write" in output.detail


def test_plan_inventories_without_a_model(tmp_path: Path) -> None:
    config = AppConfig(data_root=str(tmp_path / "data"))

    report = plan(_FIXTURE, None, config)

    assert len(report.papers) == 1
    paper = report.papers[0]
    assert paper.paper_id == "mini_paper"
    assert "paper.pdf" in paper.files
    assert paper.quarantined
    assert any("p. 3" in entry for entry in paper.quarantined)
    assert paper.held == []
    assert paper.detected_code is False
    assert paper.execution_available is False
    assert paper.estimated_calls == 3
    assert paper.estimated_tokens > 2000
    assert paper.pages_by_file == {"paper.pdf": 3}
    assert report.estimated_calls == 3
    assert report.estimated_cost_usd is None
    assert "cost unavailable" in report.cost_note
    assert any("instruction-like" in warning for warning in report.warnings)


def test_plan_reports_missing_manifest_files(tmp_path: Path) -> None:
    paper_dir = tmp_path / "paper"
    _ = shutil.copytree(_FIXTURE, paper_dir)
    manifest = paper_dir / "sources.csv"
    _ = manifest.write_text(
        "file,material_type\n"
        "paper.pdf,Article PDF\n"
        "data/measurements.csv,Author workbook\n"
        "data/absent.csv,Author workbook\n",
        encoding="utf-8",
    )

    report = plan(paper_dir, None, AppConfig(data_root=str(tmp_path / "data")))

    assert report.papers[0].missing == ["data/absent.csv"]


def test_plan_rejects_a_folder_without_papers(tmp_path: Path) -> None:
    with pytest.raises(PreflightError) as raised:
        _ = plan(tmp_path, None, AppConfig())

    assert raised.value.exit_code == 2
    assert "paper.pdf" in raised.value.fix


def test_inspector_requires_consent_and_tool_support(tmp_path: Path) -> None:
    config = _config(tmp_path)
    config = config.model_copy(
        update={
            "roles": {
                **config.roles,
                Role.INSPECTOR: RoleConfig(provider_id="local", model="test-model"),
            }
        }
    )

    assert inspector_available(config, allow_exec=False) == (False, "execution_disabled")
    assert inspector_available(config, allow_exec=True) == (
        False,
        "provider_lacks_supports_tools",
    )
    assert inspector_available(config, allow_exec=True, mock=True) == (
        False,
        "mock_mode_has_no_tool_calling",
    )

    tooled = config.model_copy(
        update={
            "providers": [
                provider.model_copy(update={"supports_tools": True})
                for provider in config.providers
            ]
        }
    )
    assert inspector_available(tooled, allow_exec=True) == (True, "ready")


def test_inspector_missing_role_falls_back(tmp_path: Path) -> None:
    assert inspector_available(_config(tmp_path), allow_exec=True) == (
        False,
        "no_inspector_role",
    )


def test_doctor_reports_the_execution_tier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(_config(tmp_path), tmp_path / "out", no_probe=True)

    execution = next(check for check in report.checks if check.name == "execution")
    assert execution.ok is True
    assert "deterministic fallback" in execution.detail
