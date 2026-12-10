"""Tests for provider loading, role precedence, keys, and capability checks."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest

from aivony.llm.providers import (
    ProviderConfigError,
    ProviderKeyError,
    load_provider_section,
    resolve_provider,
    validate_capabilities,
)
from aivony.types import AppConfig, ProviderConfig, Role, RoleConfig

TOML_CONFIG = """
default_provider = "beta"

[[providers]]
id = "alpha"
base_url = "https://alpha.example/v1"
api_key_env = "TEST_ALPHA_KEY"
supports_json = true
max_context = 8000

[[providers]]
id = "beta"
base_url = "https://beta.example/v1"
api_key_env = "TEST_BETA_KEY"
supports_json = false
max_context = 4000

[roles.reviewer]
provider_id = "alpha"
model = "alpha-reviewer"

[roles.extractor]
provider_id = "beta"
"""


def _provider(
    provider_id: str,
    *,
    api_key_env: str | None = None,
    api_format: Literal["openai", "anthropic"] = "openai",
    supports_json: bool = True,
    supports_json_schema: bool = False,
    supports_tools: bool = False,
    max_context: int = 8000,
    max_output_tokens: int | None = None,
) -> ProviderConfig:
    return ProviderConfig(
        id=provider_id,
        base_url=f"https://{provider_id}.example/v1",
        api_key_env=api_key_env if api_key_env is not None else f"TEST_{provider_id.upper()}_KEY",
        api_format=api_format,
        supports_json=supports_json,
        supports_json_schema=supports_json_schema,
        supports_tools=supports_tools,
        max_context=max_context,
        max_output_tokens=max_output_tokens,
    )


def _config(
    *,
    default_provider: str | None = None,
    roles: dict[Role, RoleConfig] | None = None,
    providers: list[ProviderConfig] | None = None,
) -> AppConfig:
    return AppConfig(
        providers=providers if providers is not None else [_provider("alpha"), _provider("beta")],
        roles=roles if roles is not None else {},
        default_provider=default_provider,
    )


def test_load_provider_section_from_explicit_path(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(TOML_CONFIG, encoding="utf-8")

    section = load_provider_section(config_path)

    assert [provider.id for provider in section.providers] == ["alpha", "beta"]
    assert section.roles[Role.REVIEWER].provider_id == "alpha"
    assert section.roles[Role.REVIEWER].model == "alpha-reviewer"
    assert section.roles[Role.EXTRACTOR].provider_id == "beta"
    assert section.default_provider == "beta"
    # A legacy config without the flag keeps the safe JSON-object default.
    assert section.providers[0].supports_json_schema is False
    assert section.providers[1].supports_json_schema is False


def test_load_provider_section_parses_the_strict_flag(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    _ = config_path.write_text(
        TOML_CONFIG.replace(
            "supports_json = true", "supports_json = true\nsupports_json_schema = true", 1
        ),
        encoding="utf-8",
    )

    section = load_provider_section(config_path)

    assert section.providers[0].supports_json_schema is True
    assert section.providers[1].supports_json_schema is False


def test_load_provider_section_missing_file_is_empty(tmp_path: Path) -> None:
    section = load_provider_section(tmp_path / "absent.toml")

    assert section.providers == []
    assert section.roles == {}
    assert section.default_provider is None


def test_load_provider_section_uses_environment_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(TOML_CONFIG, encoding="utf-8")
    monkeypatch.setenv("AIVONY_CONFIG", str(config_path))

    section = load_provider_section()

    assert [provider.id for provider in section.providers] == ["alpha", "beta"]


def test_load_provider_section_rejects_unknown_role(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[roles.writer]
provider_id = "alpha"
""",
        encoding="utf-8",
    )

    with pytest.raises(ProviderConfigError, match="writer"):
        load_provider_section(config_path)


def test_load_provider_section_does_not_echo_forbidden_secret_values(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[[providers]]
id = "alpha"
base_url = "https://alpha.example/v1"
api_key_env = "TEST_ALPHA_KEY"
api_key = "sk-should-not-appear"
""",
        encoding="utf-8",
    )

    with pytest.raises(ProviderConfigError) as excinfo:
        load_provider_section(config_path)

    assert "sk-should-not-appear" not in str(excinfo.value)
    assert "api_key" in str(excinfo.value)


def test_load_provider_section_rejects_duplicate_provider(tmp_path: Path) -> None:
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        """
[[providers]]
id = "alpha"
base_url = "https://alpha.example/v1"
api_key_env = "TEST_ALPHA_KEY"

[[providers]]
id = "alpha"
base_url = "https://alpha-two.example/v1"
api_key_env = "TEST_ALPHA_TWO_KEY"
""",
        encoding="utf-8",
    )

    with pytest.raises(ProviderConfigError, match="duplicate provider id 'alpha'"):
        load_provider_section(config_path)


def test_explicit_override_beats_role_and_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_ALPHA_KEY", "alpha-key")
    monkeypatch.setenv("TEST_BETA_KEY", "beta-key")
    config = _config(
        default_provider="alpha",
        roles={Role.REVIEWER: RoleConfig(provider_id="beta", model="beta-model")},
    )

    resolved = resolve_provider(config, Role.REVIEWER, override="alpha")

    assert resolved.provider.id == "alpha"
    assert resolved.api_key == "alpha-key"


def test_role_provider_beats_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_ALPHA_KEY", "alpha-key")
    monkeypatch.setenv("TEST_BETA_KEY", "beta-key")
    config = _config(
        default_provider="beta",
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="alpha-model")},
    )

    resolved = resolve_provider(config, Role.REVIEWER)

    assert resolved.provider.id == "alpha"
    assert resolved.model == "alpha-model"


def test_default_provider_is_used_without_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_BETA_KEY", "beta-key")
    config = _config(default_provider="beta")

    resolved = resolve_provider(config, Role.SUMMARIZER)

    assert resolved.provider.id == "beta"
    assert resolved.model == ""


def test_environment_provider_is_the_last_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_ALPHA_KEY", "alpha-key")
    monkeypatch.setenv("AIVONY_PROVIDER", "alpha")
    config = _config()

    resolved = resolve_provider(config, Role.CLASSIFIER)

    assert resolved.provider.id == "alpha"


def test_unknown_provider_is_reported_with_the_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_ALPHA_KEY", "alpha-key")
    config = _config(
        roles={Role.REVIEWER: RoleConfig(provider_id="ghost", model="ghost-model")},
    )

    with pytest.raises(ProviderConfigError, match="unknown provider 'ghost'") as excinfo:
        resolve_provider(config, Role.REVIEWER)

    assert "reviewer" in str(excinfo.value)


def test_missing_provider_names_the_role_and_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("AIVONY_PROVIDER", raising=False)
    config = _config()

    with pytest.raises(ProviderConfigError, match="no provider configured") as excinfo:
        resolve_provider(config, Role.REVIEWER)

    message = str(excinfo.value)
    assert "reviewer" in message
    assert "AIVONY_PROVIDER" in message


def test_key_comes_from_the_named_environment_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_ALPHA_KEY", "sk-alpha-secret")
    config = _config(roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")})

    resolved = resolve_provider(config, Role.REVIEWER)

    assert resolved.api_key == "sk-alpha-secret"
    assert "sk-alpha-secret" not in repr(resolved)
    assert "sk-alpha-secret" not in str(resolved)


def test_missing_key_names_the_variable_and_role(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TEST_ALPHA_KEY", raising=False)
    config = _config(roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")})

    with pytest.raises(ProviderKeyError) as excinfo:
        resolve_provider(config, Role.REVIEWER)

    error = excinfo.value
    assert error.variable == "TEST_ALPHA_KEY"
    assert error.provider_id == "alpha"
    assert error.role is Role.REVIEWER
    assert "TEST_ALPHA_KEY" in str(error)
    assert "reviewer" in str(error)


def test_validate_capabilities_flags_missing_json() -> None:
    config = _config(
        providers=[_provider("alpha", supports_json=False)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "supports_json" in messages[0]
    assert "reviewer" in messages[0]
    assert "alpha" in messages[0]


def test_validate_capabilities_flags_missing_model() -> None:
    config = _config(
        providers=[_provider("alpha", supports_json=True)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "role 'reviewer' has no model" in messages[0]
    assert "roles.reviewer.model" in messages[0]
    assert "alpha" in messages[0]


def test_validate_capabilities_flags_missing_model_with_default_provider() -> None:
    config = _config(providers=[_provider("alpha")], default_provider="alpha")

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "role 'reviewer' has no model" in messages[0]
    assert "roles.reviewer.model" in messages[0]


def test_validate_capabilities_accepts_a_role_with_a_model() -> None:
    config = _config(
        providers=[_provider("alpha")],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )

    assert validate_capabilities(config, [Role.REVIEWER]) == []


def test_validate_capabilities_reports_json_object_mode_as_informational() -> None:
    config = _config(
        providers=[_provider("alpha", supports_json_schema=False)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )
    details: list[str] = []

    messages = validate_capabilities(config, [Role.REVIEWER], details)

    assert messages == []
    assert details == ["role 'reviewer' uses json_object via provider 'alpha'"]


def test_validate_capabilities_reports_strict_mode_as_informational() -> None:
    config = _config(
        providers=[_provider("alpha", supports_json_schema=True)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )
    details: list[str] = []

    messages = validate_capabilities(config, [Role.REVIEWER], details)

    assert messages == []
    assert details == ["role 'reviewer' uses strict json_schema via provider 'alpha'"]


def test_validate_capabilities_strict_flag_does_not_replace_supports_json() -> None:
    config = _config(
        providers=[_provider("alpha", supports_json=False, supports_json_schema=True)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "supports_json" in messages[0]


def test_validate_capabilities_accepts_a_valid_setup() -> None:
    config = _config(
        providers=[_provider("alpha")],
        default_provider="alpha",
        roles={
            Role.REVIEWER: RoleConfig(provider_id="alpha", model="m"),
            Role.CLASSIFIER: RoleConfig(provider_id="alpha", model="m"),
        },
    )

    assert validate_capabilities(config, [Role.REVIEWER, Role.CLASSIFIER]) == []


def test_validate_capabilities_reports_unknown_provider() -> None:
    config = _config(
        providers=[_provider("alpha")],
        roles={Role.REVIEWER: RoleConfig(provider_id="ghost", model="m")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "ghost" in messages[0]
    assert "reviewer" in messages[0]


def test_validate_capabilities_reports_context_problems() -> None:
    providers = [
        _provider("alpha", max_context=0),
        _provider("beta", max_context=100, max_output_tokens=200),
    ]
    config = _config(
        providers=providers,
        roles={
            Role.REVIEWER: RoleConfig(provider_id="alpha", model="m"),
            Role.EXTRACTOR: RoleConfig(provider_id="beta", model="m"),
        },
    )

    messages = validate_capabilities(config, [Role.REVIEWER, Role.EXTRACTOR])

    assert len(messages) == 2
    assert "max_context" in messages[0]
    assert "max_output_tokens" in messages[1]


def test_validate_capabilities_rejects_anthropic_without_json() -> None:
    config = _config(
        providers=[_provider("alpha", api_format="anthropic", supports_json=False)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "supports_json" in messages[0]
    assert "alpha" in messages[0]
    assert "reviewer" in messages[0]


def test_validate_capabilities_rejects_strict_schema_on_anthropic() -> None:
    config = _config(
        providers=[_provider("alpha", api_format="anthropic", supports_json_schema=True)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "supports_json_schema" in messages[0]
    assert "Messages API" in messages[0]
    assert "set supports_json_schema = false" in messages[0]
    assert "alpha" in messages[0]
    assert "reviewer" in messages[0]


def test_validate_capabilities_rejects_tools_on_anthropic() -> None:
    config = _config(
        providers=[_provider("alpha", api_format="anthropic", supports_tools=True)],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )

    messages = validate_capabilities(config, [Role.REVIEWER])

    assert len(messages) == 1
    assert "supports_tools" in messages[0]
    assert "not supported" in messages[0]
    assert "OpenAI-compatible" in messages[0]
    assert "alpha" in messages[0]
    assert "reviewer" in messages[0]


def test_validate_capabilities_accepts_a_valid_anthropic_provider() -> None:
    config = _config(
        providers=[_provider("alpha", api_format="anthropic")],
        roles={Role.REVIEWER: RoleConfig(provider_id="alpha", model="m")},
    )
    details: list[str] = []

    messages = validate_capabilities(config, [Role.REVIEWER], details)

    assert messages == []
    assert details == ["role 'reviewer' uses prompt-embedded JSON via provider 'alpha'"]
