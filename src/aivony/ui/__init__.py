"""Optional browser UI for AIvony.

Importing this package never imports NiceGUI: the heavy dependency is loaded
only when the ``ui`` command asks for the runner. The core install and every
other CLI command keep working without the optional extra.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from .state import ServiceFactory


class UiUnavailable(RuntimeError):
    """The optional ``ui`` extra (NiceGUI) is not installed."""


class UiRunner(Protocol):
    """Callable shape of :func:`aivony.ui.app.run_ui`."""

    def __call__(
        self,
        *,
        factory: ServiceFactory,
        host: str,
        port: int,
        open_browser: bool,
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


__all__ = ["UiRunner", "UiUnavailable", "load_runner"]
