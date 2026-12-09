"""Optional browser UI and native desktop shell for AIvony.

Importing this package never imports NiceGUI: the heavy dependency is loaded
only when the ``ui`` command asks for the runner. The desktop shell imports
pywebview even later, only when the ``desktop`` command runs. The core install
and every other CLI command keep working without either optional extra.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from .native import DesktopStartError, DesktopUnavailable, run_desktop

if TYPE_CHECKING:
    from .state import ConfigStore, RunHistory, ServiceFactory


class UiUnavailable(RuntimeError):
    """The optional ``ui`` extra (NiceGUI) is not installed."""


class UiRunner(Protocol):
    """Callable shape of :func:`aivony.ui.app.run_ui`."""

    def __call__(
        self,
        *,
        factory: ServiceFactory,
        config_store: ConfigStore | None = None,
        history: RunHistory | None = None,
        host: str,
        port: int,
        open_browser: bool,
    ) -> None: ...


class DesktopRunner(Protocol):
    """Callable shape of :func:`aivony.ui.native.run_desktop`."""

    def __call__(
        self,
        *,
        host: str,
        port: int,
        open_window: bool,
    ) -> None: ...


def load_runner() -> UiRunner:
    """Import the NiceGUI runner or report the missing optional extra.

    Raises:
        UiUnavailable: when NiceGUI (or one of its modules) is not installed.
            A missing unrelated module is re-raised unchanged so a real bug is
            not misreported as a missing extra.
    """
    try:
        from .app import run_ui
    except ModuleNotFoundError as error:
        name = error.name or ""
        if name == "nicegui" or name.startswith("nicegui."):
            raise UiUnavailable("the optional 'ui' extra is not installed") from None
        raise
    return run_ui


def load_desktop_runner() -> DesktopRunner:
    """Return the native shell entry point.

    The module itself imports only the standard library and the UI security
    helpers; the missing ``desktop`` extra is reported by :func:`run_desktop`
    after the server URL is known, so the fallback can print that URL.
    """
    return run_desktop


__all__ = [
    "DesktopRunner",
    "DesktopStartError",
    "DesktopUnavailable",
    "UiRunner",
    "UiUnavailable",
    "load_desktop_runner",
    "load_runner",
    "run_desktop",
]
