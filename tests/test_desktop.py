"""Tests for the optional native desktop shell.

The shell is exercised with a fake server and a fake webview, so the core
suite never starts a GUI or requires pywebview. The real-server test skips
without NiceGUI, and the real-window test is opt-in and skips without a
display or pywebview.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

import aivony.cli.main as main_module
from aivony.cli.main import app
from aivony.ui import (
    DesktopStartError,
    DesktopUnavailable,
    UiRunner,
    UiUnavailable,
    native,
)
from aivony.ui.native import LocalUiServer, WebViewModule

_REPO_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_URL = "http://127.0.0.1:43210/__aivony/auth?token=fixed-token"


def _starter_for(server: FakeServer) -> native.ServerStarter:
    """Return a starter that always yields ``server``."""

    def starter(*, host: str, port: int) -> LocalUiServer:
        del host, port
        return server

    return starter


def _invoke(args: list[str]) -> Any:
    """Run the CLI with the given arguments."""
    return CliRunner().invoke(app, args)


class FakeServer:
    """Stand-in for a running local UI server."""

    def __init__(self, url: str) -> None:
        self._url: str = url
        self.waits: int = 0
        self.stops: int = 0

    @property
    def url(self) -> str:
        return self._url

    def wait(self) -> None:
        self.waits += 1

    def stop(self) -> None:
        self.stops += 1


class FakeWebView:
    """Stand-in for the pywebview module."""

    def __init__(self, *, start_error: BaseException | None = None) -> None:
        self.windows: list[tuple[str, str | None, dict[str, Any]]] = []
        self.starts: int = 0
        self.start_error: BaseException | None = start_error

    def create_window(
        self,
        title: str,
        url: str | None = None,
        **kwargs: Any,
    ) -> object:
        self.windows.append((title, url, kwargs))
        return object()

    def start(
        self,
        func: Any = None,
        args: Any = None,
        **kwargs: Any,
    ) -> None:
        del func, args, kwargs
        self.starts += 1
        if self.start_error is not None:
            raise self.start_error


def _fake_ui_runner(**kwargs: Any) -> None:
    """A browser runner that is loaded but never called by ``desktop``."""
    del kwargs
    raise AssertionError("desktop must not start a second browser runner")


def _raise_missing_webview() -> WebViewModule:
    raise ImportError("No module named 'webview'", name="webview")


def _allow_ui_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main_module, "load_runner", lambda: _fake_ui_runner)


def test_help_lists_the_desktop_command() -> None:
    result = _invoke(["--help"])

    assert result.exit_code == 0
    assert "desktop" in result.output
    assert "native" in result.output.lower()


def test_fake_window_receives_the_local_url(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = FakeServer(_LOCAL_URL)
    webview = FakeWebView()
    starter_calls: list[dict[str, Any]] = []

    def starter(**kwargs: Any) -> LocalUiServer:
        starter_calls.append(kwargs)
        return server

    native.run_desktop(
        port=0,
        server_starter=starter,
        webview_loader=lambda: webview,
    )

    assert starter_calls == [{"host": "127.0.0.1", "port": 0}]
    assert len(webview.windows) == 1
    title, url, kwargs = webview.windows[0]
    assert title == "AIvony"
    assert url == _LOCAL_URL
    assert kwargs["width"] > 0
    assert kwargs["text_select"] is True
    assert webview.starts == 1
    assert server.stops == 1
    assert f"AIvony UI: {_LOCAL_URL}" in capsys.readouterr().out


def test_no_open_starts_the_server_without_a_window(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = FakeServer(_LOCAL_URL)
    webview = FakeWebView()

    native.run_desktop(
        open_window=False,
        server_starter=_starter_for(server),
        webview_loader=lambda: webview,
    )

    assert webview.windows == []
    assert webview.starts == 0
    assert server.waits == 1
    assert server.stops == 1
    assert _LOCAL_URL in capsys.readouterr().out


def test_missing_webview_prints_the_url_and_reports_the_fallback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = FakeServer(_LOCAL_URL)

    with pytest.raises(DesktopUnavailable, match="desktop"):
        native.run_desktop(
            server_starter=_starter_for(server),
            webview_loader=_raise_missing_webview,
        )

    output = capsys.readouterr().out
    assert f"AIvony UI: {_LOCAL_URL}" in output
    assert server.stops == 1


def test_platform_start_failure_is_reported_as_unavailable(
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = FakeServer(_LOCAL_URL)
    webview = FakeWebView(start_error=RuntimeError("WebKitGTK is missing"))

    with pytest.raises(DesktopUnavailable, match="WebKitGTK is missing"):
        native.run_desktop(
            server_starter=_starter_for(server),
            webview_loader=lambda: webview,
        )

    assert _LOCAL_URL in capsys.readouterr().out
    assert server.stops == 1


def test_remote_url_is_rejected_before_the_window_opens() -> None:
    server = FakeServer("http://example.com/__aivony/auth?token=remote")
    webview = FakeWebView()

    with pytest.raises(DesktopStartError, match="local loopback"):
        native.run_desktop(
            server_starter=_starter_for(server),
            webview_loader=lambda: webview,
        )

    assert webview.windows == []
    assert server.stops == 1


def test_load_webview_reports_the_missing_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "webview", None)

    with pytest.raises(DesktopUnavailable, match="desktop"):
        native.load_webview()


def test_load_webview_reports_a_missing_platform_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guilib: Any = pytest.importorskip("webview.guilib")

    def failing_initialize() -> None:
        raise RuntimeError("no WebKit backend")

    monkeypatch.setattr(guilib, "initialize", failing_initialize)

    with pytest.raises(DesktopUnavailable, match="no WebKit backend"):
        native.load_webview()


def test_load_webview_suppresses_backend_tracebacks(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    guilib: Any = pytest.importorskip("webview.guilib")
    logger = logging.getLogger("pywebview")

    def failing_initialize() -> None:
        logger.exception("the backend exploded")
        raise RuntimeError("no WebKit backend")

    monkeypatch.setattr(guilib, "initialize", failing_initialize)

    with caplog.at_level(logging.DEBUG), pytest.raises(DesktopUnavailable):
        native.load_webview()

    assert "the backend exploded" not in caplog.text


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:1234/__aivony/auth?token=abc",
        "http://localhost:1234/__aivony/auth?token=abc",
        "http://[::1]:1234/__aivony/auth?token=abc",
    ],
)
def test_validate_local_url_accepts_loopback(url: str) -> None:
    assert native.validate_local_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com:1234/__aivony/auth?token=abc",
        "https://127.0.0.1:1234/__aivony/auth?token=abc",
        "http://127.0.0.1:1234/__aivony/other?token=abc",
        "http://127.0.0.1:1234/__aivony/auth",
        "http://user:pass@127.0.0.1:1234/__aivony/auth?token=abc",
        "http://127.0.0.1/__aivony/auth?token=abc",
        "http://127.0.0.1:1234/__aivony/auth?token=abc#fragment",
    ],
)
def test_validate_local_url_rejects_non_local_or_incomplete_urls(url: str) -> None:
    with pytest.raises(DesktopStartError):
        native.validate_local_url(url)


def test_desktop_forwards_port_and_open_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_ui_runner(monkeypatch)
    calls: list[dict[str, Any]] = []

    def runner(*, host: str, port: int, open_window: bool) -> None:
        calls.append({"host": host, "port": port, "open_window": open_window})

    monkeypatch.setattr(main_module, "load_desktop_runner", lambda: runner)

    result = _invoke(["desktop", "--port", "4321"])

    assert result.exit_code == 0
    assert calls == [{"host": "127.0.0.1", "port": 4321, "open_window": True}]


def test_desktop_no_open_turns_the_window_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_ui_runner(monkeypatch)
    calls: list[bool] = []

    def runner(*, host: str, port: int, open_window: bool) -> None:
        del host, port
        calls.append(open_window)

    monkeypatch.setattr(main_module, "load_desktop_runner", lambda: runner)

    result = _invoke(["desktop", "--no-open"])

    assert result.exit_code == 0
    assert calls == [False]


def test_desktop_missing_ui_extra_exits_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failing_loader() -> UiRunner:
        raise UiUnavailable("the optional 'ui' extra is not installed")

    monkeypatch.setattr(main_module, "load_runner", failing_loader)

    result = _invoke(["desktop", "--no-open"])

    assert result.exit_code == 2
    assert "uv sync --extra ui" in result.output
    assert "Traceback" not in result.output


def test_desktop_missing_webview_exits_two_with_the_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_ui_runner(monkeypatch)
    server = FakeServer(_LOCAL_URL)

    def runner(*, host: str, port: int, open_window: bool) -> None:
        native.run_desktop(
            host=host,
            port=port,
            open_window=open_window,
            server_starter=_starter_for(server),
            webview_loader=_raise_missing_webview,
        )

    monkeypatch.setattr(main_module, "load_desktop_runner", lambda: runner)

    result = _invoke(["desktop", "--no-open"])

    assert result.exit_code == 2
    assert _LOCAL_URL in result.output
    assert f"AIvony UI: {_LOCAL_URL}" in result.output
    assert "aivony ui" in result.output
    assert "uv sync --extra ui --extra desktop" in result.output
    assert "Traceback" not in result.output
    assert server.stops == 1


def test_desktop_start_error_exits_two(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_ui_runner(monkeypatch)

    def runner(*, host: str, port: int, open_window: bool) -> None:
        del host, port, open_window
        raise DesktopStartError("the local UI server did not print its URL")

    monkeypatch.setattr(main_module, "load_desktop_runner", lambda: runner)

    result = _invoke(["desktop"])

    assert result.exit_code == 2
    assert "did not print its URL" in result.output
    assert "aivony ui" in result.output
    assert "Traceback" not in result.output


def test_desktop_out_of_range_port_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_ui_runner(monkeypatch)
    started = False

    def runner(*, host: str, port: int, open_window: bool) -> None:
        nonlocal started
        del host, port, open_window
        started = True

    monkeypatch.setattr(main_module, "load_desktop_runner", lambda: runner)

    result = _invoke(["desktop", "--port", "70000"])

    assert result.exit_code == 2
    assert "out of range" in result.output
    assert not started


def test_desktop_keyboard_interrupt_exits_130(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _allow_ui_runner(monkeypatch)

    def runner(*, host: str, port: int, open_window: bool) -> None:
        del host, port, open_window
        raise KeyboardInterrupt

    monkeypatch.setattr(main_module, "load_desktop_runner", lambda: runner)

    result = _invoke(["desktop"])

    assert result.exit_code == 130


def test_native_module_imports_no_ui_toolkit_or_pipeline() -> None:
    code = """
import sys

import aivony.ui.native

for name in ("nicegui", "webview"):
    assert name not in sys.modules, f"importing the native shell must not import {name}"

forbidden = (
    "aivony.store",
    "aivony.parse",
    "aivony.review",
    "aivony.validate",
    "aivony.service",
)
bad = [name for name in forbidden if name in sys.modules]
if bad:
    print("forbidden imports:", bad)
    raise SystemExit(1)
print("ok")
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "AIVONY_CONFIG": "/nonexistent/aivony-desktop-test.toml"},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok" in result.stdout


def test_real_server_prints_a_tokenized_loopback_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("nicegui")
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    server = native.start_ui_server()

    try:
        assert server.url.startswith("http://127.0.0.1:")
        assert native.validate_local_url(server.url) == server.url
    finally:
        server.stop()


@pytest.mark.skipif(
    os.environ.get("AIVONY_DESKTOP_SMOKE") != "1",
    reason="set AIVONY_DESKTOP_SMOKE=1 to open a real native window",
)
def test_real_native_window_opens_and_closes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("nicegui")
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        pytest.skip("no display server for a native window")
    try:
        _ = native.load_webview()
    except DesktopUnavailable as error:
        pytest.skip(f"the platform webview is unavailable: {error}")
    webview: Any = pytest.importorskip("webview")
    monkeypatch.setenv("AIVONY_CONFIG", str(tmp_path / "missing.toml"))
    server = native.start_ui_server()
    window: Any = None

    def close() -> None:
        time.sleep(1.0)
        window.destroy()

    try:
        window = webview.create_window("AIvony test", server.url, width=640, height=480)
        assert window is not None
        webview.start(close)
    finally:
        server.stop()
