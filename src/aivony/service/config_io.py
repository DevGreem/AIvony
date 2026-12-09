"""Text-level configuration IO for the browser settings screen.

The module is the bridge between an editable TOML document and the validated
:class:`~aivony.types.AppConfig`: it resolves the same path as the CLI, reuses
``load_app_config`` and ``validate_app_config`` so the browser accepts exactly
what the service accepts, and writes atomically with private permissions.

It never reads or writes a provider key: the document only names environment
variables through ``api_key_env``, and export is a pure function of the text.
"""

from __future__ import annotations

import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from aivony.types import AppConfig

from .config import load_app_config, resolve_config_path, validate_app_config
from .errors import ConfigError

_EXAMPLE_FILENAME: Final[str] = "config.example.toml"
# Sections rendered explicitly after the scalar root fields.
_NESTED_ROOT_FIELDS: Final[frozenset[str]] = frozenset({"providers", "roles", "caps", "budget"})
_BARE_KEY: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_-]+$")
_TEMP_PREFIX: Final[str] = "aivony-config-"


def resolve_config_file() -> Path:
    """Return the configuration path used by the CLI and the settings screen."""
    return resolve_config_path()


def example_config_text() -> str:
    """Return the shipped example, or the canonical default document.

    The example lives at the repository root and is not part of the installed
    wheel, so a missing file falls back to ``config_to_toml(AppConfig())``.
    """
    candidate = Path(__file__).resolve().parents[3] / _EXAMPLE_FILENAME
    try:
        return candidate.read_text(encoding="utf-8")
    except FileNotFoundError:
        return config_to_toml(AppConfig())
    except (OSError, UnicodeError) as error:
        raise ConfigError(
            f"cannot read the example configuration '{candidate}': {error}",
            cause="the shipped example exists but is not readable",
            fix="check the repository files or reinstall the package",
        ) from None


def load_config_text() -> str:
    """Read the resolved configuration, falling back to the example.

    A missing file is not an error: the editor starts from the documented
    example so the user can review it and save. Other read errors are mapped to
    ``ConfigError`` because a present but unreadable file is actionable.
    """
    path = resolve_config_file()
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return example_config_text()
    except (OSError, UnicodeError) as error:
        raise ConfigError(
            f"cannot read configuration file '{path}': {error}",
            cause="the file exists but is not readable",
            fix="check the file permissions or point AIVONY_CONFIG at a readable file",
        ) from None


def parse_config_text(text: str) -> AppConfig:
    """Parse and fully validate a TOML document with the CLI loader.

    The text is written to a private temporary file so the exact same
    ``load_app_config`` path runs; validation then adds the invariants the
    loader does not own (known role providers, positive caps, usable roots).

    Raises:
        ConfigError: if the document is not valid TOML, has the wrong shape, or
            violates an application invariant.
    """
    temp_path = _write_temporary_config(text)
    try:
        config = load_app_config(temp_path)
    finally:
        _unlink_quietly(temp_path)

    problems = validate_app_config(config)
    if problems:
        raise ConfigError(
            "the configuration is inconsistent: " + "; ".join(problems),
            cause="one or more entries do not satisfy the service invariants",
            fix="fix every listed entry and validate again",
        )
    return config


def config_to_toml(config: AppConfig) -> str:
    """Render an :class:`AppConfig` as canonical TOML.

    Root scalars come from the model dump so a new string, boolean, integer, or
    float field is emitted without changing this module. Nested sections are
    rendered explicitly with every non-``None`` field; no empty array is
    written.
    """
    sections: list[str] = []

    root_lines: list[str] = []
    for name, raw in config.model_dump(mode="json").items():
        if name in _NESTED_ROOT_FIELDS:
            continue
        scalar = _scalar_text(raw)
        if scalar is not None:
            root_lines.append(f"{_key_text(name)} = {scalar}")
    if root_lines:
        sections.append("\n".join(root_lines))

    caps_lines = _table_lines(config.caps.model_dump(mode="json"))
    if caps_lines:
        sections.append("[caps]\n" + "\n".join(caps_lines))

    budget_lines = _table_lines(config.budget.model_dump(mode="json"))
    if budget_lines:
        sections.append("[budget]\n" + "\n".join(budget_lines))

    for role in sorted(config.roles, key=lambda item: item.value):
        role_config = config.roles[role]
        role_lines = [
            f"[roles.{_key_text(role.value)}]",
            f"provider_id = {_string_text(role_config.provider_id)}",
        ]
        if role_config.model is not None:
            role_lines.append(f"model = {_string_text(role_config.model)}")
        sections.append("\n".join(role_lines))

    for provider in config.providers:
        provider_lines = ["[[providers]]"]
        provider_lines.extend(_table_lines(provider.model_dump(mode="json")))
        sections.append("\n".join(provider_lines))

    if not sections:
        return ""
    return "\n\n".join(sections) + "\n"


def save_config_text(text: str) -> AppConfig:
    """Validate the document and replace the resolved file atomically.

    Raises:
        ConfigError: if the text is invalid; the previous file is untouched.
    """
    config = parse_config_text(text)
    _write_atomic(resolve_config_file(), text)
    return config


def import_config_text(text: str) -> AppConfig:
    """Validate uploaded text and save it exactly like a manual save."""
    return save_config_text(text)


def export_config_text(text: str) -> str:
    """Return canonical TOML for a validated document without writing.

    Export is a pure function of the text: it never reads the environment and
    never touches the configuration file, so it cannot leak a key value.
    """
    return config_to_toml(parse_config_text(text))


def reset_config() -> str:
    """Back up the current file, restore the example, and return its text.

    Without an existing file there is nothing to back up. The new document is
    validated before the backup is written, so a broken example cannot destroy
    the previous configuration.
    """
    path = resolve_config_file()
    new_text = example_config_text()
    _ = parse_config_text(new_text)

    if path.is_file():
        try:
            previous_text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise ConfigError(
                f"cannot read configuration file '{path}': {error}",
                cause="the file exists but is not readable",
                fix="check the file permissions before resetting the configuration",
            ) from None
        backup = path.with_name(f"{path.name}.bak-{_utc_timestamp()}")
        _write_atomic(backup, previous_text)

    _write_atomic(path, new_text)
    return new_text


class DefaultConfigStore:
    """Structural implementation of the UI ``ConfigStore`` protocol.

    Every method forwards to a module function; strings only, so the UI never
    imports the service layer. ``save_text`` and ``import_text`` return
    ``None`` on success and raise ``ConfigError`` on failure.
    """

    def path(self) -> str:
        """Return the resolved configuration path."""
        return str(resolve_config_file())

    def load_text(self) -> str:
        """Return the current document, or the example when it is absent."""
        return load_config_text()

    def example_text(self) -> str:
        """Return the shipped example document."""
        return example_config_text()

    def save_text(self, text: str) -> None:
        """Validate and save the edited document."""
        _ = save_config_text(text)

    def import_text(self, text: str) -> None:
        """Validate and save an uploaded document."""
        _ = import_config_text(text)

    def export_text(self, text: str) -> str:
        """Validate the text and return its canonical form."""
        return export_config_text(text)

    def reset(self) -> str:
        """Back up the current document and restore the example."""
        return reset_config()


def _write_temporary_config(text: str) -> Path:
    """Write private temporary TOML text and return its path."""
    path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix=_TEMP_PREFIX,
            suffix=".toml",
            delete=False,
        ) as handle:
            path = Path(handle.name)
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
    except (OSError, UnicodeError) as error:
        if path is not None:
            _unlink_quietly(path)
        raise ConfigError(
            f"cannot create a temporary configuration file: {error}",
            cause="the system temporary directory is not writable",
            fix="check the TMPDIR directory permissions",
        ) from None
    assert path is not None
    return path


def _write_atomic(path: Path, text: str) -> None:
    """Write text through a private sibling and an atomic replace."""
    parent = path.parent
    try:
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(parent, 0o700)
    except OSError as error:
        raise ConfigError(
            f"cannot prepare the configuration directory '{parent}': {error}",
            cause="the directory is not writable or not owned by the current user",
            fix="check the directory permissions or point AIVONY_CONFIG somewhere writable",
        ) from None

    temp_path: Path | None = None
    try:
        descriptor, raw_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=parent,
        )
        temp_path = Path(raw_name)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except (OSError, UnicodeError) as error:
        if temp_path is not None:
            _unlink_quietly(temp_path)
        raise ConfigError(
            f"cannot write the configuration file '{path}': {error}",
            cause="the write failed before the file was replaced",
            fix="check free space and directory permissions; the previous file is unchanged",
        ) from None


def _unlink_quietly(path: Path) -> None:
    """Remove a temporary file without masking the original failure."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        return


def _utc_timestamp() -> str:
    """Return a filesystem-safe UTC timestamp with microsecond precision."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _table_lines(values: dict[str, Any]) -> list[str]:
    """Render every non-``None`` scalar of a table as ``key = value``."""
    lines: list[str] = []
    for name, raw in values.items():
        scalar = _scalar_text(raw)
        if scalar is not None:
            lines.append(f"{_key_text(name)} = {scalar}")
    return lines


def _scalar_text(value: object) -> str | None:
    """Render a TOML scalar, or return ``None`` for unsupported values."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return _string_text(value)
    return None


def _key_text(name: str) -> str:
    """Render a bare TOML key, quoting it only when required."""
    return name if _BARE_KEY.match(name) else _string_text(name)


def _string_text(value: str) -> str:
    """Render a TOML basic string with every control character escaped."""
    parts: list[str] = ['"']
    for character in value:
        code = ord(character)
        if character == '"':
            parts.append('\\"')
        elif character == "\\":
            parts.append("\\\\")
        elif character == "\b":
            parts.append("\\b")
        elif character == "\f":
            parts.append("\\f")
        elif character == "\n":
            parts.append("\\n")
        elif character == "\r":
            parts.append("\\r")
        elif character == "\t":
            parts.append("\\t")
        elif code < 0x20 or code == 0x7F:
            parts.append(f"\\u{code:04X}")
        else:
            parts.append(character)
    parts.append('"')
    return "".join(parts)
