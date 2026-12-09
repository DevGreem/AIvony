"""Text-level configuration IO for the browser settings screen.

The module is the bridge between an editable TOML document and the validated
:class:`~aivony.types.AppConfig`: it resolves the same path as the CLI, reuses
``load_app_config`` and ``validate_app_config`` so the browser accepts exactly
what the service accepts, and writes atomically with private permissions.

It never reads or writes a provider key: the document only names environment
variables through ``api_key_env``, and export is a pure function of the text.
"""

from __future__ import annotations

import copy
import os
import re
import tempfile
import tomllib
from collections.abc import Mapping
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any, Final, cast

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
    config = _app_config_from_text(text)
    problems = validate_app_config(config)
    if problems:
        raise ConfigError(
            "the configuration is inconsistent: " + "; ".join(problems),
            cause="one or more entries do not satisfy the service invariants",
            fix="fix every listed entry and validate again",
        )
    return config


def validate_document(document: Mapping[str, Any]) -> list[str]:
    """Return readable problems for a form document without writing anything.

    The document is rendered with :func:`document_to_toml` and then goes
    through the same temporary-file loader and invariant validator as
    :func:`parse_config_text`, so the live check accepts exactly what the CLI
    accepts. An invalid document yields messages instead of raising; only an
    unexpected I/O failure while reading the temporary file can raise.
    """
    try:
        text = document_to_toml(document)
    except (TypeError, ValueError) as error:
        return [f"the document cannot be rendered as TOML: {error}"]
    try:
        config = _app_config_from_text(text)
    except ConfigError as error:
        # The loader reports shape errors (wrong table type, bad value) as one
        # problem; TOML syntax errors never occur for a serialized document.
        return [error.problem]
    return validate_app_config(config)


def _app_config_from_text(text: str) -> AppConfig:
    """Load one TOML text through a private temporary file.

    Raises:
        ConfigError: if the text is not valid TOML or a section has the wrong
            shape or value.
    """
    temp_path = _write_temporary_config(text)
    try:
        return load_app_config(temp_path)
    finally:
        _unlink_quietly(temp_path)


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


def document_to_toml(document: Mapping[str, Any]) -> str:
    """Render an arbitrary TOML document as canonical text.

    Unlike :func:`config_to_toml`, this serializer does not require an
    :class:`AppConfig`: it keeps unknown keys, nested tables, arrays of tables,
    and scalar lists so a form edit never drops a field it does not understand.
    ``None`` values are omitted, which is how the form deletes an optional key
    before the merge.
    """
    body = _render_table_body(document, ())
    if not body:
        return ""
    return body + "\n"


def load_document() -> dict[str, Any]:
    """Parse the effective TOML document, falling back to the shipped example.

    A missing file is not an error: the screen starts from the documented
    example so it can be reviewed and saved. A present but invalid document is
    an actionable ``ConfigError``.
    """
    return _parse_document(load_config_text(), description="the configuration document")


def example_document() -> dict[str, Any]:
    """Parse the shipped example document, or the canonical default one."""
    return _parse_document(example_config_text(), description="the example configuration")


def save_document(document: Mapping[str, Any]) -> None:
    """Merge, validate, and atomically write a form document.

    The edited mapping is merged over the current file so a key the form does
    not expose survives the save. A ``None`` value deletes a key from the
    merged document. The result is validated with the CLI loader before the
    atomic write; an invalid document leaves the previous file untouched.

    Raises:
        ConfigError: if the current or merged document is invalid.
    """
    merged = _merge_documents(_current_document(), document)
    text = document_to_toml(merged)
    _ = parse_config_text(text)
    _write_atomic(resolve_config_file(), text)


def export_document(document: Mapping[str, Any]) -> str:
    """Return canonical TOML for a form document without writing it.

    Export merges exactly like :func:`save_document`, validates with the same
    loader, and never reads the environment, so it cannot leak a key value.
    """
    merged = _merge_documents(_current_document(), document)
    text = document_to_toml(merged)
    _ = parse_config_text(text)
    return text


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

    def load_document(self) -> dict[str, Any]:
        """Parse the current document (or the example) as a mapping."""
        return load_document()

    def validate_document(self, document: dict[str, Any]) -> list[str]:
        """Return the problems of a form document without writing it."""
        return validate_document(document)

    def example_document(self) -> dict[str, Any]:
        """Parse the shipped example as a mapping."""
        return example_document()

    def save_document(self, document: dict[str, Any]) -> None:
        """Merge, validate, and save a structured form document."""
        save_document(document)

    def export_document(self, document: dict[str, Any]) -> str:
        """Validate a form document and return canonical TOML."""
        return export_document(document)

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


def _parse_document(text: str, *, description: str) -> dict[str, Any]:
    """Parse TOML text into a mapping with a problem/cause/fix error."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(
            f"invalid TOML in {description}: {error}",
            cause="the document is not valid TOML",
            fix="fix the TOML syntax or use Load example to start from a valid document",
        ) from None


def _current_document() -> dict[str, Any]:
    """Read the resolved file as a mapping, or return an empty one when absent.

    Unlike :func:`load_document`, the example is not used as the merge base:
    when no file exists the edited document becomes the whole file.
    """
    path = resolve_config_file()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as error:
        raise ConfigError(
            f"cannot read configuration file '{path}': {error}",
            cause="the file exists but is not readable",
            fix="check the file permissions or point AIVONY_CONFIG at a readable file",
        ) from None
    return _parse_document(text, description=f"'{path}'")


def _merge_documents(base: Mapping[str, Any], edited: Mapping[str, Any]) -> dict[str, Any]:
    """Merge ``edited`` over ``base``, preserving keys the form did not send.

    Nested mappings merge recursively; lists and scalars replace the previous
    value; a ``None`` in the edited mapping removes the key from the result.
    """
    merged: dict[str, Any] = {key: copy.deepcopy(value) for key, value in base.items()}
    for key, value in edited.items():
        if value is None:
            merged.pop(key, None)
            continue
        previous = merged.get(key)
        if isinstance(value, Mapping) and isinstance(previous, Mapping):
            merged[key] = _merge_documents(
                cast(Mapping[str, Any], previous),
                cast(Mapping[str, Any], value),
            )
        else:
            merged[key] = copy.deepcopy(cast(object, value))
    return merged


def _render_table_body(table: Mapping[str, Any], path: tuple[str, ...]) -> str:
    """Render one table's scalars followed by its child tables, if any."""
    blocks: list[str] = []
    scalar_lines: list[str] = []
    child_tables: list[tuple[str, Mapping[str, Any]]] = []
    child_arrays: list[tuple[str, list[Mapping[str, Any]]]] = []

    for key, value in table.items():
        if value is None:
            continue
        if isinstance(value, Mapping):
            child_tables.append((key, cast(Mapping[str, Any], value)))
            continue
        if _is_table_array(value):
            child_arrays.append((key, value))
            continue
        rendered = _value_text(value)
        if rendered is not None:
            scalar_lines.append(f"{_key_text(key)} = {rendered}")

    if scalar_lines:
        blocks.append("\n".join(scalar_lines))

    for key, child in child_tables:
        child_path = (*path, key)
        body = _render_table_body(child, child_path)
        header = _table_header(child_path)
        blocks.append(f"{header}\n{body}" if body else header)

    for key, items in child_arrays:
        child_path = (*path, key)
        header = f"[[{_path_text(child_path)}]]"
        for item in items:
            body = _render_table_body(item, child_path)
            blocks.append(f"{header}\n{body}" if body else header)

    return "\n\n".join(blocks)


def _is_table_array(value: object) -> bool:
    """Return whether a list holds only table entries (and at least one)."""
    if not isinstance(value, list):
        return False
    items = cast(list[object], value)
    return bool(items) and all(isinstance(item, Mapping) for item in items)


def _value_text(value: object) -> str | None:
    """Render a scalar, a scalar list, or an inline table, or return ``None``."""
    if isinstance(value, Mapping):
        parts: list[str] = []
        for key, item in cast(Mapping[str, Any], value).items():
            if item is None:
                continue
            rendered = _value_text(item)
            if rendered is None:
                return None
            parts.append(f"{_key_text(key)} = {rendered}")
        return "{" + ", ".join(parts) + "}"
    if isinstance(value, list):
        items = cast(list[object], value)
        rendered_items = [_value_text(item) for item in items]
        if any(item is None for item in rendered_items):
            return None
        return "[" + ", ".join(item for item in rendered_items if item is not None) + "]"
    return _scalar_text(value)


def _table_header(path: tuple[str, ...]) -> str:
    """Render a TOML table header for a dotted path."""
    return f"[{_path_text(path)}]"


def _path_text(path: tuple[str, ...]) -> str:
    """Render every dotted-key segment, quoting the ones that need it."""
    return ".".join(_key_text(part) for part in path)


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
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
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
