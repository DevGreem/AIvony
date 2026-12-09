"""Placeholder expansion for dossier prose.

Model-authored prose never retypes a quote or a reported result. It emits
``{{span:ID}}`` for a stored span and ``{{derived:ID}}`` for an arithmetic value
computed from stored spans. This module expands both, caps rendered quotes at
25 words, and refuses to invent unknown IDs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Protocol

from aivony.types import DerivedValue, DossierRecord, Span

_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    r"\{\{\s*(?P<kind>span|derived)\s*:\s*(?P<id>[A-Za-z0-9_.-]+)\s*\}\}"
)
_NUMBER_RE: Final[re.Pattern[str]] = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")
_PERCENT_UNITS: Final[frozenset[str]] = frozenset({"%", "percent", "percentage", "pct", "per cent"})
_OPERATIONS: Final[frozenset[str]] = frozenset(
    {"sum", "difference", "ratio", "percentage", "delta"}
)


class PlaceholderResolver(Protocol):
    """Narrow lookup surface the renderer needs from the store."""

    def get_span(self, span_id: str) -> Span | None:
        """Return the stored span with ``span_id`` or ``None``."""
        ...

    def get_derived_value(self, derived_id: str) -> DerivedValue | None:
        """Return the stored derived value with ``derived_id`` or ``None``."""
        ...


class PlaceholderError(ValueError):
    """Raised when prose references placeholder IDs that cannot resolve."""

    def __init__(self, unknown_ids: list[str], *, paper_id: str | None = None) -> None:
        self.unknown_ids: list[str] = list(dict.fromkeys(unknown_ids))
        detail = ", ".join(self.unknown_ids)
        prefix = f"{paper_id}: " if paper_id else ""
        super().__init__(f"{prefix}unknown placeholder ids: {detail}")


@dataclass(frozen=True, slots=True)
class ExpandedText:
    """Expanded prose plus the IDs and quote lengths that shaped it.

    ``quote_words`` records the rendered word count of every span placeholder,
    in placeholder order. Quotes longer than ``max_quote_words`` are truncated
    and counted as ``max_quote_words``.
    """

    text: str
    unknown_ids: list[str]
    quote_words: list[int]


def expand_text(
    text: str,
    record: DossierRecord,
    resolver: PlaceholderResolver,
    max_quote_words: int = 25,
) -> ExpandedText:
    """Expand span and derived placeholders in ``text``.

    Raises:
        PlaceholderError: when any span or derived ID is unknown, or when a
            derived value depends on an unknown span.
        ValueError: when a derived operation is malformed or divides by zero.
    """
    if max_quote_words < 1:
        raise ValueError("max_quote_words must be positive")

    unknown_ids: list[str] = []
    quote_words: list[int] = []

    def replace(match: re.Match[str]) -> str:
        kind = match.group("kind")
        identifier = match.group("id")
        if kind == "span":
            span = resolver.get_span(identifier)
            if span is None:
                unknown_ids.append(identifier)
                return match.group(0)
            words = span.text.split()
            if len(words) > max_quote_words:
                quote_words.append(max_quote_words)
                return " ".join(words[:max_quote_words]) + " …"
            quote_words.append(len(words))
            return span.text
        derived = resolver.get_derived_value(identifier)
        if derived is None:
            unknown_ids.append(identifier)
            return match.group(0)
        try:
            return compute_derived(derived, resolver)
        except PlaceholderError as error:
            unknown_ids.extend(error.unknown_ids)
            return match.group(0)

    expanded = _PLACEHOLDER_RE.sub(replace, text)
    if unknown_ids:
        raise PlaceholderError(unknown_ids, paper_id=record.paper_id)
    return ExpandedText(text=expanded, unknown_ids=[], quote_words=quote_words)


def compute_derived(value: DerivedValue, resolver: PlaceholderResolver) -> str:
    """Recompute a derived value from its operation and input spans.

    The first number of each input span is used. ``difference`` subtracts the
    remaining inputs from the first; ``ratio`` divides the first by the second;
    ``percentage`` multiplies that ratio by 100; ``delta`` is last minus first.
    The result is formatted with ``precision`` and gets a ``%`` suffix when the
    unit names a percentage.

    Raises:
        PlaceholderError: when an input span does not resolve.
        ValueError: when the operation is unknown, lacks inputs, or divides by
            zero.
    """
    operation = value.operation.strip().lower()
    if operation not in _OPERATIONS:
        raise ValueError(f"derived {value.id}: unsupported operation {value.operation!r}")

    numbers: list[float] = []
    missing_ids: list[str] = []
    for span_id in value.input_span_ids:
        span = resolver.get_span(span_id)
        if span is None:
            missing_ids.append(span_id)
            continue
        number = _first_number(span.text)
        if number is None:
            raise ValueError(f"derived {value.id}: span {span_id} has no number")
        numbers.append(number)
    if missing_ids:
        raise PlaceholderError(missing_ids)
    if not numbers:
        raise ValueError(f"derived {value.id}: no input spans")

    if operation == "sum":
        result = sum(numbers)
    elif operation == "difference":
        if len(numbers) < 2:
            raise ValueError(f"derived {value.id}: difference needs two input spans")
        result = numbers[0] - sum(numbers[1:])
    elif operation in {"ratio", "percentage"}:
        if len(numbers) < 2:
            raise ValueError(f"derived {value.id}: {operation} needs two input spans")
        if numbers[1] == 0:
            raise ValueError(f"derived {value.id}: division by zero")
        result = numbers[0] / numbers[1]
        if operation == "percentage":
            result *= 100
    else:
        result = numbers[-1] - numbers[0]

    formatted = f"{result:.{value.precision}f}"
    if _is_percentage_unit(value.unit):
        formatted = f"{formatted}%"
    return formatted


def _first_number(text: str) -> float | None:
    """Return the first numeric token in ``text``, ignoring thousands commas."""
    match = _NUMBER_RE.search(text)
    if match is None:
        return None
    return float(match.group(0).replace(",", ""))


def _is_percentage_unit(unit: str | None) -> bool:
    """Whether a derived value's unit asks for a percent suffix."""
    if unit is None:
        return False
    return unit.strip().lower() in _PERCENT_UNITS
