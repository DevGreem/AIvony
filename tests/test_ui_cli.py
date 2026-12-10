"""CLI tests for the optional ``aivony ui`` command.

The runner is faked, so these tests never import NiceGUI and run in the core
suite. They cover the missing-extra exit, option forwarding, the factory
construction, and startup errors.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import aivony.cli.main as main_module
from aivony.cli.main import app
from aivony.service import DefaultRunHistory, ReviewService
from aivony.types import AppConfig
from aivony.ui import UiRunner, UiUnavailable


def _invoke(args: list[str]) -> Any:
    """Run the CLI with the given arguments."""
    return CliRunner().invoke(app, args)


def test_help_lists_the_ui_command() -> None:
    result = _invoke(["--help"])

    assert result.exit_code == 0
    assert "ui" in result.output
    assert "browser" in result.output.lower()


def test_missing_extra_exits_two_with_an_install_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_loader() -> UiRunner:
        raise UiUnavailable("the optional 'ui' extra is not installed")

    monkeypatch.setattr(main_module, "load_runner", failing_loader)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 2
    assert "ui" in result.output.lower()
    assert "extra" in result.output.lower()
    assert "uv sync --extra ui" in result.output
    assert "pip install" in result.output


def test_missing_extra_is_reported_before_bad_configuration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "config.toml"
    _ = config.write_text("not toml [", encoding="utf-8")
    monkeypatch.setenv("AIVONY_CONFIG", str(config))

    def failing_loader() -> UiRunner:
        raise UiUnavailable("the optional 'ui' extra is not installed")

    monkeypatch.setattr(main_module, "load_runner", failing_loader)

    result = _invoke(["ui"])

    assert result.exit_code == 2
    assert "uv sync --extra ui" in result.output
    assert "invalid TOML" not in result.output


def test_runner_receives_host_port_and_open_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    calls: list[dict[str, Any]] = []

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        calls.append(
            {
                "factory": factory,
                "host": host,
                "port": port,
                "open_browser": open_browser,
            }
        )

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--port", "0", "--no-open"])

    assert result.exit_code == 0
    assert len(calls) == 1
    call = calls[0]
    assert call["host"] == "127.0.0.1"
    assert call["port"] == 0
    assert call["open_browser"] is False


def test_factory_builds_the_real_service(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    captured: list[Any] = []

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del host, port, open_browser
        captured.append(
            factory(mock=True, allow_in_repo=False, manifest=None, out=None, debug=False)
        )

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    assert len(captured) == 1
    assert isinstance(captured[0], ReviewService)


def test_factory_forwards_execution_vision_and_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    captured: list[dict[str, Any]] = []

    class RecordingService(ReviewService):
        """Record the keyword arguments while building the real service."""

        def __init__(self, config: AppConfig, **kwargs: Any) -> None:
            super().__init__(config, **kwargs)
            captured.append(kwargs)

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del host, port, open_browser, config_store, history
        _ = factory(
            mock=False,
            allow_in_repo=False,
            manifest=None,
            out=None,
            debug=False,
            name="baseline",
            no_cache=True,
            execution_consent="allowed",
            vision_enabled=True,
            resolve_enabled=True,
            too_long_policy="summarize",
        )

    monkeypatch.setattr(main_module, "ReviewService", RecordingService)
    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    assert len(captured) == 1
    assert captured[0]["execution_consent"] == "allowed"
    assert captured[0]["vision_enabled"] is True
    assert captured[0]["resolve_enabled"] is True
    assert captured[0]["too_long_policy"] == "summarize"
    assert captured[0]["no_cache"] is True
    assert captured[0]["name"] == "baseline"


def test_factory_reloads_the_configuration_for_each_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    loads: list[AppConfig] = []
    services: list[ReviewService] = []

    def fake_load() -> AppConfig:
        config = AppConfig()
        loads.append(config)
        return config

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del host, port, open_browser, config_store
        for _ in range(2):
            services.append(
                factory(mock=True, allow_in_repo=False, manifest=None, out=None, debug=False)
            )

    monkeypatch.setattr(main_module, "load_app_config", fake_load)
    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    # One validation load at startup, then one fresh load per factory call.
    assert len(loads) == 3
    assert len(services) == 2
    assert services[0] is not services[1]


def test_runner_receives_the_injected_config_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    module = types.ModuleType("aivony.service.config_io")
    captured: list[Any] = []

    class FakeStore:
        """A structural ConfigStore stand-in."""

        def path(self) -> str:
            return str(tmp_path / "config.toml")

        def load_text(self) -> str:
            return ""

        def example_text(self) -> str:
            return ""

        def save_text(self, text: str) -> None:
            del text

        def import_text(self, text: str) -> None:
            del text

        def export_text(self, text: str) -> str:
            return text

        def reset(self) -> str:
            return ""

    module.__dict__["DefaultConfigStore"] = FakeStore
    monkeypatch.setitem(sys.modules, "aivony.service.config_io", module)

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser
        captured.append(config_store)

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    assert len(captured) == 1
    assert isinstance(captured[0], FakeStore)


def test_missing_config_backend_passes_no_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    module = types.ModuleType("aivony.service.config_io")
    captured: list[Any] = []

    monkeypatch.setitem(sys.modules, "aivony.service.config_io", module)

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser
        captured.append(config_store)

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    assert captured == [None]


def test_runner_receives_the_injected_history(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    captured: list[Any] = []

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser, config_store
        captured.append(history)

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    assert len(captured) == 1
    assert isinstance(captured[0], DefaultRunHistory)


def test_missing_history_backend_passes_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    module = types.ModuleType("aivony.service.history")
    captured: list[Any] = []

    monkeypatch.setitem(sys.modules, "aivony.service.history", module)

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser, config_store
        captured.append(history)

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--no-open"])

    assert result.exit_code == 0
    assert captured == [None]


def test_browser_opens_by_default(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    opened: list[bool] = []

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port
        opened.append(open_browser)

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui"])

    assert result.exit_code == 0
    assert opened == [True]


def test_out_of_range_port_is_rejected_before_starting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    started = False

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        nonlocal started
        del factory, host, port, open_browser
        started = True

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--port", "70000"])

    assert result.exit_code == 2
    assert "out of range" in result.output
    assert not started


def test_empty_host_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui", "--host", ""])

    assert result.exit_code == 2
    assert "--host" in result.output


def test_bad_configuration_exits_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / "config.toml"
    _ = config.write_text("not toml [", encoding="utf-8")
    monkeypatch.setenv("AIVONY_CONFIG", str(config))

    def fake_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser

    monkeypatch.setattr(main_module, "load_runner", lambda: fake_runner)

    result = _invoke(["ui"])

    assert result.exit_code == 2
    assert "invalid TOML" in result.output


def test_bind_error_exits_two_without_a_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))

    def failing_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser
        raise OSError("address already in use")

    monkeypatch.setattr(main_module, "load_runner", lambda: failing_runner)

    result = _invoke(["ui"])

    assert result.exit_code == 2
    assert "cannot start the local UI" in result.output
    assert "address already in use" in result.output
    assert "Traceback" not in result.output


def test_keyboard_interrupt_exits_130(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))

    def interrupted_runner(
        *,
        factory: Any,
        host: str,
        port: int,
        open_browser: bool,
        config_store: Any = None,
        history: Any = None,
    ) -> None:
        del factory, host, port, open_browser
        raise KeyboardInterrupt

    monkeypatch.setattr(main_module, "load_runner", lambda: interrupted_runner)

    result = _invoke(["ui"])

    assert result.exit_code == 130
