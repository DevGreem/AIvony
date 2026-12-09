"""Optional native window over the local browser UI.

The desktop shell is deliberately thin: it starts the existing ``aivony ui``
server in a child process, reads the one-time local URL it prints, and hands
that URL to pywebview. It owns no screen, no view model, and no business rule,
and it never imports the store or the review pipeline.

pywebview is imported only when the ``desktop`` command runs, so the core
install and the browser UI keep working without the optional ``desktop``
extra. When the extra or the platform webview is missing, the shell keeps the
URL available for the documented fallback instead of failing silently.
"""

from __future__ import annotations

import importlib
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager, suppress
from typing import IO, Any, Protocol, cast
from urllib.parse import parse_qs, urlsplit

from .security import AUTH_PATH

_URL_PREFIX = "AIvony UI: "
_STARTUP_TIMEOUT_SECONDS = 30.0
_READY_TIMEOUT_SECONDS = 15.0
_STOP_TIMEOUT_SECONDS = 5.0
_WINDOW_TITLE = "AIvony"
_WINDOW_WIDTH = 1280
_WINDOW_HEIGHT = 900
_MIN_WINDOW_WIDTH = 800
_MIN_WINDOW_HEIGHT = 600
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOOPBACK_BIND = "127.0.0.1"
# The child must behave like a normal process even when the parent runs under
# pytest; otherwise NiceGUI switches to its test mode and never starts a server.
_INHERITED_TEST_ENV = ("PYTEST_CURRENT_TEST", "PYTEST_VERSION", "NICEGUI_USER_SIMULATION")


class DesktopUnavailable(RuntimeError):
    """The desktop extra, pywebview, or the platform webview is unavailable."""


class DesktopStartError(RuntimeError):
    """The local browser UI server could not be started or stopped cleanly."""


class LocalUiServer(Protocol):
    """A running local UI server whose URL carries the one-time token."""

    @property
    def url(self) -> str: ...

    def wait(self) -> None: ...

    def stop(self) -> None: ...


class WebViewModule(Protocol):
    """The slice of pywebview this shell uses."""

    def create_window(
        self,
        title: str,
        url: str | None = None,
        **kwargs: Any,
    ) -> Any: ...

    def start(
        self,
        func: Callable[..., Any] | None = None,
        args: Iterable[Any] | None = None,
        **kwargs: Any,
    ) -> None: ...


ServerStarter = Callable[..., LocalUiServer]
WebViewLoader = Callable[[], WebViewModule]


class _ServerProcess:
    """A child ``aivony ui`` process whose tokenized URL is read from stdout.

    The browser UI owns the server; spawning its public command keeps the
    native shell from duplicating the NiceGUI app, the screens, the token, or
    the ``Host`` check. The reader thread keeps draining the pipe after the URL
    appears so a long run cannot block the child on a full stdout buffer.
    """

    def __init__(self, command: list[str], *, environment: Mapping[str, str]) -> None:
        self._process: subprocess.Popen[str] = subprocess.Popen(
            command,
            env=dict(environment),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        stdout = self._process.stdout
        if stdout is None:  # pragma: no cover - PIPE guarantees a stream
            raise DesktopStartError("the local UI server did not expose its output")
        self._stdout: IO[str] = stdout
        self._url: str | None = None
        self._ready = threading.Event()
        self._reader = threading.Thread(
            target=self._drain,
            name="aivony-desktop-log",
            daemon=True,
        )
        self._reader.start()

    @property
    def url(self) -> str:
        """Return the tokenized URL printed by the browser UI server."""
        if self._url is None:
            raise DesktopStartError("the local UI server has not printed its URL yet")
        return self._url

    def _drain(self) -> None:
        """Forward child output and capture the one-time URL line."""
        try:
            for line in self._stdout:
                if line.startswith(_URL_PREFIX):
                    self._url = line[len(_URL_PREFIX) :].strip()
                    self._ready.set()
                    continue
                _write_stdout(line)
        except (OSError, ValueError):
            # The pipe can close while the process is being stopped.
            pass
        finally:
            self._ready.set()

    def read_url(self, *, timeout: float) -> str:
        """Wait for the tokenized URL, or report that startup failed."""
        if not self._ready.wait(timeout):
            raise DesktopStartError(
                f"the local UI server did not print its URL within {timeout:.0f} seconds"
            )
        if self._url is None:
            code = self._process.poll()
            detail = "" if code is None else f" (exit code {code})"
            raise DesktopStartError("the local UI server exited before printing its URL" + detail)
        return self._url

    def poll(self) -> int | None:
        """Return the child exit code, or ``None`` while it runs."""
        return self._process.poll()

    def wait(self) -> None:
        """Block until the child exits and reject an unexpected failure."""
        code = self._process.wait()
        if code != 0:
            raise DesktopStartError(f"the local UI server exited with code {code}")

    def stop(self) -> None:
        """Terminate the child, escalating to kill if it does not stop."""
        process = self._process
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=_STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=_STOP_TIMEOUT_SECONDS)
        with suppress(OSError, ValueError):
            self._stdout.close()
        self._reader.join(timeout=1.0)


def _write_stdout(text: str) -> None:
    """Write to stdout when the process has one (pythonw may not)."""
    stream = sys.stdout
    if stream is not None:
        _ = stream.write(text)
        stream.flush()


def _child_environment() -> dict[str, str]:
    """Copy the environment without the markers that switch NiceGUI to tests."""
    environment = dict(os.environ)
    for name in _INHERITED_TEST_ENV:
        environment.pop(name, None)
    return environment


def validate_local_url(url: str) -> str:
    """Return ``url`` only when it is the browser UI's tokenized loopback URL.

    The native window must never load a remote address, so the scheme, host,
    port, auth path, and session token are all checked before pywebview sees
    the URL. Any mismatch reports the documented fallback instead.
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise DesktopStartError("the local UI server returned an invalid URL") from None
    if (
        parts.scheme != "http"
        or parts.hostname not in _LOOPBACK_HOSTS
        or parts.username is not None
        or parts.password is not None
    ):
        raise DesktopStartError("the desktop shell only loads a local loopback URL")
    if port is None or port <= 0:
        raise DesktopStartError("the local UI server returned a URL without a port")
    if parts.path != AUTH_PATH:
        raise DesktopStartError("the local UI server returned an unexpected URL path")
    token = parse_qs(parts.query, keep_blank_values=True).get("token", [""])[0]
    if not token:
        raise DesktopStartError("the local UI server returned a URL without a session token")
    if parts.fragment:
        raise DesktopStartError("the local UI server returned a URL with a fragment")
    return url


def _wait_until_reachable(url: str, *, server: _ServerProcess, timeout: float) -> None:
    """Wait for the child to accept connections before opening the window."""
    parts = urlsplit(url)
    host = parts.hostname
    port = parts.port
    if host is None or port is None:  # pragma: no cover - validate_local_url ran first
        raise DesktopStartError("the local UI URL has no host or port")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise DesktopStartError("the local UI server exited before accepting connections")
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise DesktopStartError("the local UI server did not accept connections in time")


def start_ui_server(*, host: str = _LOOPBACK_BIND, port: int = 0) -> LocalUiServer:
    """Start ``aivony ui`` as a child process and wait for its local URL.

    The child prints the tokenized URL with the same token and ``Host``
    allowlist the browser UI uses. The parent only reads that URL; it never
    builds a second server or a second security boundary.
    """
    if host not in _LOOPBACK_HOSTS:
        raise DesktopStartError("the desktop shell only binds to the loopback interface")
    if port < 0 or port > 65535:
        raise DesktopStartError(f"port {port} is out of range")
    command = [
        sys.executable,
        "-m",
        "aivony",
        "ui",
        "--host",
        host,
        "--port",
        str(port),
        "--no-open",
    ]
    server = _ServerProcess(command, environment=_child_environment())
    try:
        url = validate_local_url(server.read_url(timeout=_STARTUP_TIMEOUT_SECONDS))
        _wait_until_reachable(url, server=server, timeout=_READY_TIMEOUT_SECONDS)
    except BaseException:
        server.stop()
        raise
    return server


@contextmanager
def _quiet_pywebview() -> Generator[None]:
    """Suppress pywebview's backend tracebacks during the documented fallback.

    pywebview logs an exception for every backend it cannot load and again
    when the GUI loop fails. Those logs are implementation detail; the desktop
    command reports the same failure as a clean problem and fix.
    """
    logger = logging.getLogger("pywebview")
    previous_level = logger.level
    logger.setLevel(logging.CRITICAL)
    try:
        yield
    finally:
        logger.setLevel(previous_level)


def load_webview() -> WebViewModule:
    """Import pywebview and verify the platform webview is available.

    Importing pywebview succeeds without a GUI backend; the backend is chosen
    lazily on the first window. Initializing it here makes ``--no-open`` fail
    with the documented fallback too, instead of starting a server for a shell
    that could never display.
    """
    try:
        webview_module = importlib.import_module("webview")
        guilib_module = importlib.import_module("webview.guilib")
    except ModuleNotFoundError as error:
        name = error.name or ""
        if name == "webview" or name.startswith("webview."):
            raise DesktopUnavailable(
                "the optional 'desktop' extra (pywebview) is not installed"
            ) from None
        raise
    try:
        guilib: Any = guilib_module
        initialize = cast(Callable[[], Any], guilib.initialize)
        with _quiet_pywebview():
            _ = initialize()
    except Exception as error:  # noqa: BLE001 - missing WebView2/WebKit is the fallback
        detail = str(error).strip() or type(error).__name__
        raise DesktopUnavailable(f"the platform webview is unavailable: {detail}") from None
    return cast(WebViewModule, webview_module)


def _open_window(webview: WebViewModule, url: str) -> None:
    """Create the native window and block until it closes."""
    try:
        with _quiet_pywebview():
            _ = webview.create_window(
                _WINDOW_TITLE,
                url=url,
                width=_WINDOW_WIDTH,
                height=_WINDOW_HEIGHT,
                min_size=(_MIN_WINDOW_WIDTH, _MIN_WINDOW_HEIGHT),
                resizable=True,
                # pywebview disables text selection by default; dossier and
                # evidence text must stay selectable in the native window.
                text_select=True,
            )
            webview.start()
    except Exception as error:  # noqa: BLE001 - platform failures are the fallback
        detail = str(error).strip() or type(error).__name__
        raise DesktopUnavailable(f"the platform webview could not start: {detail}") from None


def run_desktop(
    *,
    host: str = _LOOPBACK_BIND,
    port: int = 0,
    open_window: bool = True,
    server_starter: ServerStarter | None = None,
    webview_loader: WebViewLoader | None = None,
) -> None:
    """Serve the browser UI and optionally open it in a native window.

    ``open_window=False`` is the ``--no-open`` diagnostic mode: the server runs
    and prints its URL, but no window is created. The desktop extra is still
    required so the command never pretends the native shell is available when
    pywebview is missing.
    """
    if host not in _LOOPBACK_HOSTS:
        raise DesktopStartError("the desktop shell only binds to the loopback interface")
    starter: ServerStarter = start_ui_server if server_starter is None else server_starter
    loader: WebViewLoader = load_webview if webview_loader is None else webview_loader
    server = starter(host=host, port=port)
    try:
        url = validate_local_url(server.url)
        _write_stdout(f"AIvony UI: {url}\n")
        try:
            webview = loader()
        except DesktopUnavailable:
            raise
        except ImportError:
            raise DesktopUnavailable(
                "the optional 'desktop' extra (pywebview) is not installed"
            ) from None
        if not open_window:
            server.wait()
            return
        _open_window(webview, url)
    finally:
        server.stop()


__all__ = [
    "DesktopStartError",
    "DesktopUnavailable",
    "LocalUiServer",
    "ServerStarter",
    "WebViewLoader",
    "WebViewModule",
    "load_webview",
    "run_desktop",
    "start_ui_server",
    "validate_local_url",
]
