"""SQLite connection management for the per-run store."""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from . import migrations


class Database:
    """One SQLite file per run, opened in WAL mode with a busy timeout.

    The connection runs in autocommit mode so every write goes through
    :meth:`transaction`, which keeps repository methods explicit about their
    unit of work.
    """

    def __init__(self, path: Path) -> None:
        self.path: Path = path
        self._conn: sqlite3.Connection | None = None
        self._depth: int = 0

    def connect(self) -> sqlite3.Connection:
        """Open the database on first use and return the shared connection."""
        if self._conn is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), isolation_level=None)
            conn.row_factory = sqlite3.Row
            _ = conn.execute("PRAGMA journal_mode=WAL")
            _ = conn.execute("PRAGMA busy_timeout=5000")
            _ = conn.execute("PRAGMA foreign_keys=ON")
            self._conn = conn
        return self._conn

    def migrate(self) -> None:
        """Create or upgrade the schema and set ``PRAGMA user_version``."""
        migrations.migrate(self.connect())

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection]:
        """Run a block atomically; nested blocks join the outer transaction."""
        conn = self.connect()
        if self._depth > 0:
            self._depth += 1
            try:
                yield conn
            finally:
                self._depth -= 1
            return
        _ = conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield conn
        except BaseException:
            self._depth = 0
            _ = conn.execute("ROLLBACK")
            raise
        self._depth = 0
        _ = conn.execute("COMMIT")

    def close(self) -> None:
        """Close the connection and drop the cached handle."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        self._depth = 0
