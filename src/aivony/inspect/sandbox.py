"""Bounded execution of a paper's visible code, with an honest isolation tier.

The sandbox copies one visible code file into a fresh temporary directory and
runs it with a timeout, a size cap, an environment allowlist, and network off by
default. Docker is preferred when the binary is present: the container runs with
``--network=none`` plus CPU, memory, and PID limits. When Docker is absent the
process tier runs instead and is **not** a security boundary; every result and
the dossier disclose that.

Only a short redacted output summary and hashes are kept. Full stdout/stderr is
never written to an event, the store, or a dossier.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final
from uuid import uuid4

from aivony.types import IsolationTier

FAILURE_TIMEOUT: Final[str] = "timeout"
FAILURE_EXIT_NONZERO: Final[str] = "exit_nonzero"
FAILURE_SIZE_CAP: Final[str] = "size_cap"
FAILURE_NETWORK_DENIED: Final[str] = "network_denied"
FAILURE_MISSING_INPUT: Final[str] = "missing_input"
FAILURE_UNSUPPORTED: Final[str] = "unsupported"
FAILURE_SANDBOX_ERROR: Final[str] = "sandbox_error"

FAILURE_CLASSES: Final[frozenset[str]] = frozenset(
    {
        FAILURE_TIMEOUT,
        FAILURE_EXIT_NONZERO,
        FAILURE_SIZE_CAP,
        FAILURE_NETWORK_DENIED,
        FAILURE_MISSING_INPUT,
        FAILURE_UNSUPPORTED,
        FAILURE_SANDBOX_ERROR,
    }
)

DEFAULT_TIMEOUT_SECONDS: Final[float] = 30.0
MAX_TIMEOUT_SECONDS: Final[float] = 120.0
OUTPUT_CAP_BYTES: Final[int] = 100 * 1024 * 1024
DEFAULT_DOCKER_IMAGE: Final[str] = "python:3.12-slim"
SUMMARY_CHARS: Final[int] = 1500

_INTERPRETERS: Final[dict[str, str]] = {".py": "python", ".r": "Rscript"}
_CONTAINER_PATH: Final[str] = "/usr/local/bin:/usr/bin:/bin"
_CONTAINER_LANG: Final[str] = "C.UTF-8"
_NETWORK_MARKERS: Final[tuple[str, ...]] = (
    "network is unreachable",
    "temporary failure in name resolution",
    "name or service not known",
    "nodename nor servname provided",
    "could not resolve host",
    "getaddrinfo failed",
)
_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"(?i)\b(AIVONY_[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD))\b\s*[=:]\s*\S+"),
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret|password)\b"
        r"\s*[=:]\s*['\"]?[^\s'\"]+"
    ),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]+\b"),
)


@dataclass(frozen=True, slots=True)
class SandboxResult:
    """The bounded outcome of one execution attempt."""

    isolation_tier: IsolationTier
    command: str
    exit_code: int | None
    duration_ms: int
    failure_class: str | None
    output_summary: str
    output_hash: str | None
    artifact_bytes: int
    input_hash: str

    @property
    def ok(self) -> bool:
        """Whether the execution finished successfully."""
        return self.failure_class is None and self.exit_code == 0


@dataclass(frozen=True, slots=True)
class _Capture:
    """Raw process capture before it becomes a :class:`SandboxResult`."""

    exit_code: int | None
    output: bytes
    duration_ms: int
    failure_class: str | None
    artifact_bytes: int


@dataclass(slots=True)
class _Monitor:
    """Shared bounded-output state of one execution."""

    total: int = 0
    overflow: bool = False
    killed: bool = False


def detect_isolation_tier(*, prefer_docker: bool = True) -> IsolationTier:
    """Return the tier the sandbox would use on this machine.

    Docker is detected by the binary only; a broken daemon surfaces as
    ``sandbox_error`` instead of silently switching to an undisclosed tier.
    """
    if prefer_docker and shutil.which("docker") is not None:
        return IsolationTier.DOCKER
    return IsolationTier.PROCESS


def sandbox_environment(workdir: str | Path) -> dict[str, str]:
    """Build the process-tier environment allowlist.

    Only ``PATH``, ``LANG``, and the sandbox's own ``TMPDIR`` are forwarded.
    ``HOME`` and every ``AIVONY_*`` variable are deliberately absent.
    """
    environment: dict[str, str] = {}
    path = os.environ.get("PATH")
    if path:
        environment["PATH"] = path
    environment["LANG"] = os.environ.get("LANG") or "C.UTF-8"
    environment["TMPDIR"] = str(workdir)
    return environment


def redact_secrets(text: str) -> str:
    """Replace key-like strings in captured output before it is stored."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(_redact_match, redacted)
    return redacted


def summarize_output(output: bytes, *, limit: int = SUMMARY_CHARS) -> str:
    """Return a bounded, redacted excerpt of captured output."""
    text = redact_secrets(output.decode("utf-8", errors="replace")).strip()
    if len(text) <= limit:
        return text
    head = text[: int(limit * 0.7)]
    tail = text[-int(limit * 0.2) :]
    return f"{head}\n…\n{tail}"


def execution_id_for(run_id: str, paper_id: str, command: str, input_hash: str) -> str:
    """Build the deterministic execution ID used for idempotent records."""
    identity = f"{run_id}\0{paper_id}\0{command}\0{input_hash}"
    return f"X{hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]}"


class Sandbox:
    """Run one visible code file per call in a fresh bounded workspace."""

    def __init__(
        self,
        *,
        root: str | Path | None = None,
        prefer_docker: bool = True,
        docker_image: str = DEFAULT_DOCKER_IMAGE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        output_cap_bytes: int = OUTPUT_CAP_BYTES,
    ) -> None:
        self._root: Path | None = None if root is None else Path(root).expanduser()
        self._docker_image: str = docker_image
        self._timeout_seconds: float = max(0.1, min(float(timeout_seconds), MAX_TIMEOUT_SECONDS))
        self._output_cap_bytes: int = max(1, int(output_cap_bytes))
        self._prefer_docker: bool = prefer_docker
        self._tier: IsolationTier = detect_isolation_tier(prefer_docker=prefer_docker)

    @property
    def isolation_tier(self) -> IsolationTier:
        """The tier this sandbox selected at construction time."""
        return self._tier

    @property
    def timeout_seconds(self) -> float:
        """The hard per-execution timeout."""
        return self._timeout_seconds

    def run_code(
        self,
        file_name: str,
        content: bytes | str | Sequence[str] | None = None,
        args: Sequence[str] = (),
    ) -> SandboxResult:
        """Execute one code file and return a bounded, classified result.

        The content may be supplied as bytes (the inspector path, which only
        copies the visible file) or omitted, in which case the file is read from
        ``file_name``. A string second argument is treated as source text and a
        non-string sequence as argv, so ``run_code(path, ["--flag"])`` works.
        """
        name = Path(file_name).name
        suffix = Path(name).suffix.lower()
        if not name or name in {".", ".."}:
            return self._failure(IsolationTier.NONE, "", FAILURE_MISSING_INPUT, b"")
        if suffix not in _INTERPRETERS:
            return self._failure(self._tier, "", FAILURE_UNSUPPORTED, b"")
        if isinstance(content, str):
            content = content.encode("utf-8")
        elif content is not None and not isinstance(content, bytes):
            args = content
            content = None
        if content is None:
            try:
                content = Path(file_name).read_bytes()
            except OSError:
                return self._failure(self._tier, "", FAILURE_MISSING_INPUT, b"")
        if not content:
            return self._failure(self._tier, "", FAILURE_MISSING_INPUT, b"")

        interpreter = _INTERPRETERS[suffix]
        if suffix == ".r" and shutil.which("Rscript") is None:
            return self._failure(IsolationTier.PROCESS, "", FAILURE_UNSUPPORTED, b"")

        tier = self._tier
        if suffix == ".r" and tier is IsolationTier.DOCKER:
            # The documented container image ships Python only; an R script
            # falls back to the host runtime and discloses the process tier.
            tier = IsolationTier.PROCESS
        if tier is IsolationTier.PROCESS and suffix == ".py":
            interpreter = sys.executable

        command = shlex.join([interpreter, name, *args])
        input_hash = _input_hash(content, args)
        try:
            with tempfile.TemporaryDirectory(
                prefix="aivony-sandbox-",
                dir=None if self._root is None else str(self._root),
            ) as workspace:
                workdir = Path(workspace)
                _write_source(workdir / name, content)
                if tier is IsolationTier.DOCKER:
                    capture = self._run_docker(workdir, name, interpreter, args)
                else:
                    capture = self._run_process(workdir, name, interpreter, args)
        except OSError:
            return self._failure(tier, command, FAILURE_SANDBOX_ERROR, b"")
        return SandboxResult(
            isolation_tier=tier,
            command=command,
            exit_code=capture.exit_code,
            duration_ms=capture.duration_ms,
            failure_class=capture.failure_class,
            output_summary=summarize_output(capture.output),
            output_hash=(
                None if not capture.output else hashlib.sha256(capture.output).hexdigest()
            ),
            artifact_bytes=capture.artifact_bytes,
            input_hash=input_hash,
        )

    def _run_process(
        self,
        workdir: Path,
        name: str,
        interpreter: str,
        args: Sequence[str],
    ) -> _Capture:
        """Run the process tier with the environment allowlist and a timeout."""
        command = [interpreter, name, *args]
        return _execute(
            command,
            workdir,
            sandbox_environment(workdir),
            self._timeout_seconds,
            self._output_cap_bytes,
        )

    def _run_docker(
        self,
        workdir: Path,
        name: str,
        interpreter: str,
        args: Sequence[str],
    ) -> _Capture:
        """Run the Docker tier with no network and container resource limits."""
        container = f"aivony-sandbox-{uuid4().hex[:12]}"
        command = [
            "docker",
            "run",
            "--rm",
            "--name",
            container,
            "--network=none",
            "--cpus=1",
            "--memory=512m",
            "--pids-limit=128",
            "-v",
            f"{workdir}:/work",
            "-w",
            "/work",
            "-e",
            f"PATH={_CONTAINER_PATH}",
            "-e",
            f"LANG={_CONTAINER_LANG}",
            "-e",
            "TMPDIR=/work",
            self._docker_image,
            interpreter,
            name,
            *args,
        ]
        # The Docker CLI itself gets a minimal environment: no HOME, no keys.
        environment = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": _CONTAINER_LANG,
        }

        def cleanup() -> None:
            """Remove the container after a timeout or a size-cap kill."""
            try:
                _ = subprocess.run(
                    ["docker", "rm", "-f", container],
                    env=environment,
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

        capture = _execute(
            command,
            workdir,
            environment,
            self._timeout_seconds,
            self._output_cap_bytes,
            on_kill=cleanup,
        )
        # A docker CLI/daemon failure means the container never ran; it is not
        # a scientific failure of the paper's script.
        if capture.failure_class == FAILURE_EXIT_NONZERO and (
            capture.exit_code == 125 or b"docker: " in capture.output.lower()
        ):
            return _Capture(
                exit_code=None,
                output=capture.output,
                duration_ms=capture.duration_ms,
                failure_class=FAILURE_SANDBOX_ERROR,
                artifact_bytes=capture.artifact_bytes,
            )
        return capture

    def _failure(
        self,
        tier: IsolationTier,
        command: str,
        failure_class: str,
        output: bytes,
    ) -> SandboxResult:
        """Build a failed result that carries no invented output."""
        return SandboxResult(
            isolation_tier=tier,
            command=command,
            exit_code=None,
            duration_ms=0,
            failure_class=failure_class,
            output_summary=summarize_output(output),
            output_hash=None,
            artifact_bytes=0,
            input_hash="",
        )


def _input_hash(content: bytes, args: Sequence[str]) -> str:
    """Hash the code bytes and argv so an identical run keeps its identity."""
    payload = json.dumps(list(args), ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256()
    digest.update(content)
    digest.update(b"\0")
    digest.update(payload.encode("utf-8"))
    return digest.hexdigest()


def _write_source(path: Path, content: bytes) -> None:
    """Write exactly the visible code file, with no other paper material."""
    with path.open("wb") as handle:
        _ = handle.write(content)


def _execute(
    command: list[str],
    workdir: Path,
    environment: dict[str, str],
    timeout: float,
    cap: int,
    *,
    on_kill: Callable[[], None] | None = None,
) -> _Capture:
    """Run one command with bounded output, workspace size, and time."""
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command,
            cwd=str(workdir),
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except OSError:
        return _Capture(None, b"", _elapsed_ms(started), FAILURE_SANDBOX_ERROR, 0)

    buffers = [bytearray(), bytearray()]
    lock = threading.Lock()
    monitor = _Monitor()

    def stop() -> None:
        """Kill the child once and let the caller clean up its container."""
        with lock:
            if monitor.killed:
                return
            monitor.killed = True
        try:
            process.kill()
        except OSError:
            pass
        if on_kill is not None:
            with suppress(Exception):
                on_kill()

    def drain(stream: IO[bytes] | None, buffer: bytearray) -> None:
        """Read one pipe while enforcing the shared byte cap."""
        if stream is None:
            return
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                with lock:
                    remaining = cap - monitor.total
                    if remaining > 0:
                        buffer.extend(chunk[:remaining])
                        monitor.total += min(len(chunk), remaining)
                    overflow = len(chunk) > max(remaining, 0)
                    if overflow:
                        monitor.overflow = True
                if overflow:
                    stop()
        finally:
            stream.close()

    threads = [
        threading.Thread(target=drain, args=(process.stdout, buffers[0]), daemon=True),
        threading.Thread(target=drain, args=(process.stderr, buffers[1]), daemon=True),
    ]
    for thread in threads:
        thread.start()

    failure: str | None = None
    deadline = started + timeout
    while process.poll() is None:
        if time.monotonic() >= deadline:
            failure = FAILURE_TIMEOUT
            stop()
            break
        if monitor.overflow:
            failure = FAILURE_SIZE_CAP
            stop()
            break
        if _directory_size(workdir, cap) > cap:
            failure = FAILURE_SIZE_CAP
            stop()
            break
        time.sleep(0.05)

    try:
        _ = process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        stop()
        try:
            _ = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    for thread in threads:
        thread.join(timeout=2)

    output = bytes(buffers[0]) + bytes(buffers[1])
    if failure is None and monitor.overflow:
        failure = FAILURE_SIZE_CAP
    artifact_bytes = _directory_size(workdir, cap) + len(output)
    if failure is None and artifact_bytes > cap:
        failure = FAILURE_SIZE_CAP
    exit_code: int | None = (
        None if failure in {FAILURE_TIMEOUT, FAILURE_SIZE_CAP} else process.returncode
    )
    if failure is None and process.returncode != 0:
        failure = _classify_failure(output)
        exit_code = process.returncode
    return _Capture(
        exit_code=exit_code,
        output=output,
        duration_ms=_elapsed_ms(started),
        failure_class=failure,
        artifact_bytes=artifact_bytes,
    )


def _classify_failure(output: bytes) -> str:
    """Classify a non-zero exit without inventing a scientific conclusion."""
    text = output.decode("utf-8", errors="replace").lower()
    if any(marker in text for marker in _NETWORK_MARKERS):
        return FAILURE_NETWORK_DENIED
    return FAILURE_EXIT_NONZERO


def _directory_size(path: Path, ceiling: int) -> int:
    """Sum the files below one sandbox workspace, stopping once over the cap."""
    total = 0
    limit = max(ceiling, 1)
    try:
        for root, _directories, files in os.walk(path):
            for name in files:
                try:
                    total += os.lstat(os.path.join(root, name)).st_size
                except OSError:
                    continue
                if total > limit:
                    return total
    except OSError:
        return total
    return total


def _elapsed_ms(started: float) -> int:
    """Return non-negative elapsed milliseconds."""
    return max(0, int((time.perf_counter() - started) * 1000))


def _redact_match(match: re.Match[str]) -> str:
    """Keep the variable name and hide the value in a key-like match."""
    text = match.group(0)
    if "=" in text:
        name, _, _value = text.partition("=")
        return f"{name}=[REDACTED]"
    if ":" in text:
        name, _, _value = text.partition(":")
        return f"{name}: [REDACTED]"
    return "[REDACTED]"


__all__ = [
    "DEFAULT_DOCKER_IMAGE",
    "DEFAULT_TIMEOUT_SECONDS",
    "FAILURE_CLASSES",
    "FAILURE_EXIT_NONZERO",
    "FAILURE_MISSING_INPUT",
    "FAILURE_NETWORK_DENIED",
    "FAILURE_SANDBOX_ERROR",
    "FAILURE_SIZE_CAP",
    "FAILURE_TIMEOUT",
    "FAILURE_UNSUPPORTED",
    "MAX_TIMEOUT_SECONDS",
    "OUTPUT_CAP_BYTES",
    "Sandbox",
    "SandboxResult",
    "detect_isolation_tier",
    "execution_id_for",
    "redact_secrets",
    "sandbox_environment",
    "summarize_output",
]
