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


class FakeConfigStore:
    """A structural ConfigStore stand-in for the startup wiring test."""

    def path(self) -> str:
        return "/tmp/aivony/config.toml"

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
    page_calls: list[dict[str, Any]] = []

    def choose_port(host: str, port: int) -> int:
        del host, port
        return 12345

    def build_pages(**kwargs: Any) -> None:
        page_calls.append(kwargs)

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
    assert page_calls[0]["config_store"] is None
    assert page_calls[0]["history"] is None
    output = capsys.readouterr().out
    assert "AIvony UI: http://127.0.0.1:12345/__aivony/auth?token=fixed-token" in output


def test_run_ui_forwards_the_config_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("nicegui")
    app_module: Any = __import__("aivony.ui.app", fromlist=["run_ui"])
    store = FakeConfigStore()
    page_calls: list[dict[str, Any]] = []

    def choose_port(host: str, port: int) -> int:
        del host, port
        return 12345

    def build_pages(**kwargs: Any) -> None:
        page_calls.append(kwargs)

    def ui_run(**kwargs: Any) -> None:
        del kwargs

    def factory(**kwargs: Any) -> None:
        del kwargs
        raise AssertionError("the factory is not used at startup")

    monkeypatch.setattr(app_module, "choose_port", choose_port)
    monkeypatch.setattr(app_module, "build_pages", build_pages)
    monkeypatch.setattr(app_module, "app", FakeApp())
    monkeypatch.setattr(app_module.ui, "run", ui_run)

    app_module.run_ui(
        factory=factory,
        config_store=store,
        host="127.0.0.1",
        port=0,
        open_browser=False,
    )

    assert page_calls[0]["config_store"] is store


class FakeHistory:
    """A structural RunHistory stand-in for the startup wiring test."""

    def list_runs(self) -> list[Any]:
        return []

    def load_run(self, out_dir: str) -> Any:
        del out_dir
        return None


def test_run_ui_forwards_the_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pytest.importorskip("nicegui")
    app_module: Any = __import__("aivony.ui.app", fromlist=["run_ui"])
    history = FakeHistory()
    page_calls: list[dict[str, Any]] = []

    def choose_port(host: str, port: int) -> int:
        del host, port
        return 12345

    def build_pages(**kwargs: Any) -> None:
        page_calls.append(kwargs)

    def ui_run(**kwargs: Any) -> None:
        del kwargs

    def factory(**kwargs: Any) -> None:
        del kwargs
        raise AssertionError("the factory is not used at startup")

    monkeypatch.setattr(app_module, "choose_port", choose_port)
    monkeypatch.setattr(app_module, "build_pages", build_pages)
    monkeypatch.setattr(app_module, "app", FakeApp())
    monkeypatch.setattr(app_module.ui, "run", ui_run)

    app_module.run_ui(
        factory=factory,
        history=history,
        host="127.0.0.1",
        port=0,
        open_browser=False,
    )

    assert page_calls[0]["history"] is history
