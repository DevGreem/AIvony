"""Markdown escaping for record-derived text.

The dossier renderer owns the document structure; every value taken from the
record is plain text and must stay literal in both consumer pipelines
(CommonMark/GFM and Python-Markdown2). ``escape_inline`` handles prose inserted
into paragraphs, headings, and list items; ``escape_cell`` adds table-cell pipe
handling.

Only characters that both engines unescape portably are escaped. ``<``, ``>``,
and ``&`` are deliberately left alone: the NiceGUI viewer runs ``html.escape``
over the whole document before Markdown, so escaping them here would display
``&lt;`` and ``&amp;`` literally. Raw HTML neutralization stays with the UI
sanitizer.
"""

from __future__ import annotations

import re

_INLINE_METACHARACTERS = re.compile(r"([\\`*_{}\[\]()#!])")
_ORDERED_MARKER = re.compile(r"^(\d+)\.")


def escape_inline(text: str) -> str:
    """Escape a record value for a non-table Markdown context.

    Whitespace runs, including newlines, collapse to single spaces so the value
    cannot start a heading, list, or block construct on its own line. Inline
    metacharacters are backslash-escaped for emphasis, strong text, links,
    images, and headings; only ``|`` is left untouched because outside a table
    Python-Markdown2 would display the backslash.
    """
    flat = " ".join(text.split())
    escaped = _INLINE_METACHARACTERS.sub(r"\\\1", flat)
    return _neutralize_block_start(escaped)


def escape_cell(text: str) -> str:
    """Escape a record value for a Markdown table cell.

    Identical to :func:`escape_inline` plus ``|`` escaping, so a pipe cannot
    split a row into extra columns.
    """
    return escape_inline(text).replace("|", "\\|")


def _neutralize_block_start(text: str) -> str:
    """Make a leading unordered or ordered list marker inert.

    ``#`` and ``*`` are already escaped, so a single-line value can only start
    a block with ``-``, ``+``, or ``<digits>.``. ``<digits>)`` is already
    neutralized because ``)`` is escaped as an inline metacharacter.
    """
    if text.startswith(("-", "+")):
        return "\\" + text
    return _ORDERED_MARKER.sub(r"\1\\.", text)
