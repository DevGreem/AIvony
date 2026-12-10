"""Application configuration: TOML loading, validation, and a stable hash.

The file never holds secrets. Provider sections come from
:func:`aivony.llm.load_provider_section` so the gateway and the service read
the same registry; this module adds caps, budget, roots, execution policy, and
the vision flag, expands ``~``, and rejects inconsistent documents with a
``ConfigError`` instead of a stack trace.
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from pathlib import Path
from typing import Any, cast

from pydantic import ValidationError

from aivony.llm import ProviderConfigError, load_provider_section
from aivony.llm.providers import ENV_CONFIG
from aivony.types import AppConfig, Budget, Caps

from .errors import ConfigError

DEFAULT_CONFIG_RELATIVE: Path = Path(".aivony") / "config.toml"

# Root fields that must be expandable and point at a usable location.
_ROOT_FIELDS: tuple[tuple[str, str], ...] = (
    ("data_root", "data root"),
    ("out_root", "output root"),
    ("manifest_path", "manifest path"),
)


def resolve_config_path(path: str | Path | None = None) -> Path:
    """Resolve the configuration path: explicit, ``AIVONY_CONFIG``, then home."""
    if path is not None:
        return Path(path).expanduser()
    env_path = os.environ.get(ENV_CONFIG, "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / DEFAULT_CONFIG_RELATIVE


def load_app_config(path: str | Path | None = None) -> AppConfig:
    """Load the effective application configuration.

    A missing file yields defaults (empty provider registry, default caps and
    budget) so the CLI can report an actionable preflight instead of crashing.

    Raises:
        ConfigError: if the file cannot be read, is not valid TOML, or a
            section has the wrong shape or value.
    """
    config_path = resolve_config_path(path)
    try:
        section = load_provider_section(config_path)
    except ProviderConfigError as error:
        raise ConfigError(
            str(error),
            cause=f"the configuration file '{config_path}' is not valid",
            fix="fix the TOML entries or copy config.example.toml and edit it",
        ) from None

    document = _load_document(config_path)
    caps = _load_caps(document.get("caps"), config_path)
    budget = _load_budget(document.get("budget"), config_path)

    data_root = _optional_string(document, "data_root", config_path)
    out_root = _optional_string(document, "out_root", config_path)
    manifest_path = _optional_string(document, "manifest_path", config_path)
    execution_policy = _optional_string(document, "execution_policy", config_path) or "disabled"
    vision_enabled = _boolean(document, "vision_enabled", config_path)
    too_long_threshold = _optional_float(
        document,
        "too_long_threshold",
        config_path,
        default=0.9,
    )

    return AppConfig(
        providers=section.providers,
        roles=dict(section.roles),
        default_provider=section.default_provider,
        caps=caps,
        budget=budget,
        data_root=None if data_root is None else str(Path(data_root).expanduser()),
        out_root=None if out_root is None else str(Path(out_root).expanduser()),
        manifest_path=None if manifest_path is None else str(Path(manifest_path).expanduser()),
        execution_policy=execution_policy,
        vision_enabled=vision_enabled,
        too_long_threshold=too_long_threshold,
    )


def validate_app_config(config: AppConfig) -> list[str]:
    """Return actionable configuration problems; an empty list means valid.

    The checks cover the three contract invariants: every role (and the
    default) names a known provider, every cap is positive, and every
    configured root can be created or read. ``claims_per_paper`` may be as low
    as 1: the extractor accepts any positive number of verified claims.
    """
    messages: list[str] = []
    provider_ids = {provider.id for provider in config.providers}

    default_provider = config.default_provider
    if (
        default_provider is not None
        and default_provider.strip()
        and default_provider.strip() not in provider_ids
    ):
        messages.append(
            f"default_provider '{default_provider}' is not a configured provider; "
            f'add a [[providers]] entry with id = "{default_provider}"'
        )

    for role in sorted(config.roles, key=lambda item: item.value):
        provider_id = config.roles[role].provider_id.strip()
        if provider_id and provider_id not in provider_ids:
            messages.append(
                f"role '{role.value}' references unknown provider '{provider_id}'; "
                f'add a [[providers]] entry with id = "{provider_id}" or fix roles.{role.value}'
            )

    for provider in config.providers:
        if provider.api_format != "anthropic":
            continue
        if provider.supports_tools:
            messages.append(
                f"provider '{provider.id}' uses api_format = \"anthropic\", which does "
                "not support tool calls; set supports_tools = false or use an "
                "OpenAI-compatible provider"
            )
        if provider.supports_json_schema:
            messages.append(
                f"provider '{provider.id}' uses api_format = \"anthropic\", which has no "
                "strict response_format (json_schema); set supports_json_schema = false"
            )

    for name, value in _caps_values(config.caps):
        if value <= 0:
            messages.append(f"caps.{name} is {value}; every cap must be greater than zero")

    for field_name, label in _ROOT_FIELDS:
        value = getattr(config, field_name)
        if not isinstance(value, str) or not value.strip():
            continue
        reason = _unresolvable_reason(value)
        if reason is not None:
            messages.append(f"{label} '{value}' is not resolvable: {reason}")

    # Preserve first-seen order while dropping duplicates.
    return list(dict.fromkeys(messages))


def config_hash(config: AppConfig) -> str:
    """Hash the effective configuration with canonical JSON."""
    payload = json.dumps(
        config.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_document(path: Path) -> dict[str, object]:
    """Read the TOML document, returning an empty mapping when absent."""
    if not path.is_file():
        return {}
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConfigError(
            f"cannot read configuration file '{path}': {error}",
            cause="the file exists but is not readable",
            fix="check the file permissions or point AIVONY_CONFIG at a readable file",
        ) from None
    try:
        document = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(
            f"invalid TOML in '{path}': {error}",
            cause="the configuration file is not valid TOML",
            fix="copy config.example.toml and edit it, or run a TOML linter",
        ) from None
    return document


def _load_caps(raw: object, path: Path) -> Caps:
    """Validate the ``[caps]`` table with defaults for absent fields."""
    if raw is None:
        return Caps()
    if not isinstance(raw, dict):
        raise ConfigError(
            f"'caps' in '{path}' must be a table",
            cause="the caps section has the wrong shape",
            fix="define caps as [caps] with integer values",
        )
    try:
        return Caps.model_validate(cast(dict[str, Any], raw))
    except ValidationError as error:
        raise ConfigError(
            f"invalid 'caps' in '{path}': {_validation_summary(error)}",
            cause="a cap has the wrong type or value",
            fix="use integer values for every caps field",
        ) from None


def _load_budget(raw: object, path: Path) -> Budget:
    """Validate the ``[budget]`` table with defaults for absent fields."""
    if raw is None:
        return Budget()
    if not isinstance(raw, dict):
        raise ConfigError(
            f"'budget' in '{path}' must be a table",
            cause="the budget section has the wrong shape",
            fix="define budget as [budget] with numeric values",
        )
    try:
        return Budget.model_validate(cast(dict[str, Any], raw))
    except ValidationError as error:
        raise ConfigError(
            f"invalid 'budget' in '{path}': {_validation_summary(error)}",
            cause="a budget field has the wrong type or value",
            fix="use numbers for budget_usd and integers for the caps",
        ) from None


def _optional_string(document: dict[str, object], key: str, path: Path) -> str | None:
    """Read an optional trimmed string field."""
    raw = document.get(key)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise ConfigError(
            f"'{key}' in '{path}' must be a string",
            cause=f"the {key} field has the wrong type",
            fix=f"write {key} as a quoted string",
        )
    value = raw.strip()
    return value or None


def _optional_float(
    document: dict[str, object],
    key: str,
    path: Path,
    *,
    default: float,
) -> float:
    """Read an optional numeric field with a default."""
    raw = document.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ConfigError(
            f"'{key}' in '{path}' must be a number",
            cause=f"the {key} field has the wrong type",
            fix=f"write {key} as a decimal number such as 0.9",
        )
    value = float(raw)
    if not 0.0 < value <= 1.0:
        raise ConfigError(
            f"'{key}' in '{path}' must be greater than 0 and at most 1",
            cause="the too-long threshold is outside its allowed interval",
            fix="use a fraction such as 0.9 for 90% of the provider context",
        )
    return value


def _boolean(document: dict[str, object], key: str, path: Path) -> bool:
    """Read an optional boolean field, defaulting to false."""
    raw = document.get(key)
    if raw is None:
        return False
    if not isinstance(raw, bool):
        raise ConfigError(
            f"'{key}' in '{path}' must be a boolean",
            cause=f"the {key} field has the wrong type",
            fix=f"write {key} = true or {key} = false",
        )
    return raw


def _caps_values(caps: Caps) -> list[tuple[str, int]]:
    """Flatten every integer cap so validation can scan them uniformly."""
    values: list[tuple[str, int]] = []
    for name in Caps.model_fields:
        value = getattr(caps, name)
        if isinstance(value, int):
            values.append((name, value))
    return values


def _unresolvable_reason(value: str) -> str | None:
    """Explain why a configured path cannot be used, or return ``None``."""
    path = Path(value).expanduser()
    if path.exists():
        return None
    ancestor = path.parent
    while ancestor != ancestor.parent and not ancestor.exists():
        ancestor = ancestor.parent
    if not ancestor.exists():
        return "neither the path nor any ancestor exists"
    if not ancestor.is_dir():
        return f"the existing ancestor '{ancestor}' is not a directory"
    return None


def _validation_summary(error: ValidationError) -> str:
    """Summarize validation errors without dumping the whole document."""
    parts: list[str] = []
    for item in error.errors():
        location = ".".join(str(part) for part in item["loc"])
        parts.append(f"{location}: {item['msg']}")
    return "; ".join(parts) or "unknown field"


__all__ = [
    "DEFAULT_CONFIG_RELATIVE",
    "config_hash",
    "load_app_config",
    "resolve_config_path",
    "validate_app_config",
]
