"""Doctor checks and the no-model inventory plan."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Literal

import pytest

import aivony.service.preflight as preflight_module
from aivony.parse import parse_folder
from aivony.service import DoctorReport, PreflightError, doctor, plan
from aivony.service.preflight import inspector_available, tool_loop_role, vision_available
from aivony.types import AppConfig, Caps, FileRecord, ProviderConfig, Role, RoleConfig

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_KEY_VAR = "AIVONY_TEST_KEY"


def _config(
    tmp_path: Path,
    *,
    api_format: Literal["openai", "anthropic"] = "openai",
    supports_json: bool = True,
    supports_json_schema: bool = False,
    supports_tools: bool = False,
) -> AppConfig:
    """A provider/role configuration whose endpoint is deliberately unreachable."""
    return AppConfig(
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:9/v1",
                api_key_env=_KEY_VAR,
                api_format=api_format,
                supports_json=supports_json,
                supports_json_schema=supports_json_schema,
                supports_tools=supports_tools,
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


def _tooled(config: AppConfig) -> AppConfig:
    """Give every provider tool support so the reviewer can lead the loop."""
    return config.model_copy(
        update={
            "providers": [
                provider.model_copy(update={"supports_tools": True})
                for provider in config.providers
            ]
        }
    )


def test_tool_loop_falls_back_to_a_tool_capable_reviewer(tmp_path: Path) -> None:
    config = _tooled(_config(tmp_path))

    assert tool_loop_role(config, allow_exec=True) == (Role.REVIEWER, "reviewer_fallback")
    assert inspector_available(config, allow_exec=True) == (True, "reviewer_fallback")

    dedicated = config.model_copy(
        update={
            "roles": {
                **config.roles,
                Role.INSPECTOR: RoleConfig(provider_id="local", model="test-model"),
            }
        }
    )
    assert tool_loop_role(dedicated, allow_exec=True) == (Role.INSPECTOR, "ready")
    assert inspector_available(dedicated, allow_exec=True) == (True, "ready")


def test_tool_loop_needs_consent_and_a_positive_reviewer_cap(tmp_path: Path) -> None:
    config = _tooled(_config(tmp_path)).model_copy(update={"caps": Caps(reviewer_tool_calls=0)})

    assert tool_loop_role(config, allow_exec=False) == (None, "execution_disabled")
    assert tool_loop_role(config, allow_exec=True) == (None, "reviewer_fallback_disabled")
    assert inspector_available(config, allow_exec=True) == (False, "reviewer_fallback_disabled")


def test_plan_passes_the_configured_caps_to_the_parser(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Caps | None] = []

    def patched(
        files: list[FileRecord],
        paper_id: str,
        folder: Path | str | None = None,
        *,
        caps: Caps | None = None,
    ):
        seen.append(caps)
        return parse_folder(files, paper_id, folder, caps=caps)

    monkeypatch.setattr(preflight_module, "parse_folder", patched)
    caps = Caps(preview_rows=2, preview_chars=50)

    _ = plan(_FIXTURE, None, AppConfig(data_root=str(tmp_path / "data"), caps=caps))

    assert seen == [caps]


def test_doctor_reports_the_reviewer_tool_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(_tooled(_config(tmp_path)), tmp_path / "out", no_probe=True)

    execution = next(check for check in report.checks if check.name == "execution")
    assert execution.ok is True
    assert "reviewer role ready as the tool-loop fallback" in execution.detail


def test_doctor_reports_the_execution_tier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(_config(tmp_path), tmp_path / "out", no_probe=True)

    execution = next(check for check in report.checks if check.name == "execution")
    assert execution.ok is True
    assert "deterministic fallback" in execution.detail


def test_doctor_rejects_anthropic_tools_with_an_actionable_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(
        _config(tmp_path, api_format="anthropic", supports_tools=True),
        tmp_path / "out",
        no_probe=True,
    )

    capabilities = next(check for check in report.checks if check.name == "capabilities")
    assert report.ok is False
    assert capabilities.ok is False
    assert "supports_tools" in capabilities.detail
    assert "anthropic" in capabilities.detail
    assert "local" in capabilities.detail
    assert "reviewer" in capabilities.detail
    assert "supports_json_schema and supports_tools false" in capabilities.fix


def test_doctor_rejects_anthropic_strict_schema_with_an_actionable_message(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")

    report = doctor(
        _config(tmp_path, api_format="anthropic", supports_json_schema=True),
        tmp_path / "out",
        no_probe=True,
    )

    capabilities = next(check for check in report.checks if check.name == "capabilities")
    assert report.ok is False
    assert capabilities.ok is False
    assert "supports_json_schema" in capabilities.detail
    assert "Messages API" in capabilities.detail
    assert "local" in capabilities.detail
    assert "reviewer" in capabilities.detail


def test_doctor_reports_anthropic_vision_ready(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_KEY_VAR, "test-value")
    config = _config(tmp_path, api_format="anthropic")
    config = config.model_copy(
        update={
            "providers": [
                provider.model_copy(update={"supports_vision": True})
                for provider in config.providers
            ],
            "roles": {
                **config.roles,
                Role.VISION: RoleConfig(provider_id="local", model="vision-model"),
            },
        }
    )

    assert vision_available(config) == (True, "ready")

    report = doctor(config, tmp_path / "out", no_probe=True)

    capabilities = next(check for check in report.checks if check.name == "capabilities")
    vision = next(check for check in report.checks if check.name == "vision")
    assert report.ok
    assert capabilities.ok is True
    assert "prompt-embedded JSON" in capabilities.detail
    assert vision.ok is True
    assert "vision role ready" in vision.detail
    assert "local/vision-model" in vision.detail


def test_anthropic_inspector_reports_that_the_transport_cannot_call_tools(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path, api_format="anthropic", supports_tools=True)
    config = config.model_copy(
        update={
            "roles": {
                **config.roles,
                Role.INSPECTOR: RoleConfig(provider_id="local", model="test-model"),
            }
        }
    )

    assert tool_loop_role(config, allow_exec=True) == (None, "provider_cannot_call_tools")
    assert inspector_available(config, allow_exec=True) == (
        False,
        "provider_cannot_call_tools",
    )

    report = doctor(config, tmp_path / "out", no_probe=True)
    execution = next(check for check in report.checks if check.name == "execution")
    assert execution.ok is True
    assert "provider_cannot_call_tools" in execution.detail


def test_anthropic_inspector_falls_back_to_a_tool_capable_reviewer(
    tmp_path: Path,
) -> None:
    config = _tooled(_config(tmp_path))
    config = config.model_copy(
        update={
            "providers": [
                *config.providers,
                ProviderConfig(
                    id="claude",
                    base_url="https://claude.example/v1",
                    api_key_env=_KEY_VAR,
                    api_format="anthropic",
                    supports_json=True,
                    supports_tools=True,
                    max_context=8192,
                ),
            ],
            "roles": {
                **config.roles,
                Role.INSPECTOR: RoleConfig(provider_id="claude", model="claude-test"),
            },
        }
    )

    assert tool_loop_role(config, allow_exec=True) == (Role.REVIEWER, "reviewer_fallback")
    assert inspector_available(config, allow_exec=True) == (True, "reviewer_fallback")
