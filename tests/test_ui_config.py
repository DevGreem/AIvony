"""NiceGUI tests for the structured Settings screen.

The module is skipped when NiceGUI is not installed, so the offline core suite
does not need the optional extra. A fake ``ConfigStore`` keeps the tests on the
UI side of the boundary: no service write, parser, validator, or filesystem is
involved; the fake only renders its documents as TOML for the advanced view.
"""

from __future__ import annotations

import asyncio
import copy
import os
import tomllib
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest

from aivony.service.config_io import document_to_toml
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


def _parsed(text: str) -> dict[str, Any]:
    """Parse test TOML into a fresh document mapping."""
    return tomllib.loads(text)


class FakeConfigStore:
    """An in-memory configuration store matching the UI protocol."""

    def __init__(
        self,
        *,
        path: str,
        text: str = _CONFIG_TEXT,
        example: str = _EXAMPLE_TEXT,
        document: dict[str, Any] | None = None,
        example_document: dict[str, Any] | None = None,
        canonical: str | None = None,
    ) -> None:
        self._path: str = path
        self._text: str = text
        self._example_text: str = example
        self._document: dict[str, Any] = copy.deepcopy(
            document if document is not None else _parsed(text)
        )
        self._example_document: dict[str, Any] = copy.deepcopy(
            example_document if example_document is not None else _parsed(example)
        )
        self._canonical: str = text if canonical is None else canonical
        self.saved: list[str] = []
        self.imported: list[str] = []
        self.exported: list[str] = []
        self.saved_documents: list[dict[str, Any]] = []
        self.exported_documents: list[dict[str, Any]] = []
        self.validated_documents: list[dict[str, Any]] = []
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
        return self._example_text

    def load_document(self) -> dict[str, Any]:
        self._raise_if_error()
        return copy.deepcopy(self._document)

    def validate_document(self, document: dict[str, Any]) -> list[str]:
        self._raise_if_error()
        self.validated_documents.append(copy.deepcopy(document))
        return _fake_problems(document)

    def example_document(self) -> dict[str, Any]:
        self._raise_if_error()
        return copy.deepcopy(self._example_document)

    def save_text(self, text: str) -> None:
        self._raise_if_error()
        self.saved.append(text)
        self._text = text
        self._document = _parsed(text)

    def import_text(self, text: str) -> None:
        self._raise_if_error()
        self.imported.append(text)
        self._text = text
        self._document = _parsed(text)

    def export_text(self, text: str) -> str:
        self._raise_if_error()
        self.exported.append(text)
        return self._canonical

    def reset(self) -> str:
        self._raise_if_error()
        self.resets += 1
        self._text = self._example_text
        self._document = copy.deepcopy(self._example_document)
        return self._example_text

    def save_document(self, document: dict[str, Any]) -> None:
        self._raise_if_error()
        self.saved_documents.append(copy.deepcopy(document))
        self._document = copy.deepcopy(document)
        self._text = document_to_toml(document)

    def export_document(self, document: dict[str, Any]) -> str:
        self._raise_if_error()
        self.exported_documents.append(copy.deepcopy(document))
        return document_to_toml(document)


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


def _elements(user: Any, marker: str) -> list[Any]:
    """Return the page elements carrying the marker, or an empty list."""
    try:
        return list(user.find(marker=marker).elements)
    except AssertionError:
        return []


def _element(user: Any, marker: str) -> Any:
    """Return the first page element carrying the marker."""
    elements = _elements(user, marker)
    assert elements, f"no element with marker {marker!r}"
    return elements[0]


def _has_marker(user: Any, marker: str) -> bool:
    """Return whether any page element carries the marker."""
    return bool(_elements(user, marker))


def _set_value(user: Any, marker: str, value: Any) -> None:
    """Set a widget value as a user edit would."""
    with user.client:
        _element(user, marker).value = value


def _click(user: Any, marker: str) -> None:
    """Click one marked element."""
    user.find(marker=marker).click()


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


def _providers(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the provider entries of a document, typed for assertions."""
    raw = document.get("providers")
    if not isinstance(raw, list):
        return []
    return [
        cast(dict[str, Any], entry) for entry in cast(list[object], raw) if isinstance(entry, dict)
    ]


def _roles(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return the role table of a document."""
    raw = document.get("roles")
    return cast(dict[str, Any], raw) if isinstance(raw, dict) else {}


def _fake_problems(document: Mapping[str, Any]) -> list[str]:
    """Stand-in for the service validator, kept on the UI side of the boundary."""
    provider_ids: set[str] = {
        provider_id
        for provider in _providers(document)
        if isinstance((provider_id := provider.get("id")), str)
    }
    problems: list[str] = []
    default = document.get("default_provider")
    if isinstance(default, str) and default.strip() and default not in provider_ids:
        problems.append(f"default_provider '{default}' is not a configured provider")
    for role, raw in _roles(document).items():
        if isinstance(raw, Mapping):
            role_entry = cast(Mapping[str, Any], raw)
            provider_id = role_entry.get("provider_id")
            if (
                isinstance(provider_id, str)
                and provider_id.strip()
                and provider_id not in provider_ids
            ):
                problems.append(f"role '{role}' references unknown provider '{provider_id}'")
    raw_caps = document.get("caps")
    if isinstance(raw_caps, Mapping):
        caps_entry = cast(Mapping[str, Any], raw_caps)
        for name, value in caps_entry.items():
            if isinstance(value, int) and not isinstance(value, bool) and value <= 0:
                problems.append(f"caps.{name} is {value}; every cap must be greater than zero")
    return problems


def _two_provider_store(tmp_path: Path) -> FakeConfigStore:
    """Build a store whose document has two providers."""
    document = _parsed(_CONFIG_TEXT)
    provider_list = cast(list[dict[str, Any]], document["providers"])
    assert isinstance(provider_list, list)
    provider_list.append(
        {
            "id": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key_env": "AIVONY_OPENAI_KEY",
            "tier": "paid",
            "supports_json": True,
            "max_context": 128000,
        }
    )
    return FakeConfigStore(
        path=str(tmp_path / "config.toml"),
        text=document_to_toml(document),
        document=document,
    )


def test_settings_page_renders_the_structured_form(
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
            await user.should_see("Root")
            await user.should_see("Providers")
            await user.should_see("Roles")
            await user.should_see("Caps")
            await user.should_see("Budget")
            await user.should_see("Advanced TOML")
            assert _element(user, "ui-config-default-provider").value == "openrouter"
            assert _element(user, "ui-config-data-root").value == "~/.aivony"
            assert _element(user, "ui-config-out-root").value == "~/.aivony/out"
            assert _element(user, "ui-config-manifest-path").value == ""
            assert not _has_marker(user, "ui-config-execution-policy")
            await user.should_see("execution_policy lives in Advanced TOML")
            await user.should_see("These are maximums; the pipeline may use fewer.")
            await user.should_see("Required roles")
            await user.should_see("Optional roles")
            assert _element(user, "ui-config-vision-enabled").value is False
            assert not _has_marker(user, "ui-config-resolve-enabled")
            assert _element(user, "ui-config-too-long-threshold").value == 0.9
            assert _element(user, "ui-config-provider-id-0").value == "openrouter"
            assert (
                _element(user, "ui-config-provider-api-key-env-0").value == "AIVONY_OPENROUTER_KEY"
            )
            assert _element(user, "ui-config-provider-tier-0").value == "free"
            assert _element(user, "ui-config-provider-max-context-0").value == 128000
            assert _element(user, "ui-config-provider-api-format-0").value == "openai"
            assert _element(user, "ui-config-role-provider-reviewer").value == "openrouter"
            assert _element(user, "ui-config-role-model-reviewer").value == "openrouter/auto"
            assert _element(user, "ui-config-cap-claims_per_paper").value == 12
            assert _element(user, "ui-config-budget-max_requests").value == 32
            assert _element(user, "ui-config-budget-budget_usd").value == 1.0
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
            _click(user, "ui-settings-link")
            await user.should_see(store.path(), retries=20)

    asyncio.run(scenario())


def test_empty_document_renders_defaults_without_inventing_a_provider(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = FakeConfigStore(
        path=str(tmp_path / "config.toml"),
        text="",
        document={},
    )

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            assert _element(user, "ui-config-default-provider").value is None
            assert not _has_marker(user, "ui-config-provider-id-0")
            assert _element(user, "ui-config-role-provider-reviewer").value is None
            assert _element(user, "ui-config-cap-claims_per_paper").value == 12
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    saved = store.saved_documents[0]
    assert saved["providers"] == []
    assert saved["roles"]["reviewer"] is None


def test_add_provider_adds_a_card_and_saves_it(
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
            assert not _has_marker(user, "ui-config-provider-id-1")
            _click(user, "ui-config-provider-add")
            assert _has_marker(user, "ui-config-provider-id-1")
            _set_value(user, "ui-config-provider-id-1", "local")
            _set_value(user, "ui-config-provider-base-url-1", "http://127.0.0.1:1234/v1")
            _set_value(user, "ui-config-provider-api-key-env-1", "AIVONY_LOCAL_KEY")
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    assert len(store.saved_documents) == 1
    providers = _providers(store.saved_documents[0])
    assert [provider["id"] for provider in providers] == ["openrouter", "local"]
    assert providers[1]["base_url"] == "http://127.0.0.1:1234/v1"
    assert providers[1]["api_key_env"] == "AIVONY_LOCAL_KEY"


def test_remove_provider_drops_the_card_and_the_entry(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = _two_provider_store(tmp_path)

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            assert _element(user, "ui-config-provider-id-0").value == "openrouter"
            assert _element(user, "ui-config-provider-id-1").value == "openai"
            _click(user, "ui-config-provider-remove-0")
            assert not _has_marker(user, "ui-config-provider-id-0")
            assert _element(user, "ui-config-provider-id-1").value == "openai"
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    assert len(store.saved_documents) == 1
    providers = _providers(store.saved_documents[0])
    assert [provider["id"] for provider in providers] == ["openai"]


def test_role_combobox_assigns_the_selected_provider(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = _two_provider_store(tmp_path)

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            _set_value(user, "ui-config-role-provider-reviewer", "openai")
            _set_value(user, "ui-config-role-model-reviewer", "gpt-test")
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")
            assert _element(user, "ui-config-role-provider-reviewer").value == "openai"

    asyncio.run(scenario())

    roles = _roles(store.saved_documents[0])
    assert roles["reviewer"] == {"provider_id": "openai", "model": "gpt-test"}
    assert roles["vision"] is None


def test_caps_and_budget_save_typed_values(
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
            _set_value(user, "ui-config-cap-claims_per_paper", 8)
            _set_value(user, "ui-config-cap-preview_rows", 7)
            _set_value(user, "ui-config-budget-max_requests", 16)
            _set_value(user, "ui-config-budget-deadline_seconds", 120)
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    saved = store.saved_documents[0]
    caps = saved["caps"]
    budget = saved["budget"]
    assert caps["claims_per_paper"] == 8
    assert caps["preview_rows"] == 7
    assert isinstance(caps["preview_rows"], int)
    assert budget["max_requests"] == 16
    assert budget["deadline_seconds"] == 120
    assert budget["budget_usd"] == 1.0


def test_empty_budget_fields_are_omitted_from_the_document(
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
            _set_value(user, "ui-config-budget-max_requests", None)
            _set_value(user, "ui-config-budget-budget_usd", None)
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    saved = store.saved_documents[0]
    assert saved["budget"]["max_requests"] is None
    assert saved["budget"]["budget_usd"] is None
    assert "max_requests" not in document_to_toml(saved)
    assert "budget_usd" not in document_to_toml(saved)


def test_provider_api_format_defaults_to_openai_and_can_be_switched(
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
            assert _element(user, "ui-config-provider-api-format-0").value == "openai"
            _set_value(user, "ui-config-provider-api-format-0", "anthropic")
            await user.should_see("Tools and strict json_schema are not supported")
            await user.should_see("vision requires supports_vision")
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    provider = _providers(store.saved_documents[0])[0]
    assert provider["api_format"] == "anthropic"


def test_provider_api_format_round_trips_through_the_form(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    document = _parsed(_CONFIG_TEXT)
    provider_list = cast(list[dict[str, Any]], document["providers"])
    provider_list[0]["api_format"] = "anthropic"
    store = FakeConfigStore(
        path=str(tmp_path / "config.toml"),
        text=document_to_toml(document),
        document=document,
    )

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            assert _element(user, "ui-config-provider-api-format-0").value == "anthropic"
            await user.should_see("Tools and strict json_schema are not supported")
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    provider = _providers(store.saved_documents[0])[0]
    assert provider["api_format"] == "anthropic"


def test_optional_provider_rate_limits_round_trip(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    document = _parsed(_CONFIG_TEXT)
    provider_list = cast(list[dict[str, Any]], document["providers"])
    provider_list[0]["rpm"] = 60
    provider_list[0]["tpm"] = 9000
    store = FakeConfigStore(
        path=str(tmp_path / "config.toml"),
        text=document_to_toml(document),
        document=document,
    )

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            assert _element(user, "ui-config-provider-rpm-0").value == 60
            assert _element(user, "ui-config-provider-tpm-0").value == 9000
            assert _element(user, "ui-config-provider-rpd-0").value is None
            _set_value(user, "ui-config-provider-rpd-0", 100)
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    provider = _providers(store.saved_documents[0])[0]
    assert provider["requests_per_minute"] == 60
    assert provider["tokens_per_minute"] == 9000
    assert provider["requests_per_day"] == 100
    assert "rpm" not in provider


def test_resolve_switch_is_shown_and_saved_when_the_key_exists(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    document = _parsed(_CONFIG_TEXT)
    document["resolve_enabled"] = True
    store = FakeConfigStore(
        path=str(tmp_path / "config.toml"),
        text=document_to_toml(document),
        document=document,
    )

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            resolve_switch = _element(user, "ui-config-resolve-enabled")
            assert resolve_switch.value is True
            _set_value(user, "ui-config-resolve-enabled", False)
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")

    asyncio.run(scenario())

    assert store.saved_documents[0]["resolve_enabled"] is False


def test_invalid_cap_shows_problem_cause_and_fix(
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
            _set_value(user, "ui-config-cap-claims_per_paper", 0)
            _click(user, "ui-config-save")
            await user.should_see("caps.claims_per_paper must be at least 1")
            await user.should_see("the value is 0")
            await user.should_see("enter 1 or more for caps.claims_per_paper")
            await user.should_not_see("Traceback")
            assert _element(user, "ui-config-cap-claims_per_paper").value == 0

    asyncio.run(scenario())

    assert store.saved_documents == []


def test_empty_provider_required_field_shows_an_error(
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
            _click(user, "ui-config-provider-add")
            _click(user, "ui-config-save")
            await user.should_see("a provider is missing its id")
            await user.should_see("provider card 2 has an empty id")
            await user.should_see('enter an id such as "openrouter"')

    asyncio.run(scenario())

    assert store.saved_documents == []


def test_store_error_is_rendered_without_writing(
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
            _click(user, "ui-config-save")
            await user.should_see("the configuration is not valid")
            await user.should_see("claims_per_paper must be a positive integer")
            await user.should_see("set claims_per_paper to a positive integer")
            await user.should_not_see("Traceback")

    asyncio.run(scenario())

    assert store.saved_documents == []


def test_advanced_toml_shows_the_same_saved_document(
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
            _set_value(user, "ui-config-cap-claims_per_paper", 8)
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")
            _click(user, "ui-config-tab-advanced")
            await user.should_see("Document (TOML)", retries=20)
            editor = _element(user, "ui-config-editor")
            assert "claims_per_paper = 8" in str(editor.value)
            parsed = tomllib.loads(str(editor.value))
            assert parsed["caps"]["claims_per_paper"] == 8
            assert parsed["providers"][0]["id"] == "openrouter"

    asyncio.run(scenario())


def test_advanced_save_is_reflected_in_the_form(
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
            _click(user, "ui-config-tab-advanced")
            await user.should_see("Document (TOML)", retries=20)
            _set_value(user, "ui-config-editor", _IMPORTED_TEXT)
            _click(user, "ui-config-save")
            await user.should_see("saved; the next run uses this configuration")
            _click(user, "ui-config-tab-form")
            await user.should_see("Root", retries=20)
            assert _element(user, "ui-config-default-provider").value == "imported"
            assert _element(user, "ui-config-provider-id-0").value == "imported"
            assert _element(user, "ui-config-role-provider-reviewer").value == "imported"
            assert _element(user, "ui-config-cap-claims_per_paper").value == 3

    asyncio.run(scenario())

    assert store.saved == [_IMPORTED_TEXT]


def test_validate_checks_the_form_without_writing(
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
            _click(user, "ui-config-validate")
            await user.should_see("valid")

    asyncio.run(scenario())

    assert len(store.exported_documents) == 1
    assert store.saved_documents == []


def test_import_updates_the_form_and_the_editor(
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
            assert _element(user, "ui-config-provider-id-0").value == "imported"
            assert _element(user, "ui-config-role-provider-reviewer").value == "imported"
            assert _element(user, "ui-config-editor").value == _IMPORTED_TEXT

    asyncio.run(scenario())

    assert store.imported == [_IMPORTED_TEXT]


def test_import_error_is_visible_and_keeps_both_views(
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
            assert _element(user, "ui-config-provider-id-0").value == "openrouter"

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
            _click(user, "ui-config-export")
            await user.should_see("exported; the downloaded document contains no key values")

    asyncio.run(scenario())

    assert len(store.exported_documents) == 1
    assert captured["filename"] == "config.toml"
    src = captured["src"]
    assert isinstance(src, bytes)
    document = src.decode("utf-8")
    assert "[caps]" in document
    assert "claims_per_paper" in document
    assert "sk-" not in document


def test_reset_requires_confirmation_and_reloads_the_form(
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
            _click(user, "ui-config-reset")
            await user.should_see("Reset the configuration?")
            assert store.resets == 0
            _click(user, "ui-config-reset-confirm")
            await user.should_see("reset; the previous file was backed up", retries=20)
            await user.should_see("timestamped sibling")
            assert _element(user, "ui-config-provider-id-0").value == "example"
            assert _element(user, "ui-config-cap-claims_per_paper").value == 1
            assert _element(user, "ui-config-editor").value == _EXAMPLE_TEXT

    asyncio.run(scenario())

    assert store.resets == 1


def test_load_example_fills_the_form_and_editor_without_writing(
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
            _click(user, "ui-config-example")
            await user.should_see("example loaded into the form and editor; nothing was written")
            assert _element(user, "ui-config-provider-id-0").value == "example"
            assert _element(user, "ui-config-provider-api-key-env-0").value == (
                "AIVONY_EXAMPLE_KEY"
            )
            assert _element(user, "ui-config-editor").value == _EXAMPLE_TEXT

    asyncio.run(scenario())

    assert store.saved_documents == []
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


def _vision_store(tmp_path: Path, *, ready: bool) -> FakeConfigStore:
    """Build a store whose vision role is either ready or below the context bound."""
    document = _parsed(_CONFIG_TEXT)
    provider_list = cast(list[dict[str, Any]], document["providers"])
    provider_list[0]["supports_vision"] = True
    provider_list[0]["supports_json"] = True
    provider_list[0]["max_context"] = 128000 if ready else 2048
    document["roles"]["vision"] = {"provider_id": "openrouter", "model": "vision-model"}
    return FakeConfigStore(
        path=str(tmp_path / "config.toml"),
        text=document_to_toml(document),
        document=document,
    )


def test_roles_are_split_into_required_and_optional_sections(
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
            await user.should_see("Required roles")
            await user.should_see("Optional roles")
            for role in ("classifier", "extractor", "reviewer"):
                assert _has_marker(user, f"ui-config-role-provider-{role}")
            for role in ("summarizer", "inspector", "vision"):
                assert _has_marker(user, f"ui-config-role-provider-{role}")
            await user.should_see("collection summary prose")
            await user.should_see("tool loop with --allow-exec")
            await user.should_see("figure transcription with --vision")

    asyncio.run(scenario())


def test_removing_a_provider_updates_role_options_and_warns(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = _two_provider_store(tmp_path)

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/settings")
            _set_value(user, "ui-config-role-provider-reviewer", "openai")
            assert _element(user, "ui-config-role-provider-reviewer").value == "openai"

            _click(user, "ui-config-provider-remove-1")

            select = _element(user, "ui-config-role-provider-reviewer")
            assert "openai" not in list(select.options)
            await user.should_see("provider 'openai' no longer exists; choose another")
            await user.should_see(
                "role 'reviewer' references unknown provider 'openai'",
                retries=20,
            )
            assert store.validated_documents, "the live panel must validate on change"
            assert store.validated_documents[-1]["roles"]["reviewer"]["provider_id"] == "openai"
            assert store.saved_documents == []

    asyncio.run(scenario())


def test_adding_a_provider_updates_the_role_options(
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
            _click(user, "ui-config-provider-add")
            _set_value(user, "ui-config-provider-id-1", "local")

            assert "local" in list(_element(user, "ui-config-role-provider-reviewer").options)
            assert "local" in list(_element(user, "ui-config-default-provider").options)

    asyncio.run(scenario())


def test_live_validation_reports_a_non_positive_cap_without_saving(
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
            _set_value(user, "ui-config-cap-data_checks_per_paper", 0)
            await user.should_see(
                "caps.data_checks_per_paper must be at least 1",
                retries=20,
            )
            await user.should_see("Fix these before saving:", retries=2)
            assert store.saved_documents == []

    asyncio.run(scenario())


def test_all_caps_stay_editable_and_execution_policy_leaves_the_form(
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
            for name in (
                "claims_per_paper",
                "vision_calls_per_paper",
                "reviewer_tool_calls",
                "inspector_tool_calls",
                "data_checks_per_paper",
                "preview_rows",
                "preview_chars",
            ):
                assert _has_marker(user, f"ui-config-cap-{name}")
                assert _element(user, f"ui-config-cap-{name}").enabled
            await user.should_see("These are maximums; the pipeline may use fewer.")
            assert not _has_marker(user, "ui-config-execution-policy")
            await user.should_see("execution_policy lives in Advanced TOML")

    asyncio.run(scenario())


def test_new_run_warns_when_vision_has_no_configured_role(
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
            await user.open("/new-run")
            _click(user, "ui-vision-enabled")
            await user.should_see(
                "Vision is enabled but no vision role/provider is configured",
                retries=2,
            )
            await user.should_see("no vision role is configured", retries=2)

    asyncio.run(scenario())


def test_new_run_stays_quiet_when_vision_is_ready(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = _vision_store(tmp_path, ready=True)

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/new-run")
            _click(user, "ui-vision-enabled")
            await asyncio.sleep(0.1)
            assert _element(user, "ui-vision-warning").text == ""

    asyncio.run(scenario())


def test_new_run_warns_when_vision_provider_is_too_small(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    _ui, build_pages = ui_api
    store = _vision_store(tmp_path, ready=False)

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            await user.open("/new-run")
            _click(user, "ui-vision-enabled")
            await user.should_see("max_context below the 4096", retries=2)

    asyncio.run(scenario())


def test_new_run_says_vision_cannot_be_verified_without_a_store(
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
            await user.open("/new-run")
            _click(user, "ui-vision-enabled")
            await user.should_see("cannot verify vision configuration", retries=2)

    asyncio.run(scenario())


def test_header_title_links_back_to_runs(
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
            home: Any = _element(user, "ui-home-link")
            assert home.text == "AIvony"
            assert home._props["href"] == "/"
            _click(user, "ui-home-link")
            await user.should_see("No runs in this session yet.", retries=20)

    asyncio.run(scenario())


def test_repeated_provider_and_role_edits_keep_the_live_timer_healthy(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    nicegui: Any = __import__("nicegui")
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))
    errors: list[Exception] = []

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            nicegui.app.on_exception(errors.append)
            await user.open("/settings")

            # Let the first debounce window finish. The old implementation
            # created a one-shot timer here and NiceGUI removed it by itself.
            _set_value(user, "ui-config-cap-data_checks_per_paper", 4)
            await asyncio.sleep(0.45)
            _set_value(user, "ui-config-provider-id-0", "renamed")
            await user.should_see(
                "default_provider 'openrouter' is not a configured provider",
                retries=20,
            )

            _set_value(user, "ui-config-role-provider-reviewer", "renamed")
            _set_value(user, "ui-config-cap-data_checks_per_paper", 0)
            await user.should_see(
                "caps.data_checks_per_paper must be at least 1",
                retries=20,
            )

            _click(user, "ui-config-provider-remove-0")
            await user.should_see(
                "provider 'renamed' no longer exists; choose another",
                retries=2,
            )
            _click(user, "ui-config-provider-add")
            _set_value(user, "ui-config-provider-id-0", "local")
            await asyncio.sleep(0.5)

    asyncio.run(scenario())

    assert errors == []


def test_provider_field_edits_trigger_live_validation(
    tmp_path: Path,
    ui_api: tuple[Any, Any],
) -> None:
    nicegui: Any = __import__("nicegui")
    _ui, build_pages = ui_api
    store = FakeConfigStore(path=str(tmp_path / "config.toml"))
    errors: list[Exception] = []

    async def scenario() -> None:
        async with _user(
            factory=_factory,
            state=UiState(),
            config_store=store,
            build_pages=build_pages,
        ) as user:
            nicegui.app.on_exception(errors.append)
            await user.open("/settings")

            _click(user, "ui-config-provider-add")
            _set_value(user, "ui-config-provider-id-1", "hola")
            await user.should_see(
                "provider 'hola' is missing its base_url",
                retries=20,
            )

            _set_value(user, "ui-config-provider-base-url-1", "https://opencode.ai")
            await user.should_see(
                "provider 'hola' is missing its api_key_env",
                retries=20,
            )

            _set_value(user, "ui-config-provider-api-key-env-1", "AIVONY_HOLA_KEY")
            await user.should_see("The current form is valid.", retries=20)
            await asyncio.sleep(0.45)

            before = len(store.validated_documents)
            _set_value(user, "ui-config-provider-tier-1", "paid")
            await asyncio.sleep(0.45)
            assert len(store.validated_documents) > before
            assert store.validated_documents[-1]["providers"][1]["tier"] == "paid"
            await user.should_see("The current form is valid.", retries=2)

            before = len(store.validated_documents)
            _set_value(user, "ui-config-provider-api-key-env-1", "AIVONY_HOLA_KEY_2")
            await asyncio.sleep(0.45)
            assert len(store.validated_documents) > before
            assert (
                store.validated_documents[-1]["providers"][1]["api_key_env"] == "AIVONY_HOLA_KEY_2"
            )

            before = len(store.validated_documents)
            _set_value(user, "ui-config-provider-max-context-1", 4096)
            _set_value(user, "ui-config-provider-supports-tools-1", True)
            await asyncio.sleep(0.45)
            assert len(store.validated_documents) > before
            provider = store.validated_documents[-1]["providers"][1]
            assert provider["max_context"] == 4096
            assert provider["supports_tools"] is True
            await user.should_see("The current form is valid.", retries=2)

    asyncio.run(scenario())

    assert errors == []
