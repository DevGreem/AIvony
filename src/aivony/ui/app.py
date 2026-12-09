"""Start the local NiceGUI server for the browser UI.

This module owns the server lifecycle and security wiring; :mod:`aivony.ui.screens`
registers the pages. NiceGUI is imported dynamically so the CLI can load this
module only when the optional extra is present, and pyright can still analyze
the core install.
"""

from __future__ import annotations

import secrets
from typing import Any

from .screens import build_pages
from .security import (
    LocalOnlyMiddleware,
    allowed_hosts,
    auth_path,
    auth_url,
    choose_port,
    is_loopback_bind,
)
from .state import ConfigStore, RunHistory, ServiceFactory, UiState

# NiceGUI is optional; the dynamic import lets pyright analyze the core install.
_nicegui: Any = __import__("nicegui")
app: Any = _nicegui.app
ui: Any = _nicegui.ui


def run_ui(
    *,
    factory: ServiceFactory,
    config_store: ConfigStore | None = None,
    history: RunHistory | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    open_browser: bool = True,
) -> None:
    """Serve the UI and block until the server stops.

    The token is printed once as part of the URL and is exchanged for an
    HttpOnly SameSite=Strict cookie by ``LocalOnlyMiddleware``. Defaults bind
    to loopback and choose a free port when ``port`` is zero. ``config_store``
    is injected into the Settings page; ``None`` renders an unavailable state
    and leaves every other page working. ``history`` lists and loads previous
    runs published under the output root; ``None`` keeps the UI limited to the
    runs started in this process.
    """
    chosen_port = choose_port(host, port)
    token = secrets.token_urlsafe(32)
    state = UiState()
    build_pages(
        factory=factory,
        state=state,
        config_store=config_store,
        history=history,
    )
    app.add_middleware(
        LocalOnlyMiddleware,
        token=token,
        allowed_hosts=allowed_hosts(host, chosen_port),
    )
    url = auth_url(host, chosen_port, token)
    print(f"AIvony UI: {url}", flush=True)
    if not is_loopback_bind(host):
        print(
            f"warning: binding to {host} exposes the UI beyond this machine. "
            "The default 127.0.0.1 keeps it local.",
            flush=True,
        )
    ui.run(
        host=host,
        port=chosen_port,
        # A bare "/" would be rejected without the cookie. Let NiceGUI wait for
        # the port and open the tokenized path, so the default browser works.
        show=auth_path(token) if open_browser else False,
        reload=False,
        title="AIvony",
        show_welcome_message=False,
        uvicorn_logging_level="warning",
    )


__all__ = ["run_ui"]
