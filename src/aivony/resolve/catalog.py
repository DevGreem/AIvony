"""Deterministic resource catalog cards.

A card is built only from the resource's own metadata and a bounded sample of
its content. Every field is either present in the resource or marked unknown;
the card never guesses a column, a row count, or a license. The reviewer sees
the card, never the raw body.
"""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import PurePosixPath
from typing import Any, Final, cast

from aivony.types import (
    IndependenceStatus,
    ResourceAccess,
    ResourceCard,
    ResourceTable,
    ResourceType,
)

_MAX_HEADERS: Final[int] = 50
_MAX_TABLES: Final[int] = 20
_MAX_DESCRIPTION_CHARS: Final[int] = 240
_MAX_SAMPLE_ROWS: Final[int] = 5
_MAX_ARCHIVE_NAMES: Final[int] = 100
_TITLE_RE: Final[re.Pattern[str]] = re.compile(
    r"<title[^>]*>(?P<title>[^<]{1,300})</title>", re.IGNORECASE
)
_META_DESCRIPTION_RE: Final[re.Pattern[str]] = re.compile(
    r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](?P<text>[^"\']{1,300})["\']',
    re.IGNORECASE,
)
_TH_RE: Final[re.Pattern[str]] = re.compile(r"<th[^>]*>(?P<text>[^<]{1,120})</th>", re.IGNORECASE)
_H1_RE: Final[re.Pattern[str]] = re.compile(r"<h1[^>]*>(?P<text>[^<]{1,200})</h1>", re.IGNORECASE)


def build_card(
    *,
    paper_id: str,
    resource_id: str,
    evidence_id: str,
    identifier: str,
    url: str,
    resource_type: ResourceType,
    title: str | None,
    description: str | None,
    license: str | None,
    access_status: ResourceAccess,
    independence: IndependenceStatus,
    authors: list[str],
    accessions: list[str],
    body: bytes | None,
    content_type: str,
    http_status: int | None,
    sha256: str | None,
    size_bytes: int | None,
    failure_class: str | None,
    metadata_files: list[str] | None = None,
    in_scope: bool = True,
) -> ResourceCard:
    """Build one conservative catalog card from metadata and bounded content."""
    tables: list[ResourceTable] = []
    sample_sizes: list[str] = []
    unknown: list[str] = []
    derived_description = ""
    if body is not None and failure_class is None:
        tables, sample_sizes, derived_description, content_unknown = summarize_content(
            name=title or _name_from_url(url, identifier),
            url=url,
            content_type=content_type,
            body=body,
        )
        unknown.extend(content_unknown)
    elif metadata_files:
        tables = [
            ResourceTable(name=name, headers=[], row_count=None)
            for name in metadata_files[:_MAX_TABLES]
        ]
        unknown.append("sample_size")
    else:
        unknown.append("content")

    name = _clean(title) or _clean(description) or _name_from_url(url, identifier)
    card_description = (
        _clean(description)
        or _clean(derived_description)
        or _short_description(name, resource_type, url)
    )
    card_license = _clean(license) or "unknown"
    if card_license == "unknown":
        unknown.append("license")
    if not accessions:
        unknown.append("accessions")
    if not tables:
        unknown.append("tables")
    if not sample_sizes:
        unknown.append("sample_size")

    authors_clean: list[str] = []
    for author in authors:
        value = _clean(author)
        if value is not None:
            authors_clean.append(value)
    return ResourceCard(
        resource_id=resource_id,
        evidence_id=evidence_id,
        paper_id=paper_id,
        identifier=identifier,
        name=name,
        provider=_host_label(url),
        resource_type=resource_type,
        accessions=list(dict.fromkeys(accessions)),
        tables=tables,
        sample_sizes=sample_sizes,
        license=card_license,
        access_status=access_status,
        sha256=sha256,
        size_bytes=size_bytes,
        http_status=http_status,
        description=card_description,
        independence=independence,
        in_scope=in_scope,
        failure_class=failure_class,
        authors=list(dict.fromkeys(authors_clean)),
        unknown=list(dict.fromkeys(unknown)),
    )


def summarize_content(
    *,
    name: str,
    url: str,
    content_type: str,
    body: bytes,
) -> tuple[list[ResourceTable], list[str], str, list[str]]:
    """Summarize a bounded resource body without retaining or dumping it."""
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type in {"application/zip", "application/x-zip-compressed"}:
        return _zip_summary(body)
    if media_type in {"application/gzip", "application/x-gzip"}:
        return [], [], "", ["tables", "sample_size"]
    text = _decode(body)
    if text is None:
        return [], [], "", ["content_encoding"]
    if media_type in {"text/html", "application/xhtml+xml"}:
        return _html_summary(text)
    if media_type in {"application/json", "application/ld+json"} or text.lstrip().startswith(
        ("{", "[")
    ):
        parsed = _json_summary(text, name)
        if parsed is not None:
            return parsed
    delimited = _delimited_table(text, name)
    if delimited is not None:
        table, row_count, truncated = delimited
        sample = f"rows>={row_count}" if truncated else f"rows={row_count}"
        unknown = ["row_count_bounded"] if truncated else []
        return [table], [sample], _table_description(table, row_count), unknown
    return _plain_text_summary(text, url)


def render_card_line(card: ResourceCard) -> str:
    """Render one card as one deterministic line with no resource body."""
    fields = [
        f"[{card.evidence_id}]",
        f"name={json.dumps(card.name, ensure_ascii=False)}",
        f"type={card.resource_type.value}",
        f"provider={card.provider}",
        f"access={card.access_status.value}",
        f"independence={card.independence.value}",
    ]
    if card.accessions:
        fields.append("accessions=" + ",".join(card.accessions))
    if card.tables:
        names = ", ".join(table.name for table in card.tables[:_MAX_TABLES])
        fields.append(f"tables={json.dumps(names, ensure_ascii=False)}")
        headers = [header for table in card.tables for header in table.headers if header]
        if headers:
            unique = list(dict.fromkeys(headers))[:_MAX_HEADERS]
            fields.append(f"headers={json.dumps(unique, ensure_ascii=False)}")
    if card.sample_sizes:
        fields.append("sample=" + ",".join(card.sample_sizes))
    fields.append(f"license={card.license}")
    if card.sha256:
        fields.append(f"sha256={card.sha256}")
    if card.evidence_available:
        fields.append(f"evidence={card.evidence_id}")
    else:
        reason = card.failure_class or _unavailable_reason(card)
        fields.append(f"evidence=unavailable reason={reason}")
    return " ".join(fields)


def resource_unknowns(card: ResourceCard) -> list[str]:
    """Return the fields the card could not determine."""
    return list(card.unknown)


def _unavailable_reason(card: ResourceCard) -> str:
    """Name why a card cannot support ``independent_data``."""
    if card.access_status is ResourceAccess.CONTROLLED:
        return ResourceAccess.CONTROLLED.value
    if card.independence is IndependenceStatus.AUTHOR:
        return "author_resource"
    if card.independence is IndependenceStatus.UNKNOWN:
        return "independence_unknown"
    if not card.in_scope:
        return "out_of_scope"
    if card.sha256 is None:
        return "no_evidence"
    return "unavailable"


def _zip_summary(body: bytes) -> tuple[list[ResourceTable], list[str], str, list[str]]:
    """List archive members without decompressing their contents."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            names: list[str] = []
            for info in archive.infolist():
                if info.is_dir():
                    continue
                names.append(info.filename)
                if len(names) >= _MAX_ARCHIVE_NAMES:
                    break
    except (OSError, ValueError, zipfile.BadZipFile):
        return [], [], "", ["tables", "sample_size", "archive"]
    tables = [
        ResourceTable(name=name, headers=[], row_count=None) for name in names[:_MAX_ARCHIVE_NAMES]
    ]
    description = f"ZIP archive with {len(names)} file(s)"
    return tables, [], description, ["sample_size"]


def _html_summary(text: str) -> tuple[list[ResourceTable], list[str], str, list[str]]:
    """Extract a title, a short description, and any table headers from HTML."""
    title_match = _TITLE_RE.search(text)
    h1_match = _H1_RE.search(text)
    meta_match = _META_DESCRIPTION_RE.search(text)
    title = ""
    if title_match is not None:
        title = _clean(title_match.group("title")) or ""
    if not title and h1_match is not None:
        title = _clean(h1_match.group("text")) or ""
    description = (_clean(meta_match.group("text")) or "") if meta_match is not None else ""
    headers: list[str] = []
    for match in _TH_RE.finditer(text):
        value = _clean(match.group("text"))
        if value and value not in headers:
            headers.append(value[:120])
        if len(headers) >= _MAX_HEADERS:
            break
    tables = (
        [ResourceTable(name=title or "page", headers=headers, row_count=None)] if headers else []
    )
    if not description and title:
        description = title
    return tables, [], description, ([] if headers else ["headers", "sample_size"])


def _json_summary(
    text: str,
    name: str,
) -> tuple[list[ResourceTable], list[str], str, list[str]] | None:
    """Summarize a JSON object or a list of records."""
    try:
        decoded: object = json.loads(text)
    except (TypeError, ValueError):
        return None
    if isinstance(decoded, dict):
        payload = cast(dict[str, Any], decoded)
        files = payload.get("files")
        if isinstance(files, list):
            names: list[str] = []
            for item in cast(list[object], files):
                if isinstance(item, dict):
                    entry = cast(dict[str, Any], item)
                    value = entry.get("key") or entry.get("name") or entry.get("filename")
                    if isinstance(value, str) and value.strip():
                        names.append(value.strip())
            tables = [
                ResourceTable(name=value, headers=[], row_count=None)
                for value in names[:_MAX_TABLES]
            ]
            description = f"JSON record listing {len(names)} file(s)"
            return tables, [], description, ["sample_size"] if not names else []
        for key in ("data", "records", "results"):
            nested = payload.get(key)
            if isinstance(nested, list):
                return _json_rows(cast(list[object], nested), name)
        title = payload.get("title") or payload.get("name")
        description = payload.get("description")
        return (
            [],
            [],
            (_clean(description) if isinstance(description, str) else "")
            or (_clean(title) if isinstance(title, str) else "")
            or "",
            ["tables", "sample_size"],
        )
    if isinstance(decoded, list):
        return _json_rows(cast(list[object], decoded), name)
    return None


def _json_rows(
    rows: list[object],
    name: str,
) -> tuple[list[ResourceTable], list[str], str, list[str]]:
    """Treat a JSON array of objects as one table."""
    headers: list[str] = []
    for item in rows[:_MAX_SAMPLE_ROWS]:
        if not isinstance(item, dict):
            continue
        for key in cast(dict[str, Any], item):
            if key not in headers:
                headers.append(str(key))
            if len(headers) >= _MAX_HEADERS:
                break
    row_count = len(rows)
    table = ResourceTable(name=name or "table1", headers=headers, row_count=row_count)
    description = f"JSON table with {row_count} record(s) and {len(headers)} field(s)"
    unknown = [] if headers else ["headers"]
    return [table], [f"rows={row_count}"], description, unknown


def _delimited_table(text: str, name: str) -> tuple[ResourceTable, int, bool] | None:
    """Parse a bounded CSV/TSV sample and return its table and data-row count."""
    sample = text[:65536]
    truncated = len(text) > len(sample)
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    if "\t" in first_line:
        delimiter = "\t"
    elif "," in first_line:
        delimiter = ","
    elif ";" in first_line:
        delimiter = ";"
    else:
        return None
    reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
    rows: list[list[str]] = []
    try:
        for row in reader:
            if not row or not any(cell.strip() for cell in row):
                continue
            rows.append(row)
    except csv.Error:
        return None
    if len(rows) < 2:
        return None
    headers = [cell.strip()[:120] for cell in rows[0][:_MAX_HEADERS]]
    if not any(headers):
        return None
    return (
        ResourceTable(name=name or "table1", headers=headers, row_count=len(rows) - 1),
        len(rows) - 1,
        truncated,
    )


def _plain_text_summary(
    text: str,
    url: str,
) -> tuple[list[ResourceTable], list[str], str, list[str]]:
    """Summarize code or prose as a line-count sample with no columns."""
    lines = [line for line in text.splitlines() if line.strip()]
    description = (_clean(lines[0]) or "") if lines else ""
    suffix = PurePosixPath(urlsplit_path(url)).suffix.lower()
    if suffix in {".py", ".r", ".js", ".ts", ".sh", ".jl", ".m", ".do", ".c", ".cpp"}:
        description = f"Source file with {len(lines)} non-empty line(s)"
    return [], [f"lines={len(lines)}"], description, ["tables", "headers"]


def _table_description(table: ResourceTable, row_count: int) -> str:
    """Describe a parsed table without exposing any cell value."""
    columns = len([header for header in table.headers if header])
    return f"Table with {row_count} data row(s) and {columns} column(s)"


def urlsplit_path(url: str) -> str:
    """Return the path component of a URL without importing urlparse twice."""
    from urllib.parse import urlsplit

    try:
        return urlsplit(url).path
    except ValueError:
        return url


def _name_from_url(url: str, identifier: str) -> str:
    """Return a deterministic fallback name from a URL path or identifier."""
    path = urlsplit_path(url)
    name = PurePosixPath(path).name
    if name:
        return name[:120]
    return identifier[:120]


def _host_label(url: str) -> str:
    """Return a short provider label from the URL host."""
    from urllib.parse import urlsplit

    try:
        hostname = urlsplit(url).hostname
    except ValueError:
        hostname = None
    return (hostname or "unknown").lower()


def _short_description(name: str, resource_type: ResourceType, url: str) -> str:
    """Build a conservative one-line description."""
    return f"{name} ({resource_type.value} resource at {_host_label(url)})"[:_MAX_DESCRIPTION_CHARS]


def _decode(body: bytes) -> str | None:
    """Decode a bounded body as UTF-8, returning ``None`` on binary content."""
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _clean(value: str | None) -> str | None:
    """Collapse whitespace, strip HTML, and bound a free-text field."""
    if value is None:
        return None
    text = re.sub(r"<[^>]{0,500}>", " ", value)
    text = " ".join(text.replace("<", " ").replace(">", " ").split())
    if not text:
        return None
    return text[:_MAX_DESCRIPTION_CHARS]


__all__ = [
    "build_card",
    "render_card_line",
    "resource_unknowns",
    "summarize_content",
    "urlsplit_path",
]
