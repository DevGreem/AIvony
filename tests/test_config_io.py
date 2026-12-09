"""Configuration text IO: path resolution, validation, atomic writes, reset."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from aivony.service import ConfigError, config_io
from aivony.service.config_io import (
    DefaultConfigStore,
    config_to_toml,
    example_config_text,
    export_config_text,
    import_config_text,
    load_config_text,
    parse_config_text,
    reset_config,
    resolve_config_file,
    save_config_text,
)
from aivony.types import AppConfig, Budget, Caps, ProviderConfig, Role, RoleConfig

_VALID_TEXT = """
default_provider = "local"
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

[caps]
claims_per_paper = 9

[budget]
max_requests = 7
budget_usd = 0.5
"""

_BROKEN_TOML = "default_provider = [unclosed\n"
_UNKNOWN_ROLE = _VALID_TEXT.replace(
    'provider_id = "local"\nmodel', 'provider_id = "missing"\nmodel'
)
_BAD_CAP = _VALID_TEXT.replace("claims_per_paper = 9", "claims_per_paper = 0")


@pytest.fixture
def config_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point ``AIVONY_CONFIG`` at a file whose parent does not exist yet."""
    path = tmp_path / "cfg" / "config.toml"
    monkeypatch.setenv("AIVONY_CONFIG", str(path))
    return path


def _full_config(tmp_path: Path) -> AppConfig:
    """Build an AppConfig that exercises every serialized section."""
    provider = ProviderConfig(
        id="local",
        base_url="http://127.0.0.1:1234/v1",
        api_key_env="AIVONY_LOCAL_KEY",
        tier="free",
        supports_vision=True,
        supports_json=True,
        supports_json_schema=True,
        supports_tools=True,
        max_context=8192,
        max_output_tokens=4096,
        rpm=60,
        tpm=90000,
        rpd=1000,
    )
    return AppConfig(
        providers=[provider],
        roles={
            Role.REVIEWER: RoleConfig(provider_id="local", model="local-model"),
            Role.EXTRACTOR: RoleConfig(provider_id="local"),
        },
        default_provider="local",
        caps=Caps(claims_per_paper=9),
        budget=Budget(max_requests=7, budget_usd=0.5, deadline_seconds=60),
        data_root=str(tmp_path / "data"),
        out_root=str(tmp_path / "out"),
        manifest_path=str(tmp_path / "data" / "sources.csv"),
        execution_policy="disabled",
        vision_enabled=True,
        too_long_threshold=0.75,
    )


def test_resolve_config_file_prefers_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit = tmp_path / "explicit.toml"
    monkeypatch.setenv("AIVONY_CONFIG", str(explicit))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert resolve_config_file() == explicit


def test_resolve_config_file_falls_back_to_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.delenv("AIVONY_CONFIG", raising=False)
    monkeypatch.setenv("HOME", str(home))

    assert resolve_config_file() == home / ".aivony" / "config.toml"


def test_load_config_text_reads_an_existing_file(config_path: Path) -> None:
    config_path.parent.mkdir(parents=True)
    _ = config_path.write_text('default_provider = "local"\n', encoding="utf-8")

    assert load_config_text() == 'default_provider = "local"\n'


def test_load_config_text_falls_back_to_the_example(config_path: Path) -> None:
    assert not config_path.exists()

    text = load_config_text()

    assert text == example_config_text()
    assert "[[providers]]" in text


def test_config_to_toml_round_trips_a_full_config(tmp_path: Path) -> None:
    config = _full_config(tmp_path)

    text = config_to_toml(config)
    restored = parse_config_text(text)

    assert restored == config
    assert "[caps]" in text
    assert "[budget]" in text
    assert "[roles.reviewer]" in text
    assert "[[providers]]" in text
    assert "None" not in text


def test_provider_capabilities_and_limits_round_trip() -> None:
    config = AppConfig(
        providers=[
            ProviderConfig(
                id="local",
                base_url="http://127.0.0.1:1234/v1",
                api_key_env="AIVONY_LOCAL_KEY",
                supports_json_schema=True,
                supports_tools=True,
                max_output_tokens=2048,
                rpm=60,
                tpm=90000,
                rpd=1000,
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="local", model="m")},
        default_provider="local",
        vision_enabled=True,
    )

    text = config_to_toml(config)
    restored = parse_config_text(text)

    assert "supports_json_schema = true" in text
    assert "supports_tools = true" in text
    assert "max_output_tokens = 2048" in text
    assert "rpm = 60" in text
    assert "tpm = 90000" in text
    assert "rpd = 1000" in text
    assert "vision_enabled = true" in text
    provider = restored.providers[0]
    assert provider.supports_json_schema is True
    assert provider.supports_tools is True
    assert provider.max_output_tokens == 2048
    assert provider.rpm == 60
    assert provider.tpm == 90000
    assert provider.rpd == 1000
    assert restored.vision_enabled is True


def test_save_sets_private_file_and_parent_modes(config_path: Path) -> None:
    _ = save_config_text(_VALID_TEXT)

    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700


def test_save_tightens_an_existing_parent(config_path: Path) -> None:
    config_path.parent.mkdir(parents=True)
    os.chmod(config_path.parent, 0o755)

    _ = save_config_text(_VALID_TEXT)

    assert stat.S_IMODE(config_path.parent.stat().st_mode) == 0o700


def test_save_replaces_the_previous_document(config_path: Path) -> None:
    _ = save_config_text(_VALID_TEXT)
    new_text = _VALID_TEXT.replace("claims_per_paper = 9", "claims_per_paper = 8")

    config = save_config_text(new_text)

    assert config.caps.claims_per_paper == 8
    assert config_path.read_text(encoding="utf-8") == new_text


@pytest.mark.parametrize(
    "broken",
    [_BROKEN_TOML, _UNKNOWN_ROLE, _BAD_CAP],
    ids=["invalid-toml", "unknown-role-provider", "non-positive-cap"],
)
def test_invalid_save_keeps_the_previous_bytes(config_path: Path, broken: str) -> None:
    _ = save_config_text(_VALID_TEXT)
    before = config_path.read_bytes()

    with pytest.raises(ConfigError) as raised:
        _ = save_config_text(broken)

    error = raised.value
    assert error.problem
    assert error.cause
    assert error.fix
    assert config_path.read_bytes() == before


def test_import_validates_and_saves(config_path: Path) -> None:
    config = import_config_text(_VALID_TEXT)

    assert config.default_provider == "local"
    assert config_path.read_text(encoding="utf-8") == _VALID_TEXT


def test_import_invalid_keeps_the_previous_document(config_path: Path) -> None:
    _ = import_config_text(_VALID_TEXT)
    before = config_path.read_bytes()

    with pytest.raises(ConfigError):
        _ = import_config_text(_UNKNOWN_ROLE)

    assert config_path.read_bytes() == before


def test_export_is_canonical_and_does_not_write(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = save_config_text(_VALID_TEXT)
    before = config_path.read_bytes()
    monkeypatch.setenv("AIVONY_LOCAL_KEY", "sk-test-secret")

    exported = export_config_text(_VALID_TEXT)

    assert config_path.read_bytes() == before
    assert "sk-test-secret" not in exported
    assert "None" not in exported
    assert parse_config_text(exported).default_provider == "local"
    assert export_config_text(exported) == exported


def test_reset_backs_up_the_previous_document(config_path: Path) -> None:
    _ = save_config_text(_VALID_TEXT)
    previous = config_path.read_text(encoding="utf-8")

    new_text = reset_config()

    backups = sorted(config_path.parent.glob(f"{config_path.name}.bak-*"))
    assert len(backups) == 1
    backup = backups[0]
    assert backup.read_text(encoding="utf-8") == previous
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert new_text == example_config_text()
    assert config_path.read_text(encoding="utf-8") == new_text
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600


def test_reset_without_a_file_writes_the_example(config_path: Path) -> None:
    assert not config_path.exists()

    new_text = reset_config()

    assert config_path.read_text(encoding="utf-8") == new_text
    assert new_text == example_config_text()
    assert list(config_path.parent.glob(f"{config_path.name}.bak-*")) == []


def test_example_falls_back_to_the_default_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_module = tmp_path / "fake" / "src" / "aivony" / "service" / "config_io.py"
    monkeypatch.setattr(config_io, "__file__", str(fake_module))

    text = example_config_text()

    assert text == config_to_toml(AppConfig())
    assert text == example_config_text()


def test_default_config_store_delegates(config_path: Path) -> None:
    store = DefaultConfigStore()

    assert store.path() == str(config_path)
    assert store.load_text() == example_config_text()
    assert store.example_text() == example_config_text()
    assert store.save_text(_VALID_TEXT) is None
    assert store.load_text() == _VALID_TEXT
    assert store.export_text(_VALID_TEXT) == config_to_toml(parse_config_text(_VALID_TEXT))
    assert store.import_text(_VALID_TEXT) is None
    assert store.load_text() == _VALID_TEXT

    new_text = store.reset()

    assert new_text == example_config_text()
    assert store.load_text() == new_text


def test_config_error_carries_problem_cause_and_fix() -> None:
    with pytest.raises(ConfigError) as raised:
        _ = parse_config_text(_BROKEN_TOML)

    error = raised.value
    assert "invalid TOML" in error.problem
    assert error.cause
    assert error.fix
    assert error.exit_code == 2
