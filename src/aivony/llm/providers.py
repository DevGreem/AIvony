"""Provider registry, role resolution, and capability validation.

The TOML file never contains secrets: each provider names the environment
variable that holds its key. A role resolves to a provider through a fixed
precedence (explicit override, role, default provider, ``AIVONY_PROVIDER``),
and the API key is read from the environment only when a real call is about to
be made.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..types import AppConfig, ProviderConfig, Role, RoleConfig

ENV_CONFIG = "AIVONY_CONFIG"
ENV_PROVIDER = "AIVONY_PROVIDER"

# Relative to the user's home directory.
DEFAULT_CONFIG_PATH = Path(".aivony") / "config.toml"


class ProviderConfigError(Exception):
    """Raised when a provider or role configuration cannot be resolved."""


class ProviderKeyError(Exception):
    """Raised when the environment variable for a required provider key is absent."""

    variable: str
    provider_id: str
    role: Role

    def __init__(self, variable: str, provider_id: str, role: Role) -> None:
        self.variable = variable
        self.provider_id = provider_id
        self.role = role
        super().__init__(
            f"missing API key for role '{role.value}': set environment variable "
            f"{variable} (provider '{provider_id}')"
        )


class ProviderSection(BaseModel):
    """The provider-related part of the TOML configuration."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    providers: list[ProviderConfig] = []
    roles: dict[Role, RoleConfig] = {}
    default_provider: str | None = None


class ResolvedProvider(BaseModel):
    """A provider, the model chosen for one role, and its environment key.

    ``api_key`` is excluded from the representation so that logging a resolved
    configuration never prints key material.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: ProviderConfig
    model: str
    api_key: str = Field(repr=False)


def load_provider_section(path: Path | None = None) -> ProviderSection:
    """Load providers, roles, and the default provider from TOML.

    The path is explicit, then ``AIVONY_CONFIG``, then
    ``~/.aivony/config.toml``. A missing file yields an empty section instead
    of an error so that the CLI can report actionable configuration problems.
    """

    config_path = path if path is not None else _config_path_from_environment()
    if not config_path.is_file():
        return ProviderSection()

    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ProviderConfigError(f"cannot read configuration file '{config_path}': {exc}") from exc

    try:
        document: dict[str, object] = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as exc:
        raise ProviderConfigError(f"invalid TOML in '{config_path}': {exc}") from exc

    return _section_from_document(document, config_path)


def resolve_provider_config(
    config: AppConfig,
    role: Role,
    override: str | None = None,
) -> tuple[ProviderConfig, str]:
    """Resolve the provider and model for one role without reading a key.

    This is used before the gateway's quarantine check so that a rejected
    request never depends on, or reads, a provider secret.
    """

    provider = _select_provider(config, role, override)
    role_config = config.roles.get(role)
    model = role_config.model if role_config is not None and role_config.model is not None else ""
    return provider, model


def resolve_provider(
    config: AppConfig,
    role: Role,
    override: str | None = None,
) -> ResolvedProvider:
    """Resolve the provider, model, and key for one role.

    Provider precedence is explicit override, role assignment, default
    provider, then ``AIVONY_PROVIDER``. The model is the role's optional model
    override; providers do not carry a default model in this slice.
    """

    provider, model = resolve_provider_config(config, role, override)

    api_key = os.environ.get(provider.api_key_env)
    if api_key is None or not api_key.strip():
        raise ProviderKeyError(provider.api_key_env, provider.id, role)

    return ResolvedProvider(provider=provider, model=model, api_key=api_key)


def structured_output_mode(provider: ProviderConfig) -> str:
    """Return the structured-output mode the gateway uses for a provider."""
    if provider.api_format == "anthropic":
        return "prompt-embedded JSON"
    return "strict json_schema" if provider.supports_json_schema else "json_object"


def validate_capabilities(
    config: AppConfig,
    roles: list[Role],
    mode_details: list[str] | None = None,
) -> list[str]:
    """Return actionable messages for JSON, context, or model problems.

    An empty list means every required role resolves to a provider that can
    serve structured output with a usable context size and a concrete model.
    Keys are not checked here; ``resolve_provider`` owns that check.

    ``mode_details`` collects one informational line per role describing
    whether its structured calls will use strict ``json_schema`` or JSON-object
    mode. Missing strict support is never an error.
    """

    messages: list[str] = []
    seen: set[Role] = set()

    for role in roles:
        if role in seen:
            continue
        seen.add(role)

        try:
            provider, model = resolve_provider_config(config, role, None)
        except ProviderConfigError as exc:
            messages.append(str(exc))
            continue

        if mode_details is not None:
            mode_details.append(
                f"role '{role.value}' uses {structured_output_mode(provider)} "
                f"via provider '{provider.id}'"
            )

        if not provider.supports_json:
            messages.append(
                f"provider '{provider.id}' for role '{role.value}' does not support JSON "
                "output; set supports_json = true or assign the role to a JSON-capable provider"
            )

        if provider.api_format == "anthropic":
            if provider.supports_json_schema:
                messages.append(
                    f"provider '{provider.id}' for role '{role.value}' uses "
                    'api_format = "anthropic"; the Messages API has no strict '
                    "response_format; set supports_json_schema = false"
                )
            if provider.supports_tools:
                messages.append(
                    f"provider '{provider.id}' for role '{role.value}' uses "
                    'api_format = "anthropic"; tool calls are not supported by this '
                    "transport; set supports_tools = false or assign the role to an "
                    "OpenAI-compatible provider"
                )

        if provider.max_context <= 0:
            messages.append(
                f"provider '{provider.id}' for role '{role.value}' declares max_context = "
                f"{provider.max_context}; set a positive context size"
            )

        if (
            provider.max_output_tokens is not None
            and provider.max_output_tokens > provider.max_context
        ):
            messages.append(
                f"provider '{provider.id}' for role '{role.value}' declares max_output_tokens = "
                f"{provider.max_output_tokens} above max_context = {provider.max_context}; "
                "lower the output cap or raise the context size"
            )

        if not model.strip():
            messages.append(
                f"role '{role.value}' has no model; set roles.{role.value}.model for "
                f"provider '{provider.id}'"
            )

    return messages


def _config_path_from_environment() -> Path:
    env_path = os.environ.get(ENV_CONFIG, "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / DEFAULT_CONFIG_PATH


def _section_from_document(document: dict[str, object], path: Path) -> ProviderSection:
    providers = _providers_from_document(document, path)
    roles = _roles_from_document(document, path)

    default_value = document.get("default_provider")
    if default_value is not None and not isinstance(default_value, str):
        raise ProviderConfigError(f"'default_provider' in '{path}' must be a string")

    return ProviderSection(
        providers=providers,
        roles=roles,
        default_provider=default_value,
    )


def _providers_from_document(document: dict[str, object], path: Path) -> list[ProviderConfig]:
    raw_providers = document.get("providers", [])
    if not isinstance(raw_providers, list):
        raise ProviderConfigError(f"'providers' in '{path}' must be an array of tables")

    providers: list[ProviderConfig] = []
    seen_ids: set[str] = set()

    for index, raw_provider in enumerate(cast(list[object], raw_providers)):
        if not isinstance(raw_provider, dict):
            raise ProviderConfigError(f"provider #{index + 1} in '{path}' must be a table")

        entry = cast(dict[str, object], raw_provider)
        try:
            provider = ProviderConfig.model_validate(entry)
        except ValidationError as exc:
            raise ProviderConfigError(
                f"invalid provider #{index + 1} in '{path}': {_validation_errors(exc)}"
            ) from exc

        if provider.id in seen_ids:
            raise ProviderConfigError(
                f"duplicate provider id '{provider.id}' in '{path}'; provider ids must be unique"
            )
        seen_ids.add(provider.id)
        providers.append(provider)

    return providers


def _roles_from_document(document: dict[str, object], path: Path) -> dict[Role, RoleConfig]:
    raw_roles = document.get("roles", {})
    if not isinstance(raw_roles, dict):
        raise ProviderConfigError(f"'roles' in '{path}' must be a table of role tables")

    roles: dict[Role, RoleConfig] = {}
    for role_name, raw_role in cast(dict[str, object], raw_roles).items():
        try:
            role = Role(role_name)
        except ValueError as exc:
            valid_roles = ", ".join(item.value for item in Role)
            raise ProviderConfigError(
                f"unknown role '{role_name}' in '{path}'; valid roles are: {valid_roles}"
            ) from exc

        if not isinstance(raw_role, dict):
            raise ProviderConfigError(f"roles.{role_name} in '{path}' must be a table")

        try:
            roles[role] = RoleConfig.model_validate(cast(dict[str, object], raw_role))
        except ValidationError as exc:
            raise ProviderConfigError(
                f"invalid roles.{role_name} in '{path}': {_validation_errors(exc)}"
            ) from exc

    return roles


def _select_provider(config: AppConfig, role: Role, override: str | None) -> ProviderConfig:
    provider_id, source = _select_provider_id(config, role, override)

    for provider in config.providers:
        if provider.id == provider_id:
            return provider

    raise ProviderConfigError(
        f"role '{role.value}' resolves to unknown provider '{provider_id}' via {source}; "
        f'add a [[providers]] entry with id = "{provider_id}" or fix the configuration'
    )


def _select_provider_id(
    config: AppConfig,
    role: Role,
    override: str | None,
) -> tuple[str, str]:
    if override is not None and override.strip():
        return override.strip(), "the explicit override"

    role_config = config.roles.get(role)
    if role_config is not None and role_config.provider_id.strip():
        return role_config.provider_id.strip(), f"roles.{role.value}.provider_id"

    if config.default_provider is not None and config.default_provider.strip():
        return config.default_provider.strip(), "default_provider"

    env_provider = os.environ.get(ENV_PROVIDER, "").strip()
    if env_provider:
        return env_provider, ENV_PROVIDER

    raise ProviderConfigError(
        f"no provider configured for role '{role.value}'; set roles.{role.value}.provider_id, "
        f"default_provider, or {ENV_PROVIDER}"
    )


def _validation_errors(exc: ValidationError) -> str:
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)
