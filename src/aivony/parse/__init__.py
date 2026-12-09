"""Document parsing: page text, tables, figures, sections, and data previews."""

from __future__ import annotations

from .document import Figure, ParsedDocument, parse_folder
from .pdf import BBox, PageText, infer_printed_page, parse_pdf, text_hash
from .spreadsheets import (
    SheetData,
    TextDoc,
    Unsupported,
    read_any,
    read_csv,
    read_rda,
    read_text_doc,
    read_xls,
    read_xlsx,
)
from .tables import Table, parse_tables, table_cell_span

__all__ = [
    "BBox",
    "Figure",
    "PageText",
    "ParsedDocument",
    "SheetData",
    "Table",
    "TextDoc",
    "Unsupported",
    "infer_printed_page",
    "parse_folder",
    "parse_pdf",
    "parse_tables",
    "read_any",
    "read_csv",
    "read_rda",
    "read_text_doc",
    "read_xls",
    "read_xlsx",
    "table_cell_span",
    "text_hash",
]
