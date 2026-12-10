"""Configuration loading, validation, home expansion, and hashing."""

from __future__ import annotations

from pathlib import Path

import pytest

from aivony.service import ConfigError, config_hash, load_app_config, validate_app_config
from aivony.types import AppConfig, Caps, ProviderConfig, Role, RoleConfig

_VALID_CONFIG = """
default_provider = "local"
data_root = "~/aivony-test-data"
out_root = "~/aivony-test-out"
manifest_path = "~/aivony-test-data/sources.csv"
execution_policy = "disabled"
vision_enabled = true

[[providers]]
id = "local"
base_url = "http://127.0.0.1:1234/v1"
api_key_env = "AIVONY_LOCAL_KEY"
tier = "free"
supports_json = true
max_context = 8192

[roles.reviewer]
provider_id = "local"
model = "local-model"

[roles.extractor]
provider_id = "local"
model = "local-model"

[caps]
claims_per_paper = 9
preview_chars = 1200

[budget]
max_requests = 7
budget_usd = 0.5
"""


def _write_config(tmp_path: Path, text: str) -> Path:
    """Write a TOML configuration and return its path."""
    path = tmp_path / "config.toml"
    _ = path.write_text(text, encoding="utf-8")
    return path


def test_load_app_config_maps_every_section(tmp_path: Path) -> None:
    path = _write_config(tmp_path, _VALID_CONFIG)

    config = load_app_config(path)

    assert [provider.id for provider in config.providers] == ["local"]
    assert config.default_provider == "local"
    assert config.roles[Role.REVIEWER].model == "local-model"
    assert config.roles[Role.EXTRACTOR].provider_id == "local"
    assert config.caps.claims_per_paper == 9
    assert config.caps.preview_chars == 1200
    assert config.caps.preview_rows == 5
    assert config.budget.max_requests == 7
    assert config.budget.budget_usd == pytest.approx(0.5)
    assert config.execution_policy == "disabled"
    assert config.vision_enabled is True
    assert config.data_root == str(Path.home() / "aivony-test-data")
    assert config.out_root == str(Path.home() / "aivony-test-out")
    assert config.manifest_path == str(Path.home() / "aivony-test-data" / "sources.csv")


def test_legacy_provider_config_defaults_to_json_object_mode(tmp_path: Path) -> None:
    config = load_app_config(_write_config(tmp_path, _VALID_CONFIG))

    assert config.providers[0].supports_json_schema is False


def test_provider_config_parses_the_strict_schema_flag(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace(
        "supports_json = true",
        "supports_json = true\nsupports_json_schema = true",
        1,
    )
    config = load_app_config(_write_config(tmp_path, text))

    assert config.providers[0].supports_json is True
    assert config.providers[0].supports_json_schema is True


def test_config_parses_rate_limits_and_too_long_threshold(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace(
        "max_context = 8192",
        "max_context = 8192\nrpm = 60\ntpm = 90000\nrpd = 1000",
        1,
    ).replace(
        "vision_enabled = true",
        "vision_enabled = true\ntoo_long_threshold = 0.75",
        1,
    )
    config = load_app_config(_write_config(tmp_path, text))

    provider = config.providers[0]
    assert provider.rpm == 60
    assert provider.tpm == 90000
    assert provider.rpd == 1000
    assert config.too_long_threshold == pytest.approx(0.75)


def test_config_rejects_an_out_of_range_too_long_threshold(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace(
        "vision_enabled = true",
        "vision_enabled = true\ntoo_long_threshold = 1.5",
        1,
    )

    with pytest.raises(ConfigError) as raised:
        load_app_config(_write_config(tmp_path, text))

    assert "too_long_threshold" in raised.value.problem
    assert "0.9" in raised.value.fix


def test_load_app_config_uses_aivony_config_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write_config(tmp_path, _VALID_CONFIG)
    monkeypatch.setenv("AIVONY_CONFIG", str(path))

    config = load_app_config()

    assert config.default_provider == "local"


def test_load_app_config_missing_file_returns_defaults(tmp_path: Path) -> None:
    config = load_app_config(tmp_path / "absent.toml")

    assert config.providers == []
    assert config.roles == {}
    assert config.caps == Caps()
    assert config.execution_policy == "disabled"
    assert config.vision_enabled is False


def test_config_hash_is_stable_and_sensitive(tmp_path: Path) -> None:
    path = _write_config(tmp_path, _VALID_CONFIG)
    first = config_hash(load_app_config(path))
    second = config_hash(load_app_config(path))

    modified = _write_config(
        tmp_path, _VALID_CONFIG.replace("claims_per_paper = 9", "claims_per_paper = 8")
    )
    changed = config_hash(load_app_config(modified))

    assert first == second
    assert first != changed
    assert len(first) == 64


def test_config_hash_ignores_role_insertion_order() -> None:
    provider = ProviderConfig(
        id="p",
        base_url="http://127.0.0.1:1/v1",
        api_key_env="AIVONY_TEST_KEY",
    )
    first = AppConfig(
        providers=[provider],
        roles={
            Role.REVIEWER: RoleConfig(provider_id="p", model="m"),
            Role.EXTRACTOR: RoleConfig(provider_id="p", model="m"),
        },
    )
    second = AppConfig(
        providers=[provider],
        roles={
            Role.EXTRACTOR: RoleConfig(provider_id="p", model="m"),
            Role.REVIEWER: RoleConfig(provider_id="p", model="m"),
        },
    )

    assert config_hash(first) == config_hash(second)


def test_validate_app_config_accepts_consistent_config(tmp_path: Path) -> None:
    config = load_app_config(_write_config(tmp_path, _VALID_CONFIG))

    assert validate_app_config(config) == []


def test_validate_app_config_reports_unknown_role_provider(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace('provider_id = "local"\nmodel', 'provider_id = "missing"\nmodel')
    config = load_app_config(_write_config(tmp_path, text))

    messages = validate_app_config(config)

    assert any("role 'reviewer'" in message and "missing" in message for message in messages)


def test_validate_app_config_reports_unknown_default_provider(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace('default_provider = "local"', 'default_provider = "nowhere"')
    config = load_app_config(_write_config(tmp_path, text))

    messages = validate_app_config(config)

    assert any("default_provider 'nowhere'" in message for message in messages)


def test_validate_app_config_rejects_non_positive_caps() -> None:
    config = AppConfig(caps=Caps(claims_per_paper=0, preview_rows=-1))

    messages = validate_app_config(config)

    assert any("caps.claims_per_paper" in message for message in messages)
    assert any("caps.preview_rows" in message for message in messages)


def test_validate_app_config_accepts_a_low_claims_cap() -> None:
    one = AppConfig(caps=Caps(claims_per_paper=1))
    four = AppConfig(caps=Caps(claims_per_paper=4))
    default = AppConfig(caps=Caps())

    assert validate_app_config(one) == []
    assert validate_app_config(four) == []
    assert validate_app_config(default) == []
    assert default.caps.claims_per_paper == 12


def test_validate_app_config_reports_unresolvable_root(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-directory"
    _ = blocker.write_text("blocked\n", encoding="utf-8")
    config = AppConfig(data_root=str(blocker / "child"))

    messages = validate_app_config(config)

    assert any("data root" in message and "not a directory" in message for message in messages)


def test_invalid_toml_raises_config_error(tmp_path: Path) -> None:
    path = _write_config(tmp_path, "default_provider = [unclosed\n")

    with pytest.raises(ConfigError) as raised:
        _ = load_app_config(path)

    assert raised.value.exit_code == 2
    assert "invalid TOML" in raised.value.problem
    assert raised.value.fix


def test_config_parses_the_optional_inspector_role(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace(
        "max_context = 8192",
        "max_context = 8192\nsupports_tools = true",
        1,
    ).replace(
        '[roles.extractor]\nprovider_id = "local"\nmodel = "local-model"',
        '[roles.extractor]\nprovider_id = "local"\nmodel = "local-model"\n\n'
        '[roles.inspector]\nprovider_id = "local"\nmodel = "local-model"',
        1,
    )
    config = load_app_config(_write_config(tmp_path, text))

    assert config.providers[0].supports_tools is True
    assert config.roles[Role.INSPECTOR].model == "local-model"


def test_legacy_provider_config_defaults_to_the_openai_api_format(tmp_path: Path) -> None:
    config = load_app_config(_write_config(tmp_path, _VALID_CONFIG))

    assert config.providers[0].api_format == "openai"


def test_provider_config_parses_the_anthropic_api_format(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace(
        "max_context = 8192",
        'max_context = 8192\napi_format = "anthropic"',
        1,
    )
    config = load_app_config(_write_config(tmp_path, text))

    assert config.providers[0].api_format == "anthropic"


def test_config_rejects_an_unknown_api_format(tmp_path: Path) -> None:
    text = _VALID_CONFIG.replace(
        "max_context = 8192",
        'max_context = 8192\napi_format = "grpc"',
        1,
    )

    with pytest.raises(ConfigError) as raised:
        load_app_config(_write_config(tmp_path, text))

    assert "api_format" in raised.value.problem
    assert "openai" in raised.value.problem
    assert "anthropic" in raised.value.problem


@pytest.mark.parametrize(
    ("flag", "detail"),
    [
        ("supports_tools", "does not support tool calls"),
        ("supports_json_schema", "no strict response_format"),
    ],
)
def test_validate_app_config_rejects_unsupported_anthropic_capabilities(
    flag: str,
    detail: str,
) -> None:
    # The provider is deliberately unassigned: the wire format itself cannot
    # honor the flag, so the problem must be reported before a role uses it.
    provider = ProviderConfig(
        id="claude",
        base_url="https://claude.example/v1",
        api_key_env="AIVONY_ANTHROPIC_KEY",
        api_format="anthropic",
    ).model_copy(update={flag: True})
    config = AppConfig(providers=[provider])

    messages = validate_app_config(config)

    assert any(
        "provider 'claude'" in message
        and "anthropic" in message
        and flag in message
        and detail in message
        for message in messages
    )


def test_validate_app_config_accepts_a_safe_anthropic_provider() -> None:
    provider = ProviderConfig(
        id="claude",
        base_url="https://claude.example/v1",
        api_key_env="AIVONY_ANTHROPIC_KEY",
        api_format="anthropic",
        supports_json=True,
        supports_json_schema=False,
        supports_tools=False,
    )

    assert validate_app_config(AppConfig(providers=[provider])) == []
