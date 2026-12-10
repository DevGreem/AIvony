"""Cooperative run-control types shared by the service and its callers."""

from __future__ import annotations

from typing import Protocol


class CancelToken(Protocol):
    """A cooperative cancellation flag; threading.Event satisfies it."""

    def is_set(self) -> bool: ...
