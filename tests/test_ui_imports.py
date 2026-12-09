"""Import-boundary tests for the UI package and the missing-extra path.

These run in fresh interpreters so imports made by other tests cannot hide a
store or pipeline dependency. The missing-extra check blocks NiceGUI with an
import hook instead of uninstalling it, so it also works in a developer venv.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _run(code: str, *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    """Run a code snippet in a fresh interpreter rooted at the repository."""
    environment = dict(os.environ)
    if env is not None:
        environment.update(env)
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


def test_ui_package_imports_no_store_or_pipeline_module() -> None:
    code = """
import importlib.util
import sys

import aivony.ui
import aivony.ui.security
import aivony.ui.state

assert "nicegui" not in sys.modules, "importing aivony.ui must not import NiceGUI"
if importlib.util.find_spec("nicegui") is not None:
    import aivony.ui.app
    import aivony.ui.screens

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
    result = _run(code)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok" in result.stdout


def test_ui_command_without_the_extra_exits_two() -> None:
    code = """
import sys

class BlockNiceGUI:
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "nicegui" or fullname.startswith("nicegui."):
            raise ModuleNotFoundError("No module named 'nicegui'", name="nicegui")
        return None

sys.meta_path.insert(0, BlockNiceGUI())

from typer.testing import CliRunner
from aivony.cli.main import app

result = CliRunner().invoke(app, ["ui", "--no-open"])
print("exit:", result.exit_code)
print(result.output)
ok = result.exit_code == 2 and "uv sync --extra ui" in result.output
raise SystemExit(0 if ok else 1)
"""
    result = _run(code, env={"AIVONY_CONFIG": "/nonexistent/aivony-ui-test.toml"})

    assert result.returncode == 0, result.stdout + result.stderr
    assert "exit: 2" in result.stdout
    assert "extra" in result.stdout.lower()
