"""Module entry point so ``python -m aivony`` behaves like the console script."""

from __future__ import annotations

from .cli.main import app

if __name__ == "__main__":
    app()
