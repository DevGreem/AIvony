"""Bounded sandbox tests: no Docker and no network are required."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from aivony.inspect.sandbox import (
    DEFAULT_DOCKER_IMAGE,
    FAILURE_EXIT_NONZERO,
    FAILURE_MISSING_INPUT,
    FAILURE_SIZE_CAP,
    FAILURE_TIMEOUT,
    FAILURE_UNSUPPORTED,
    Sandbox,
    detect_isolation_tier,
    execution_id_for,
    redact_secrets,
    sandbox_environment,
)
from aivony.types import IsolationTier

_ENV_SCRIPT = b"import json, os\nprint(json.dumps(sorted(os.environ)))\n"


def _sandbox(tmp_path: Path, **overrides: object) -> Sandbox:
    """Build a process-tier sandbox rooted in the test's temp directory."""
    values: dict[str, object] = {
        "root": tmp_path,
        "prefer_docker": False,
        "timeout_seconds": 5,
        "output_cap_bytes": 1024 * 1024,
    }
    values.update(overrides)
    return Sandbox(**values)  # pyright: ignore[reportArgumentType]


def test_process_tier_runs_a_trivial_script(tmp_path: Path) -> None:
    result = _sandbox(tmp_path).run_code("trivial.py", b"print(1 + 1)\n")

    assert result.isolation_tier is IsolationTier.PROCESS
    assert result.exit_code == 0
    assert result.failure_class is None
    assert result.ok
    assert "2" in result.output_summary
    assert result.output_hash is not None
    assert result.input_hash


def test_environment_allowlist_has_no_keys_or_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AIVONY_OPENROUTER_KEY", "must-not-leak")
    monkeypatch.setenv("HOME", "/home/must-not-leak")

    result = _sandbox(tmp_path).run_code("env.py", _ENV_SCRIPT)

    assert result.exit_code == 0
    names = json.loads(result.output_summary)
    assert set(names) == {"PATH", "LANG", "TMPDIR"}
    assert not any(name.startswith("AIVONY") for name in names)
    assert "HOME" not in names


def test_environment_helper_never_forwards_home(tmp_path: Path) -> None:
    environment = sandbox_environment(tmp_path)

    assert "HOME" not in environment
    assert "TMPDIR" in environment
    assert all(not name.startswith("AIVONY") for name in environment)


def test_timeout_kills_the_script(tmp_path: Path) -> None:
    result = _sandbox(tmp_path, timeout_seconds=0.3).run_code("loop.py", b"while True:\n    pass\n")

    assert result.failure_class == FAILURE_TIMEOUT
    assert result.exit_code is None


def test_size_cap_stops_large_stdout(tmp_path: Path) -> None:
    result = _sandbox(tmp_path, output_cap_bytes=500).run_code("spam.py", b"print('x' * 5000)\n")

    assert result.failure_class == FAILURE_SIZE_CAP
    assert result.exit_code is None


def test_size_cap_stops_large_artifacts(tmp_path: Path) -> None:
    result = _sandbox(tmp_path, output_cap_bytes=500).run_code(
        "write.py", b"open('big.bin', 'wb').write(b'x' * 20000)\n"
    )

    assert result.failure_class == FAILURE_SIZE_CAP
    assert result.artifact_bytes >= 20000


def test_non_zero_exit_is_classified(tmp_path: Path) -> None:
    result = _sandbox(tmp_path).run_code("fail.py", b"raise SystemExit(3)\n")

    assert result.failure_class == FAILURE_EXIT_NONZERO
    assert result.exit_code == 3


def test_key_like_output_is_redacted(tmp_path: Path) -> None:
    result = _sandbox(tmp_path).run_code(
        "leak.py",
        b"print('AIVONY_OPENROUTER_KEY=sk-supersecretvalue')\nprint('api_key: sk-anothersecret')\n",
    )

    assert "supersecret" not in result.output_summary
    assert "anothersecret" not in result.output_summary
    assert "[REDACTED]" in result.output_summary


def test_redact_secrets_covers_bearer_and_aws_keys() -> None:
    text = redact_secrets("Authorization: Bearer abc.def.ghi\nAKIAIOSFODNN7EXAMPLE")

    assert "abc.def.ghi" not in text
    assert "AKIAIOSFODNN7EXAMPLE" not in text


def test_unsupported_suffix_never_executes(tmp_path: Path) -> None:
    result = _sandbox(tmp_path).run_code("notes.txt", b"print(1)\n")

    assert result.failure_class == FAILURE_UNSUPPORTED
    assert result.exit_code is None


def test_empty_source_is_missing_input(tmp_path: Path) -> None:
    result = _sandbox(tmp_path).run_code("empty.py", b"")

    assert result.failure_class == FAILURE_MISSING_INPUT


def test_run_code_can_read_a_file_and_take_argv(tmp_path: Path) -> None:
    script = tmp_path / "sum.py"
    _ = script.write_bytes(b"import sys\nprint(6 * 7)\nprint(sys.argv[1:])\n")
    sandbox = Sandbox(root=tmp_path, prefer_docker=False, timeout_seconds=5)

    result = sandbox.run_code(str(script), ["one", "two"])

    assert result.exit_code == 0
    assert "42" in result.output_summary
    assert "one" in result.output_summary
    assert result.failure_class is None


def test_execution_id_is_idempotent() -> None:
    first = execution_id_for("run", "paper", "python a.py", "abc")
    second = execution_id_for("run", "paper", "python a.py", "abc")
    other = execution_id_for("run", "paper", "python a.py", "def")

    assert first == second
    assert first != other
    assert first.startswith("X")


def test_docker_detection_is_optional(monkeypatch: pytest.MonkeyPatch) -> None:
    def find_docker(_name: str) -> str | None:
        return "/usr/bin/docker"

    def find_nothing(_name: str) -> str | None:
        return None

    monkeypatch.setattr(shutil, "which", find_docker)
    assert detect_isolation_tier() is IsolationTier.DOCKER

    monkeypatch.setattr(shutil, "which", find_nothing)
    assert detect_isolation_tier() is IsolationTier.PROCESS
    assert detect_isolation_tier(prefer_docker=False) is IsolationTier.PROCESS


def test_default_image_is_documented() -> None:
    assert DEFAULT_DOCKER_IMAGE == "python:3.12-slim"
