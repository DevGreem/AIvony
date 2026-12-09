"""NiceGUI tests for the editable Settings screen.

The module is skipped when NiceGUI is not installed, so the offline core suite
does not need the optional extra. A fake ``ConfigStore`` keeps the tests on the
UI side of the boundary: no service, parser, validator, or filesystem write is
involved.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from aivony.ui.state import ConfigStore, UiState

_CONFIG_TEXT = """\
default_provider = "openrouter"
data_root = "~/.aivony"
out_root = "~/.aivony/out"
execution_policy = "disabled"
vision_enabled = false
too_long_threshold = 0.9

[[providers]]
id = "openrouter"
base_url = "https://openrouter.ai/api/v1"
api_key_env = "AIVONY_OPENROUTER_KEY"
tier = "free"
supports_json = true
max_context = 128000

[roles.reviewer]
provider_id = "openrouter"
model = "openrouter/auto"

[caps]
claims_per_paper = 12

[budget]
max_requests = 32
budget_usd = 1.0
"""

_IMPORTED_TEXT = """\
default_provider = "imported"

[[providers]]
id = "imported"
base_url = "https://example.invalid/v1"
api_key_env = "AIVONY_IMPORTED_KEY"
tier = "paid"
supports_json = true

[roles.reviewer]
provider_id = "imported"

[caps]
claims_per_paper = 3
"""

_EXAMPLE_TEXT = """\
default_provider = "example"

[[providers]]
id = "example"
base_url = "https://example.invalid/v1"
api_key_env = "AIVONY_EXAMPLE_KEY"
tier = "free"

[roles.reviewer]
provider_id = "example"

[caps]
claims_per_paper = 1
"""


class FakeConfigError(Exception):
    """A problem/cause/fix error shaped like the service's ConfigError."""

    problem = "the configuration is not valid"
    cause = "claims_per_paper must be a positive integer"
    fix = "set claims_per_paper to a positive integer and save again"
    exit_code = 2


class FakeConfigStore:
    """An in-memory configuration store matching the UI protocol."""

    def __init__(
        self,
        *,
        path: str,
        text: str = _CONFIG_TEXT,
        example: str = _EXAMPLE_TEXT,
        canonical: str | None = None,
    ) -> None:
        self._path: str = path
        self._text: str = text
        self._example: str = example
        self._canonical: str = text if canonical is None else canonical
        self.saved: list[str] = []
        self.imported: list[str] = []
        self.exported: list[str] = []
        self.resets: int = 0
        self.error: BaseException | None = None

    def _raise_if_error(self) -> None:
        """Raise the prepared failure, if any."""
        if self.error is not None:
            raise self.error

    def path(self) -> str:
        return self._path

    def load_text(self) -> str:
        self._raise_if_error()
        return self._text

    def example_text(self) -> str:
        self._raise_if_error()
        return self._example

    def save_text(self, text: str) -> None:
        self._raise_if_error()
        self.saved.append(text)
        self._text = text

    def import_text(self, text: str) -> None:
        self._raise_if_error()
        self.imported.append(text)
        self._text = text

    def export_text(self, text: str) -> str:
        self._raise_if_error()
        self.exported.append(text)
        return self._canonical

    def reset(self) -> str:
        self._raise_if_error()
        self.resets += 1
        self._text = self._example
        return self._example


@asynccontextmanager
async def _user(
    *,
    factory: Any,
    state: UiState,
    config_store: ConfigStore | None,
    build_pages: Any,
) -> AsyncGenerator[Any]:
    """Run an isolated NiceGUI simulation with the Settings page registered."""
    nicegui: Any = __import__("nicegui")
    testing: Any = __import__("nicegui.testing", fromlist=["User"])
    general: Any = __import__(
        "nicegui.testing.general",
        fromlist=["nicegui_reset_globals", "prepare_simulation"],
    )
    httpx2: Any = __import__("httpx2")
    os.environ["NICEGUI_USER_SIMULATION"] = "true"
    try:
        with general.nicegui_reset_globals():
            general.prepare_simulation()
            build_pages(factory=factory, state=state, config_store=config_store)
            nicegui.core.script_mode = False
            nicegui.ui.run(storage_secret="simulated secret")
            async with nicegui.core.app.router.lifespan_context(nicegui.core.app):
                transport = httpx2.ASGITransport(app=nicegui.core.app)
                async with httpx2.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as client:
                    yield testing.User(client)
    finally:
        os.environ.pop("NICEGUI_USER_SIMULATION", None)


@pytest.fixture
def ui_api() -> tuple[Any, Any]:
    """Import NiceGUI and the page builder, or skip the test."""
    pytest.importorskip("nicegui")
    nicegui: Any = __import__("nicegui")
    screens: Any = __import__("aivony.ui.screens", fromlist=["build_pages"])
    return nicegui.ui, screens.build_pages


def _factory(**kwargs: Any) -> Any:
    """Fail if a settings-only test tries to build a service."""
    del kwargs
    raise AssertionError("the settings page must not build a service")


def _element(user: Any, marker: str) -> Any:
    """Return the first page element carrying the marker."""
    interaction = user.find(marker=marker)
    return next(iter(interaction.elements))


def _set_editor(user: Any, text: str) -> None:
    """Replace the TOML editor value as a user edit would."""
    with user.client:
        _element(user, "ui-config-editor").value = text


async def _upload_toml(user: Any, text: str) -> None:
    """Simulate an upload through the NiceGUI upload element."""
    upload_module: Any = __import__("nicegui.elements.upload", fromlist=["Upload"])
    upload = _element(user, "ui-config-import")
    uploaded = upload_module.Upload.SmallFileUpload(
        name="config.toml",
        content_type="text/plain",
        _data=text.encode("utf-8"),
    )
    with user.client:
        await upload.handle_uploads([uploaded])


def test_settings_page_shows_path_editor_and_preview(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            await user.should_see(store.path())
            await user.should_see("AIVONY_OPENROUTER_KEY")
            await user.should_see("openrouter")
            await user.should_see("api_key_env: AIVONY_OPENROUTER_KEY")
            await user.should_see("claims_per_paper: 12")
            await user.should_see("Caps")
            await user.should_see("Budget")
            await user.should_see("Roots")
            await user.should_see("Toggles")
            editor = _element(user, "ui-config-editor")
            assert editor.value == _CONFIG_TEXT
            assert "sk-" not in str(editor.value)

    asyncio.run(scenario())


def test_header_links_to_settings(tmp_path: Path, ui_api: tuple[Any, Any]) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/")
            await user.should_see("No runs in this session yet.")
            user.find(marker="ui-settings-link").click()
            await user.should_see(store.path(), retries=20)

    asyncio.run(scenario())


def test_save_writes_and_reports_the_next_run(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))
    new_text = _CONFIG_TEXT.replace("claims_per_paper = 12", "claims_per_paper = 8")

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            _set_editor(user, new_text)
            user.find(marker="ui-config-save").click()
            await user.should_see("saved; the next run uses this configuration")
            await user.should_see("claims_per_paper: 8")

    asyncio.run(scenario())

    assert store.saved == [new_text]


def test_validate_checks_without_writing(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            user.find(marker="ui-config-validate").click()
            await user.should_see("valid")

    asyncio.run(scenario())

    assert store.exported == [_CONFIG_TEXT]
    assert store.saved == []


def test_invalid_save_shows_problem_cause_and_fix(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            store.error = FakeConfigError()
            _set_editor(user, "not toml [")
            await user.should_see("preview unavailable: the document is not valid TOML")
            user.find(marker="ui-config-save").click()
            await user.should_see("the configuration is not valid")
            await user.should_see("claims_per_paper must be a positive integer")
            await user.should_see("set claims_per_paper to a positive integer")
            await user.should_not_see("Traceback")
            assert _element(user, "ui-config-editor").value == "not toml ["

    asyncio.run(scenario())

    assert store.saved == []
    store.error = None
    assert store.load_text() == _CONFIG_TEXT


def test_import_updates_the_editor_and_saves(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            await _upload_toml(user, _IMPORTED_TEXT)
            await user.should_see(
                "imported; the next run uses this configuration",
                retries=20,
            )
            await user.should_see("api_key_env: AIVONY_IMPORTED_KEY", retries=20)
            assert _element(user, "ui-config-editor").value == _IMPORTED_TEXT

    asyncio.run(scenario())

    assert store.imported == [_IMPORTED_TEXT]


def test_import_error_is_visible_and_keeps_the_editor(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            store.error = FakeConfigError()
            await _upload_toml(user, _IMPORTED_TEXT)
            await user.should_see("the configuration is not valid", retries=20)
            await user.should_see("claims_per_paper must be a positive integer")
            assert _element(user, "ui-config-editor").value == _CONFIG_TEXT

    asyncio.run(scenario())

    assert store.imported == []


def test_export_downloads_canonical_toml_without_a_key(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))
    captured: dict[str, Any] = {}

    def fake_download(src: Any, filename: str | None = None, media_type: str = "") -> None:
        captured["src"] = src
        captured["filename"] = filename
        captured["media_type"] = media_type

    monkeypatch.setattr(ui, "download", fake_download)

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            user.find(marker="ui-config-export").click()
            await user.should_see("exported; the downloaded document contains no key values")

    asyncio.run(scenario())

    assert store.exported == [_CONFIG_TEXT]
    assert captured["filename"] == "config.toml"
    src = captured["src"]
    assert isinstance(src, bytes)
    document = src.decode("utf-8")
    assert "[caps]" in document
    assert "claims_per_paper" in document
    assert "sk-" not in document


def test_reset_requires_confirmation_and_mentions_the_backup(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            user.find(marker="ui-config-reset").click()
            await user.should_see("Reset the configuration?")
            assert store.resets == 0
            user.find(marker="ui-config-reset-confirm").click()
            await user.should_see("reset; the previous file was backed up", retries=20)
            await user.should_see("timestamped sibling")
            assert _element(user, "ui-config-editor").value == _EXAMPLE_TEXT

    asyncio.run(scenario())

    assert store.resets == 1


def test_load_example_fills_the_editor_without_writing(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            user.find(marker="ui-config-example").click()
            await user.should_see("example loaded into the editor; nothing was written")
            assert _element(user, "ui-config-editor").value == _EXAMPLE_TEXT
            await user.should_see("AIVONY_EXAMPLE_KEY")

    asyncio.run(scenario())

    assert store.saved == []
    assert store.imported == []


def test_missing_store_renders_unavailable_and_keeps_other_pages(
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=None,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            await user.should_see("settings backend not available")
            await user.open("/")
            await user.should_see("No runs in this session yet.")

    asyncio.run(scenario())
