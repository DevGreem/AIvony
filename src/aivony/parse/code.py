"""Read Python and R source files as inert text; never execute them.

The reader is deliberately a plain text reader: a code file is evidence that can
be cited by line, not a program the pipeline runs. A file that cannot be decoded
returns a reason instead of raising, so one unreadable script cannot fail the
paper.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

CODE_SUFFIXES: Final[frozenset[str]] = frozenset({".py", ".r"})
_ENCODINGS: Final[tuple[str, ...]] = ("utf-8-sig", "cp1252")


@dataclass(frozen=True)
class CodeDoc:
    """One code file as text plus an optional read reason."""

    file: str
    text: str
    error: str | None = None


def is_code_path(path: str | Path) -> bool:
    """Whether a path names a Python or R source file."""
    return Path(path).suffix.lower() in CODE_SUFFIXES


def read_code_doc(path: Path) -> CodeDoc:
    """Read a Python or R file as text without executing it.

    An unsupported suffix, an unreadable file, or a file that is not valid
    UTF-8/CP1252 returns a ``CodeDoc`` with ``error`` set. The text is
    normalized to ``\\n`` line endings so line numbers match the stored spans.
    """
    if not is_code_path(path):
        suffix = path.suffix or path.name
        return CodeDoc(file=path.name, text="", error=f"unsupported_code_type:{suffix}")
    try:
        data = path.read_bytes()
    except OSError as error:
        return CodeDoc(file=path.name, text="", error=f"read_failed:{type(error).__name__}")
    for encoding in _ENCODINGS:
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        return CodeDoc(file=path.name, text=text.replace("\r\n", "\n").replace("\r", "\n"))
    return CodeDoc(file=path.name, text="", error="unsupported_encoding")
