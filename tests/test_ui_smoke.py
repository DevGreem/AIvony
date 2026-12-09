"""Real-server smoke test for ``aivony ui``.

Skipped when NiceGUI is absent, so the offline core suite never starts a
server. The test starts the real CLI in a subprocess, reads the printed
one-time URL, checks that the bare root is rejected, and loads the tokenized
URL through the cookie exchange.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _read_url(
    process: subprocess.Popen[str],
    *,
    timeout: float = 30.0,
) -> str:
    """Read stdout lines until the printed UI URL appears."""
    assert process.stdout is not None
    stdout = process.stdout
    lines: queue.Queue[str | None] = queue.Queue()

    def reader() -> None:
        for line in stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            if process.poll() is not None:
                break
            continue
        if line is None:
            break
        seen.append(line)
        if line.startswith("AIvony UI: "):
            return line[len("AIvony UI: ") :].strip()
    raise AssertionError("the UI did not print its URL:\n" + "".join(seen))


def test_ui_server_loads_the_tokenized_url(tmp_path: Path) -> None:
    pytest.importorskip("nicegui")
    config = tmp_path / "absent.toml"
    environment = dict(os.environ)
    environment["AIVONY_CONFIG"] = str(config)
    # The server must run as a normal process, not in NiceGUI's pytest mode.
    for name in ("PYTEST_CURRENT_TEST", "PYTEST_VERSION", "NICEGUI_USER_SIMULATION"):
        environment.pop(name, None)
    process = subprocess.Popen(
        [sys.executable, "-m", "aivony", "ui", "--port", "0", "--no-open"],
        cwd=_REPO_ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    try:
        url = _read_url(process)
        assert "127.0.0.1" in url
        assert "/__aivony/auth?token=" in url
        base_url = url.split("/__aivony/auth", 1)[0]

        with httpx.Client(follow_redirects=True, timeout=2.0) as client:
            deadline = time.monotonic() + 20.0
            last_error: Exception | None = None
            while time.monotonic() < deadline:
                try:
                    response = client.get(url)
                except httpx.HTTPError as error:
                    last_error = error
                    time.sleep(0.2)
                    continue
                break
            else:
                raise AssertionError(
                    "the UI server did not become ready "
                    f"(poll={process.poll()}, error={last_error!r})"
                ) from last_error

            assert response.status_code == 200
            assert "AIvony" in response.text
            # The token exchange set the HttpOnly session cookie.
            assert any(cookie.name == "aivony_ui_token" for cookie in client.cookies.jar)

        with httpx.Client(follow_redirects=False, timeout=2.0) as anonymous:
            rejected = anonymous.get(base_url + "/")
        assert rejected.status_code == 403
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
