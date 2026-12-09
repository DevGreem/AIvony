"""Tests for the NiceGUI startup wiring.

Skipped without the optional extra. ``ui.run`` is replaced so no server starts;
the test checks that automatic opening uses the tokenized path, not the bare
root that the middleware would reject.
"""

from __future__ import annotations

from typing import Any

import pytest


class FakeApp:
    """Stand-in for NiceGUI's FastAPI app singleton."""

    def add_middleware(self, *args: Any, **kwargs: Any) -> None:
        """Accept the middleware registration and do nothing."""
        del args, kwargs


@pytest.mark.parametrize(
    ("open_browser", "expected_show"),
    [
        (True, "/__aivony/auth?token=fixed-token"),
        (False, False),
    ],
)
def test_run_ui_opens_the_tokenized_path(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    open_browser: bool,
    expected_show: bool | str,
) -> None:
    pytest.importorskip("nicegui")
    app_module: Any = __import__("aivony.ui.app", fromlist=["run_ui"])
    captured: dict[str, Any] = {}

    def choose_port(host: str, port: int) -> int:
        del host, port
        return 12345

    def build_pages(**kwargs: Any) -> None:
        del kwargs

    def token_urlsafe(size: int) -> str:
        del size
        return "fixed-token"

    def ui_run(**kwargs: Any) -> None:
        captured.update(kwargs)

    def factory(**kwargs: Any) -> None:
        del kwargs
        raise AssertionError("the factory is not used at startup")

    monkeypatch.setattr(app_module, "choose_port", choose_port)
    monkeypatch.setattr(app_module, "build_pages", build_pages)
    monkeypatch.setattr(app_module, "app", FakeApp())
    monkeypatch.setattr(app_module.secrets, "token_urlsafe", token_urlsafe)
    monkeypatch.setattr(app_module.ui, "run", ui_run)

    app_module.run_ui(
        factory=factory,
        host="127.0.0.1",
        port=0,
        open_browser=open_browser,
    )

    assert captured["show"] == expected_show
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 12345
    assert captured["reload"] is False
    output = capsys.readouterr().out
    assert "AIvony UI: http://127.0.0.1:12345/__aivony/auth?token=fixed-token" in output
