"""Allowlisted identifier extraction, metadata resolution, and bounded fetch.

The resolver is opt-in. It reads only the visible spans it is handed, resolves
only allowlisted hosts, follows at most one allowlisted redirect, and never
follows a link found inside a fetched resource. Every attempt returns a
``FetchRecord``; a successful attempt may also return a catalog card, a stored
evidence span, and a catalog-only slice for the inspector.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Self, cast
from urllib.parse import quote, unquote, urljoin, urlsplit

import httpx

from aivony.parse.pdf import text_hash
from aivony.types import (
    EvidenceTier,
    FetchRecord,
    FileRecord,
    IndependenceStatus,
    LocatorKind,
    ResourceAccess,
    ResourceCard,
    ResourceIdentifier,
    ResourceSlice,
    ResourceType,
    Span,
)

from .allowlist import (
    CROSSREF_HOST,
    DATACITE_HOST,
    FAILURE_ACCESS_CONTROLLED,
    FAILURE_CONTENT_TYPE,
    FAILURE_FORBIDDEN_TYPE,
    FAILURE_HTTP_ERROR,
    FAILURE_PARSE_ERROR,
    FAILURE_SIZE_CAP,
    FAILURE_TIMEOUT,
    FAILURE_UNKNOWN_IDENTIFIER,
    GITHUB_API_HOST,
    MAX_BYTES,
    MAX_METADATA_BYTES,
    MAX_REDIRECTS,
    MAX_RESOURCES_PER_PAPER,
    MAX_SECONDS,
    USER_AGENT,
    ZENODO_API_HOST,
    check_url,
    content_type_allowed,
    has_sensitive_query,
    host_of,
    is_forbidden_content_type,
    is_forbidden_type,
    normalize_type,
    redact_url,
    type_for_host,
)
from .catalog import build_card, render_card_line

_DOI_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w/])10\.\d{4,9}/[-._;()/:A-Za-z0-9]+",
    re.IGNORECASE,
)
_URL_RE: Final[re.Pattern[str]] = re.compile(r"https?://[^\s<>\"'\)\]\}]+", re.IGNORECASE)
_ACCESSION_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"GSE\d+"
    r"|PRJ(?:NA|EB|DB)\d+"
    r"|SR[PRSX]\d+"
    r"|SAM(?:N|D|EA)\d+"
    r"|E-[A-Z]{4}-\d+"
    r"|PXD\d+"
    r"|syn\d+"
    r"|EGA[SD]\d+"
    r"|phs\d+"
    r")\b",
    re.IGNORECASE,
)
_AUTHOR_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"\s*(?:,|;|\band\b|&)\s*", re.IGNORECASE)
_AFFILIATION_RE: Final[re.Pattern[str]] = re.compile(
    r"universit|department|institute|school|college|laborator|hospital|inc\.|ltd",
    re.IGNORECASE,
)
_MAX_PAPER_AUTHOR_LINES: Final[int] = 40
_MAX_PREVIEW_CHARS: Final[int] = 800
_MAX_PREVIEW_LINES: Final[int] = 5
_CACHE_INDEX: Final[str] = "index.json"


@dataclass(frozen=True, slots=True)
class ResolutionOutcome:
    """One identifier's resolution: its audit record and optional catalog data."""

    identifier: ResourceIdentifier
    fetch: FetchRecord
    card: ResourceCard | None = None
    span: Span | None = None
    file: FileRecord | None = None
    slice: ResourceSlice | None = None


@dataclass(frozen=True, slots=True)
class ResourceResolution:
    """The bounded result of resolving one paper's in-scope identifiers."""

    identifiers: list[ResourceIdentifier] = field(default_factory=list[ResourceIdentifier])
    fetches: list[FetchRecord] = field(default_factory=list[FetchRecord])
    cards: list[ResourceCard] = field(default_factory=list[ResourceCard])
    spans: list[Span] = field(default_factory=list[Span])
    files: list[FileRecord] = field(default_factory=list[FileRecord])
    slices: dict[str, ResourceSlice] = field(default_factory=dict[str, ResourceSlice])

    @property
    def failure_classes(self) -> list[str]:
        """Return the distinct failure classes, in first-seen order."""
        return list(
            dict.fromkeys(
                record.failure_class for record in self.fetches if record.failure_class is not None
            )
        )


@dataclass(frozen=True, slots=True)
class _Fetched:
    """The bounded result of one HTTP read."""

    url: str
    body: bytes | None = None
    content_type: str = ""
    http_status: int | None = None
    failure_class: str | None = None
    access_status: ResourceAccess | None = None
    from_cache: bool = False

    @property
    def sha256(self) -> str | None:
        """Content hash, or ``None`` when nothing was read."""
        if self.body is None:
            return None
        return hashlib.sha256(self.body).hexdigest()

    @property
    def size_bytes(self) -> int | None:
        """Read size, or ``None`` when nothing was read."""
        return None if self.body is None else len(self.body)


@dataclass(frozen=True, slots=True)
class _JsonFetch:
    """A JSON metadata read with the provenance needed for the fetch record."""

    payload: dict[str, Any] | None
    fetched: _Fetched
    failure_class: str | None = None


@dataclass(frozen=True, slots=True)
class _Metadata:
    """Provider-neutral metadata used to build a card."""

    title: str | None = None
    description: str | None = None
    license: str | None = None
    authors: list[str] = field(default_factory=list[str])
    url: str | None = None
    type_token: str | None = None
    resource_type: ResourceType | None = None
    accessions: list[str] = field(default_factory=list[str])
    files: list[str] = field(default_factory=list[str])


def extract_identifiers(
    spans: list[Span],
    files_by_path: dict[str, FileRecord] | None = None,
    *,
    scope: set[str] | None = None,
    max_resources: int = MAX_RESOURCES_PER_PAPER,
) -> list[ResourceIdentifier]:
    """Extract URLs, DOIs, and accessions from visible, in-scope spans only.

    README files, quarantined spans, instruction-like text, and files outside
    the paper/supplement scope are ignored. When ``scope`` is given, an
    identifier must also appear in it.
    """
    found: list[ResourceIdentifier] = []
    seen: set[tuple[str, str]] = set()
    for span in spans:
        if not span.visible or span.instruction_like:
            continue
        if _is_readme(span.file):
            continue
        if files_by_path is not None and not _in_resource_scope(span.file, files_by_path):
            continue
        text = span.text
        url_ranges = [(match.start(), match.end()) for match in _URL_RE.finditer(text)]
        candidates: list[tuple[str, str, int, int]] = []
        for match in _URL_RE.finditer(text):
            raw = _trim_url(match.group(0))
            if raw and not has_sensitive_query(raw):
                doi_value = _doi_from_url(raw)
                if doi_value is not None:
                    candidates.append((doi_value, "doi", match.start(), match.end()))
                else:
                    candidates.append((raw, "url", match.start(), match.end()))
        for match in _DOI_RE.finditer(text):
            if _inside_ranges(match.start(), url_ranges):
                continue
            raw = _trim_doi(match.group(0))
            if raw:
                candidates.append((raw, "doi", match.start(), match.end()))
        for match in _ACCESSION_RE.finditer(text):
            if _inside_ranges(match.start(), url_ranges):
                continue
            raw = _canonical_accession(match.group(0))
            if raw:
                candidates.append((raw, "accession", match.start(), match.end()))
        for value, kind, _start, _end in candidates:
            key = (kind, value.lower() if kind == "doi" else value)
            if key in seen:
                continue
            if scope is not None and value not in scope and value.lower() not in scope:
                continue
            seen.add(key)
            found.append(
                ResourceIdentifier(
                    identifier=value,
                    kind=cast(Any, kind),
                    span_id=span.span_id,
                    in_scope=True,
                )
            )
            if len(found) >= max_resources:
                return found
    return found


def resource_scope(
    spans: list[Span],
    files_by_path: dict[str, FileRecord],
) -> set[str]:
    """Return the identifiers the classifier's visible scope allows.

    The scope is the identifier set found in visible paper or supplement spans.
    A caller may intersect this with a narrower classifier scope; the resolver
    can never add an identifier that is not in the visible scope.
    """
    return {
        item.identifier for item in extract_identifiers(spans, files_by_path, max_resources=10_000)
    }


def extract_paper_author_surnames(spans: list[Span]) -> list[str]:
    """Extract probable author surnames from the first visible paper page.

    This is a conservative heuristic: a line must look like a list of personal
    names, not an affiliation. When no line qualifies the result is empty and
    independence stays unknown.
    """
    first_page = [
        span
        for span in spans
        if span.visible
        and span.kind is LocatorKind.PAGE_SPAN
        and span.page == 1
        and _is_paper_file(span.file)
    ]
    if not first_page:
        return []
    lines = first_page[0].text.splitlines()[:_MAX_PAPER_AUTHOR_LINES]
    for line in lines:
        names = _author_line(line)
        if names:
            return names
    return []


def assess_independence(
    resource_authors: list[str],
    paper_authors: list[str],
) -> IndependenceStatus:
    """Compare resource and paper authors, staying unknown without both sides."""
    resource = {surname for author in resource_authors if (surname := _surname(author))}
    paper = {surname for author in paper_authors if (surname := _surname(author))}
    if not resource or not paper:
        return IndependenceStatus.UNKNOWN
    if resource & paper:
        return IndependenceStatus.AUTHOR
    return IndependenceStatus.INDEPENDENT


def accession_target(accession: str) -> tuple[str, ResourceType, ResourceAccess] | None:
    """Map a known accession to its canonical allowlisted URL and type."""
    upper = accession.upper()
    if re.fullmatch(r"GSE\d+", upper):
        return (
            f"https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc={upper}",
            ResourceType.DATASET,
            ResourceAccess.OPEN,
        )
    if re.fullmatch(r"PRJ(?:NA|EB|DB)\d+", upper):
        return (
            f"https://www.ncbi.nlm.nih.gov/bioproject/?term={upper}",
            ResourceType.DATASET,
            ResourceAccess.OPEN,
        )
    if re.fullmatch(r"SR[PRSX]\d+", upper) or re.fullmatch(r"SAM(?:N|D|EA)\d+", upper):
        return (
            f"https://www.ncbi.nlm.nih.gov/sra/?term={upper}",
            ResourceType.DATASET,
            ResourceAccess.OPEN,
        )
    if re.fullmatch(r"E-[A-Z]{4}-\d+", upper):
        return (
            f"https://www.ebi.ac.uk/biostudies/arrayexpress/studies/{upper}",
            ResourceType.DATASET,
            ResourceAccess.OPEN,
        )
    if re.fullmatch(r"PXD\d+", upper):
        return (
            f"https://www.ebi.ac.uk/pride/archive/projects/{upper}",
            ResourceType.DATASET,
            ResourceAccess.OPEN,
        )
    if re.fullmatch(r"SYN\d+", upper):
        return (
            f"https://www.synapse.org/#!Synapse:{accession}",
            ResourceType.DATASET,
            ResourceAccess.CONTROLLED,
        )
    if re.fullmatch(r"EGA[SD]\d+", upper):
        return (
            f"https://www.ebi.ac.uk/ega/studies/{upper}",
            ResourceType.DATASET,
            ResourceAccess.CONTROLLED,
        )
    if re.fullmatch(r"PHS\d+", upper):
        return (
            f"https://www.ncbi.nlm.nih.gov/projects/gap/cgi-bin/study.cgi?study_id={upper}",
            ResourceType.DATASET,
            ResourceAccess.CONTROLLED,
        )
    return None


class Resolver:
    """Allowlisted, depth-one resource resolver with an injected HTTP client."""

    def __init__(
        self,
        *,
        cache_dir: Path | str,
        client: httpx.Client | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = MAX_SECONDS,
        max_bytes: int = MAX_BYTES,
        max_metadata_bytes: int = MAX_METADATA_BYTES,
    ) -> None:
        self._cache_dir: Path = Path(cache_dir)
        self._client: httpx.Client | None = client
        self._transport: httpx.BaseTransport | None = transport
        self._owns_client: bool = client is None
        self._timeout: float = timeout
        self._max_bytes: int = max_bytes
        self._max_metadata_bytes: int = max_metadata_bytes

    def close(self) -> None:
        """Close the internally created HTTP client; an injected one is kept."""
        if self._client is not None and self._owns_client:
            self._client.close()
            self._client = None

    def __enter__(self) -> Self:
        """Support deterministic use in a ``with`` block."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close the owned client on exit."""
        self.close()

    def resolve(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        resource_id: str,
        evidence_id: str,
        paper_authors: list[str] | None = None,
    ) -> ResolutionOutcome:
        """Resolve one identifier into a fetch record and, when possible, a card."""
        authors = paper_authors or []
        if identifier.kind == "doi":
            return self._resolve_doi(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                resource_id=resource_id,
                evidence_id=evidence_id,
                paper_authors=authors,
            )
        if identifier.kind == "accession":
            target = accession_target(identifier.identifier)
            if target is None:
                return self._failure_outcome(
                    identifier,
                    run_id=run_id,
                    paper_id=paper_id,
                    url=identifier.identifier,
                    failure=FAILURE_UNKNOWN_IDENTIFIER,
                )
            url, resource_type, access = target
            if access is ResourceAccess.CONTROLLED:
                return self._controlled_outcome(
                    identifier,
                    run_id=run_id,
                    paper_id=paper_id,
                    resource_id=resource_id,
                    evidence_id=evidence_id,
                    url=url,
                    resource_type=resource_type,
                )
            return self._resolve_url(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                resource_id=resource_id,
                evidence_id=evidence_id,
                url=url,
                resource_type=resource_type,
                paper_authors=authors,
            )
        return self._resolve_url(
            identifier,
            run_id=run_id,
            paper_id=paper_id,
            resource_id=resource_id,
            evidence_id=evidence_id,
            url=identifier.identifier,
            resource_type=None,
            paper_authors=authors,
        )

    # Metadata -------------------------------------------------------------

    def _resolve_doi(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        resource_id: str,
        evidence_id: str,
        paper_authors: list[str],
    ) -> ResolutionOutcome:
        """Resolve DOI metadata through Crossref, then DataCite."""
        doi = identifier.identifier
        crossref = self._crossref_metadata(doi)
        metadata: _Metadata | None = None
        source: _JsonFetch | None = None
        failure: str | None = None
        if crossref.payload is not None:
            metadata = _crossref_to_metadata(crossref.payload)
            source = crossref
        else:
            failure = crossref.failure_class
            datacite = self._datacite_metadata(doi)
            if datacite.payload is not None:
                metadata = _datacite_to_metadata(datacite.payload)
                source = datacite
            else:
                if 404 in {crossref.fetched.http_status, datacite.fetched.http_status}:
                    failure = FAILURE_UNKNOWN_IDENTIFIER
                else:
                    failure = datacite.failure_class or failure or FAILURE_UNKNOWN_IDENTIFIER
        if metadata is None or source is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=source.fetched.url if source is not None else f"https://{CROSSREF_HOST}/",
                failure=failure or FAILURE_PARSE_ERROR,
                doi=doi,
                http_status=source.fetched.http_status if source is not None else None,
            )
        assert source is not None
        if metadata.resource_type is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=source.fetched.url,
                failure=FAILURE_FORBIDDEN_TYPE,
                doi=doi,
                http_status=source.fetched.http_status,
                resource_type=None,
            )
        if is_forbidden_type(metadata.type_token):
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=source.fetched.url,
                failure=FAILURE_FORBIDDEN_TYPE,
                doi=doi,
                http_status=source.fetched.http_status,
                resource_type=metadata.resource_type,
            )

        content: _Fetched | None = None
        content_url = metadata.url
        if (
            content_url is not None
            and check_url(content_url) is None
            and not _is_api_host(content_url)
        ):
            content = self._fetch_url(content_url, limit=self._max_bytes)

        access = ResourceAccess.UNKNOWN
        failure_class: str | None = None
        body: bytes | None = None
        sha: str | None = source.fetched.sha256
        http_status = source.fetched.http_status
        content_type = source.fetched.content_type or "application/json"
        license_value = metadata.license
        if content is not None:
            http_status = content.http_status or http_status
            if content.failure_class is None and content.body is not None:
                body = content.body
                sha = content.sha256
                content_type = content.content_type
                access = ResourceAccess.OPEN
                license_value = metadata.license
            elif content.access_status is ResourceAccess.CONTROLLED:
                access = ResourceAccess.CONTROLLED
                failure_class = FAILURE_ACCESS_CONTROLLED
            elif content.failure_class == FAILURE_FORBIDDEN_TYPE:
                return self._failure_outcome(
                    identifier,
                    run_id=run_id,
                    paper_id=paper_id,
                    url=content.url,
                    failure=FAILURE_FORBIDDEN_TYPE,
                    doi=doi,
                    http_status=content.http_status,
                    resource_type=metadata.resource_type,
                )
            elif content.failure_class in {
                FAILURE_CONTENT_TYPE,
                FAILURE_SIZE_CAP,
                FAILURE_TIMEOUT,
                FAILURE_HTTP_ERROR,
                FAILURE_PARSE_ERROR,
            }:
                failure_class = content.failure_class
                if content.access_status is not None:
                    access = content.access_status
        independence = assess_independence(metadata.authors, paper_authors)
        card = build_card(
            paper_id=paper_id,
            resource_id=resource_id,
            evidence_id=evidence_id,
            identifier=identifier.identifier,
            url=metadata.url or source.fetched.url,
            resource_type=metadata.resource_type,
            title=metadata.title,
            description=metadata.description,
            license=license_value,
            access_status=access,
            independence=independence,
            authors=metadata.authors,
            accessions=[identifier.identifier, *metadata.accessions],
            body=body,
            content_type=content_type,
            http_status=http_status,
            sha256=sha,
            size_bytes=content.size_bytes if content is not None else source.fetched.size_bytes,
            failure_class=failure_class,
        )
        fetch = self._fetch_record(
            run_id=run_id,
            paper_id=paper_id,
            identifier=identifier.identifier,
            url=metadata.url or source.fetched.url,
            doi=doi,
            resource_type=metadata.resource_type,
            license=license_value,
            size_bytes=card.size_bytes,
            access_status=access,
            http_status=http_status,
            sha256=sha,
            failure_class=failure_class,
        )
        return self._outcome(
            identifier,
            fetch,
            card,
            preview=_bounded_preview(body, content_type),
        )

    def _crossref_metadata(self, doi: str) -> _JsonFetch:
        """Read Crossref work metadata for a DOI."""
        url = f"https://{CROSSREF_HOST}/works/{quote(doi, safe='')}"
        return self._fetch_json(url, limit=self._max_metadata_bytes)

    def _datacite_metadata(self, doi: str) -> _JsonFetch:
        """Read DataCite DOI metadata for a DOI."""
        url = f"https://{DATACITE_HOST}/dois/{quote(doi, safe='')}"
        return self._fetch_json(url, limit=self._max_metadata_bytes)

    # URL resolution -------------------------------------------------------

    def _resolve_url(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        resource_id: str,
        evidence_id: str,
        url: str,
        resource_type: ResourceType | None,
        paper_authors: list[str],
    ) -> ResolutionOutcome:
        """Resolve a direct URL, using provider metadata when available."""
        host = host_of(url)
        if host == GITHUB_API_HOST or host == "github.com":
            return self._resolve_github(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                resource_id=resource_id,
                evidence_id=evidence_id,
                url=url,
                paper_authors=paper_authors,
            )
        if host in {ZENODO_API_HOST, "www.zenodo.org"}:
            return self._resolve_zenodo(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                resource_id=resource_id,
                evidence_id=evidence_id,
                url=url,
                paper_authors=paper_authors,
            )
        if host in {"www.synapse.org", "synapse.org"}:
            return self._controlled_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                resource_id=resource_id,
                evidence_id=evidence_id,
                url=url,
                resource_type=resource_type or ResourceType.DATASET,
            )
        failure = check_url(url)
        if failure is not None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=url,
                failure=failure,
                resource_type=resource_type,
            )
        if resource_type is None:
            resource_type = _type_from_url(url)
        if resource_type is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=url,
                failure=FAILURE_FORBIDDEN_TYPE,
            )
        fetched = self._fetch_url(url, limit=self._max_bytes)
        if fetched.failure_class is not None and fetched.body is None:
            if fetched.access_status is ResourceAccess.CONTROLLED:
                return self._controlled_outcome(
                    identifier,
                    run_id=run_id,
                    paper_id=paper_id,
                    resource_id=resource_id,
                    evidence_id=evidence_id,
                    url=fetched.url,
                    resource_type=resource_type,
                )
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=fetched.url,
                failure=fetched.failure_class,
                resource_type=resource_type,
                http_status=fetched.http_status,
                access_status=fetched.access_status,
            )
        access = ResourceAccess.OPEN
        independence = IndependenceStatus.UNKNOWN
        card = build_card(
            paper_id=paper_id,
            resource_id=resource_id,
            evidence_id=evidence_id,
            identifier=identifier.identifier,
            url=fetched.url,
            resource_type=resource_type,
            title=None,
            description=None,
            license=None,
            access_status=access,
            independence=independence,
            authors=[],
            accessions=[identifier.identifier],
            body=fetched.body,
            content_type=fetched.content_type,
            http_status=fetched.http_status,
            sha256=fetched.sha256,
            size_bytes=fetched.size_bytes,
            failure_class=None,
        )
        fetch = self._fetch_record(
            run_id=run_id,
            paper_id=paper_id,
            identifier=identifier.identifier,
            url=fetched.url,
            doi=None,
            resource_type=resource_type,
            license=card.license,
            size_bytes=fetched.size_bytes,
            access_status=access,
            http_status=fetched.http_status,
            sha256=fetched.sha256,
            failure_class=None,
        )
        return self._outcome(
            identifier,
            fetch,
            card,
            preview=_bounded_preview(fetched.body, fetched.content_type),
        )

    def _resolve_github(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        resource_id: str,
        evidence_id: str,
        url: str,
        paper_authors: list[str],
    ) -> ResolutionOutcome:
        """Resolve a GitHub repository through the allowlisted API."""
        owner_repo = _github_owner_repo(url)
        if owner_repo is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=url,
                failure=FAILURE_UNKNOWN_IDENTIFIER,
            )
        api_url = f"https://{GITHUB_API_HOST}/repos/{owner_repo}"
        fetched = self._fetch_json(api_url, limit=self._max_metadata_bytes)
        payload = fetched.payload
        if payload is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=fetched.fetched.url,
                failure=fetched.failure_class or FAILURE_HTTP_ERROR,
                http_status=fetched.fetched.http_status,
                access_status=fetched.fetched.access_status,
            )
        license_payload = payload.get("license")
        license_id: str | None = None
        if isinstance(license_payload, dict):
            candidate = cast(dict[str, Any], license_payload).get("spdx_id")
            if isinstance(candidate, str):
                license_id = candidate
        name = payload.get("full_name") or payload.get("name")
        description = payload.get("description")
        card = build_card(
            paper_id=paper_id,
            resource_id=resource_id,
            evidence_id=evidence_id,
            identifier=identifier.identifier,
            url=url,
            resource_type=ResourceType.CODE,
            title=name if isinstance(name, str) else None,
            description=description if isinstance(description, str) else None,
            license=license_id,
            access_status=ResourceAccess.OPEN,
            independence=IndependenceStatus.UNKNOWN,
            authors=[],
            accessions=[owner_repo],
            body=fetched.fetched.body,
            content_type=fetched.fetched.content_type,
            http_status=fetched.fetched.http_status,
            sha256=fetched.fetched.sha256,
            size_bytes=fetched.fetched.size_bytes,
            failure_class=None,
        )
        fetch = self._fetch_record(
            run_id=run_id,
            paper_id=paper_id,
            identifier=identifier.identifier,
            url=fetched.fetched.url,
            doi=None,
            resource_type=ResourceType.CODE,
            license=card.license,
            size_bytes=fetched.fetched.size_bytes,
            access_status=ResourceAccess.OPEN,
            http_status=fetched.fetched.http_status,
            sha256=fetched.fetched.sha256,
            failure_class=None,
        )
        return self._outcome(identifier, fetch, card)

    def _resolve_zenodo(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        resource_id: str,
        evidence_id: str,
        url: str,
        paper_authors: list[str],
    ) -> ResolutionOutcome:
        """Resolve a Zenodo record through the allowlisted API."""
        record_id = _zenodo_record_id(url)
        if record_id is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=url,
                failure=FAILURE_UNKNOWN_IDENTIFIER,
            )
        api_url = f"https://{ZENODO_API_HOST}/api/records/{record_id}"
        fetched = self._fetch_json(api_url, limit=self._max_metadata_bytes)
        payload = fetched.payload
        if payload is None:
            return self._failure_outcome(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=fetched.fetched.url,
                failure=fetched.failure_class or FAILURE_HTTP_ERROR,
                http_status=fetched.fetched.http_status,
                access_status=fetched.fetched.access_status,
            )
        metadata = _zenodo_metadata(payload)
        independence = assess_independence(metadata.authors, paper_authors)
        card = build_card(
            paper_id=paper_id,
            resource_id=resource_id,
            evidence_id=evidence_id,
            identifier=identifier.identifier,
            url=url,
            resource_type=ResourceType.RECORD,
            title=metadata.title,
            description=metadata.description,
            license=metadata.license,
            access_status=ResourceAccess.OPEN,
            independence=independence,
            authors=metadata.authors,
            accessions=[record_id],
            body=None,
            content_type=fetched.fetched.content_type,
            http_status=fetched.fetched.http_status,
            sha256=fetched.fetched.sha256,
            size_bytes=fetched.fetched.size_bytes,
            failure_class=None,
            metadata_files=metadata.files,
        )
        fetch = self._fetch_record(
            run_id=run_id,
            paper_id=paper_id,
            identifier=identifier.identifier,
            url=fetched.fetched.url,
            doi=None,
            resource_type=ResourceType.RECORD,
            license=card.license,
            size_bytes=fetched.fetched.size_bytes,
            access_status=ResourceAccess.OPEN,
            http_status=fetched.fetched.http_status,
            sha256=fetched.fetched.sha256,
            failure_class=None,
        )
        return self._outcome(identifier, fetch, card)

    def _controlled_outcome(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        resource_id: str,
        evidence_id: str,
        url: str,
        resource_type: ResourceType,
    ) -> ResolutionOutcome:
        """Record a login-gated resource without any request."""
        card = build_card(
            paper_id=paper_id,
            resource_id=resource_id,
            evidence_id=evidence_id,
            identifier=identifier.identifier,
            url=url,
            resource_type=resource_type,
            title=None,
            description=None,
            license=None,
            access_status=ResourceAccess.CONTROLLED,
            independence=IndependenceStatus.UNKNOWN,
            authors=[],
            accessions=[identifier.identifier],
            body=None,
            content_type="",
            http_status=None,
            sha256=None,
            size_bytes=None,
            failure_class=FAILURE_ACCESS_CONTROLLED,
        )
        fetch = self._fetch_record(
            run_id=run_id,
            paper_id=paper_id,
            identifier=identifier.identifier,
            url=url,
            doi=None,
            resource_type=resource_type,
            license=None,
            size_bytes=None,
            access_status=ResourceAccess.CONTROLLED,
            http_status=None,
            sha256=None,
            failure_class=FAILURE_ACCESS_CONTROLLED,
        )
        return self._outcome(identifier, fetch, card)

    # HTTP -----------------------------------------------------------------

    def _fetch_json(self, url: str, *, limit: int) -> _JsonFetch:
        """Fetch and decode a JSON object, keeping the HTTP provenance."""
        fetched = self._fetch_url(url, limit=limit)
        if fetched.failure_class is not None or fetched.body is None:
            return _JsonFetch(payload=None, fetched=fetched, failure_class=fetched.failure_class)
        try:
            decoded: object = json.loads(fetched.body)
        except (TypeError, ValueError):
            return _JsonFetch(payload=None, fetched=fetched, failure_class=FAILURE_PARSE_ERROR)
        if not isinstance(decoded, dict):
            return _JsonFetch(payload=None, fetched=fetched, failure_class=FAILURE_PARSE_ERROR)
        return _JsonFetch(payload=cast(dict[str, Any], decoded), fetched=fetched)

    def _fetch_url(self, url: str, *, limit: int) -> _Fetched:
        """Read one allowlisted URL with timeout, size cap, and one redirect."""
        cached = self._cache_read(url)
        if cached is not None:
            return cached
        client = self._http()
        current = url
        redirects = 0
        while True:
            failure = check_url(current)
            if failure is not None:
                return _Fetched(url=current, failure_class=failure)
            try:
                with client.stream("GET", current, headers={"User-Agent": USER_AGENT}) as response:
                    status = response.status_code
                    if 300 <= status < 400:
                        location = response.headers.get("location")
                        if location is None or redirects >= MAX_REDIRECTS:
                            return _Fetched(
                                url=current,
                                http_status=status,
                                failure_class=FAILURE_HTTP_ERROR,
                            )
                        current = urljoin(current, location)
                        redirects += 1
                        continue
                    if status in {401, 403}:
                        return _Fetched(
                            url=current,
                            http_status=status,
                            failure_class=FAILURE_ACCESS_CONTROLLED,
                            access_status=ResourceAccess.CONTROLLED,
                        )
                    if status < 200 or status >= 400:
                        return _Fetched(
                            url=current,
                            http_status=status,
                            failure_class=FAILURE_HTTP_ERROR,
                        )
                    content_type = response.headers.get("content-type", "")
                    if is_forbidden_content_type(content_type):
                        return _Fetched(
                            url=current,
                            http_status=status,
                            content_type=content_type,
                            failure_class=FAILURE_FORBIDDEN_TYPE,
                        )
                    if not content_type_allowed(content_type):
                        return _Fetched(
                            url=current,
                            http_status=status,
                            content_type=content_type,
                            failure_class=FAILURE_CONTENT_TYPE,
                        )
                    chunks = bytearray()
                    for chunk in response.iter_bytes():
                        chunks.extend(chunk)
                        if len(chunks) > limit:
                            return _Fetched(
                                url=current,
                                http_status=status,
                                content_type=content_type,
                                failure_class=FAILURE_SIZE_CAP,
                            )
                    body = bytes(chunks)
                    if not body:
                        return _Fetched(
                            url=current,
                            http_status=status,
                            content_type=content_type,
                            failure_class=FAILURE_PARSE_ERROR,
                        )
                    fetched = _Fetched(
                        url=current,
                        body=body,
                        content_type=content_type,
                        http_status=status,
                    )
                    self._cache_write(url, fetched)
                    return fetched
            except httpx.TimeoutException:
                return _Fetched(url=current, failure_class=FAILURE_TIMEOUT)
            except httpx.HTTPError:
                return _Fetched(url=current, failure_class=FAILURE_HTTP_ERROR)

    def _http(self) -> httpx.Client:
        """Create the credential-free HTTP client on first use."""
        if self._client is None:
            self._client = httpx.Client(
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=False,
                trust_env=False,
                transport=self._transport,
            )
        return self._client

    # Cache ----------------------------------------------------------------

    @property
    def _index_path(self) -> Path:
        return self._cache_dir / _CACHE_INDEX

    def _cache_key(self, url: str) -> str:
        return hashlib.sha256(f"fetch\x1f{url}".encode()).hexdigest()

    def _cache_read(self, url: str) -> _Fetched | None:
        """Return a cached successful response, or ``None`` on a miss."""
        index = self._read_index()
        entry = index.get(self._cache_key(url))
        if not isinstance(entry, dict):
            return None
        payload = cast(dict[str, Any], entry)
        sha = payload.get("sha256")
        content_type = payload.get("content_type")
        status = payload.get("http_status")
        if not isinstance(sha, str):
            return None
        path = self._cache_dir / sha
        try:
            body = path.read_bytes()
        except OSError:
            return None
        if hashlib.sha256(body).hexdigest() != sha:
            return None
        return _Fetched(
            url=str(payload.get("url") or url),
            body=body,
            content_type=str(content_type or "application/octet-stream"),
            http_status=status if isinstance(status, int) else None,
            from_cache=True,
        )

    def _cache_write(self, url: str, fetched: _Fetched) -> None:
        """Store a successful body by hash and remember it in the index."""
        if fetched.body is None or fetched.sha256 is None:
            return
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_dir / fetched.sha256
            if not path.is_file():
                _atomic_write(path, fetched.body)
            index = self._read_index()
            index[self._cache_key(url)] = {
                "url": redact_url(fetched.url),
                "sha256": fetched.sha256,
                "content_type": fetched.content_type,
                "http_status": fetched.http_status,
            }
            _atomic_write(
                self._index_path,
                json.dumps(index, sort_keys=True, separators=(",", ":")).encode(),
            )
        except OSError:
            # A read-only cache must not break a review; the fetch still counts.
            return

    def _read_index(self) -> dict[str, Any]:
        try:
            raw = self._index_path.read_bytes()
        except OSError:
            return {}
        try:
            decoded: object = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        if not isinstance(decoded, dict):
            return {}
        return cast(dict[str, Any], decoded)

    # Records --------------------------------------------------------------

    def _failure_outcome(
        self,
        identifier: ResourceIdentifier,
        *,
        run_id: str,
        paper_id: str,
        url: str,
        failure: str,
        doi: str | None = None,
        http_status: int | None = None,
        resource_type: ResourceType | None = None,
        access_status: ResourceAccess | None = None,
    ) -> ResolutionOutcome:
        """Build an audit-only outcome that can never become evidence."""
        fetch = self._fetch_record(
            run_id=run_id,
            paper_id=paper_id,
            identifier=identifier.identifier,
            url=url,
            doi=doi,
            resource_type=resource_type,
            license=None,
            size_bytes=None,
            access_status=access_status,
            http_status=http_status,
            sha256=None,
            failure_class=failure,
        )
        return self._outcome(identifier, fetch, None)

    def _fetch_record(
        self,
        *,
        run_id: str,
        paper_id: str,
        identifier: str,
        url: str,
        doi: str | None,
        resource_type: ResourceType | None,
        license: str | None,
        size_bytes: int | None,
        access_status: ResourceAccess | None,
        http_status: int | None,
        sha256: str | None,
        failure_class: str | None,
    ) -> FetchRecord:
        """Build one fetch record per attempt for the audit tables."""
        created_at = datetime.now(UTC).isoformat()
        fetch_id = hashlib.sha256(
            f"{run_id}\x1f{paper_id}\x1f{identifier}\x1f{created_at}".encode()
        ).hexdigest()
        return FetchRecord(
            fetch_id=fetch_id,
            run_id=run_id,
            paper_id=paper_id,
            identifier=redact_url(identifier),
            url=redact_url(url),
            doi=doi,
            resource_type=resource_type,
            license=license,
            size_bytes=size_bytes,
            access_status=access_status,
            http_status=http_status,
            sha256=sha256,
            failure_class=failure_class,
            created_at=created_at,
        )

    def _outcome(
        self,
        identifier: ResourceIdentifier,
        fetch: FetchRecord,
        card: ResourceCard | None,
        preview: str = "",
    ) -> ResolutionOutcome:
        """Attach the synthetic evidence span and tool slice to an eligible card."""
        span: Span | None = None
        file: FileRecord | None = None
        slice_value: ResourceSlice | None = None
        if card is not None:
            line = render_card_line(card)
            content = line if not preview else f"{line}\n{preview}"
            slice_value = ResourceSlice(
                resource_id=card.evidence_id,
                content=content,
                status="ok" if card.evidence_available else (card.failure_class or "unavailable"),
                in_scope=card.in_scope,
            )
            if card.evidence_available:
                file_path = f"resources/{card.resource_id}.catalog"
                span = Span(
                    span_id=card.evidence_id,
                    file=file_path,
                    kind=LocatorKind.FILE_LINE,
                    text=line,
                    text_hash=text_hash(line),
                    line_start=1,
                    line_end=1,
                    visible=True,
                )
                file = FileRecord(
                    path=file_path,
                    name=f"{card.resource_id}.catalog",
                    sha256=card.sha256 or text_hash(line),
                    material_type="External resource",
                    label="resource",
                    tier=EvidenceTier.INDEPENDENT_DATA,
                    visible=True,
                )
        return ResolutionOutcome(
            identifier=identifier,
            fetch=fetch,
            card=card,
            span=span,
            file=file,
            slice=slice_value,
        )


def run_resolution(
    identifiers: list[ResourceIdentifier],
    resolver: Resolver,
    *,
    run_id: str,
    paper_id: str,
    paper_authors: list[str] | None = None,
    max_resources: int = MAX_RESOURCES_PER_PAPER,
) -> ResourceResolution:
    """Resolve at most ``max_resources`` identifiers and keep only in-scope ones."""
    resolution = ResourceResolution(identifiers=identifiers[:max_resources])
    for index, identifier in enumerate(resolution.identifiers, start=1):
        resource_id = f"R{index}"
        try:
            outcome = resolver.resolve(
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                resource_id=resource_id,
                evidence_id=resource_id,
                paper_authors=paper_authors,
            )
        except Exception as error:  # noqa: BLE001 - one bad resource cannot stop the paper
            outcome = resolver._failure_outcome(  # pyright: ignore[reportPrivateUsage]
                identifier,
                run_id=run_id,
                paper_id=paper_id,
                url=identifier.identifier,
                failure=FAILURE_PARSE_ERROR,
            )
            del error
        resolution.fetches.append(outcome.fetch)
        if outcome.card is not None:
            resolution.cards.append(outcome.card)
            if outcome.slice is not None:
                resolution.slices[outcome.slice.resource_id] = outcome.slice
        if outcome.span is not None:
            resolution.spans.append(outcome.span)
        if outcome.file is not None:
            resolution.files.append(outcome.file)
    return resolution


# Metadata conversion ------------------------------------------------------


def _crossref_to_metadata(payload: dict[str, Any]) -> _Metadata:
    """Normalize a Crossref ``message`` object."""
    message = payload.get("message")
    if not isinstance(message, dict):
        message = payload
    entry = cast(dict[str, Any], message)
    type_token = entry.get("type")
    license_value = _first_license(entry.get("license"))
    authors: list[str] = []
    raw_authors = entry.get("author")
    if isinstance(raw_authors, list):
        for item in cast(list[object], raw_authors):
            if not isinstance(item, dict):
                continue
            author = cast(dict[str, Any], item)
            name = " ".join(
                part
                for part in (author.get("given"), author.get("family"))
                if isinstance(part, str) and part.strip()
            ).strip()
            if name:
                authors.append(name)
    return _Metadata(
        title=_first_string(entry.get("title")),
        description=_first_string(entry.get("abstract")),
        license=license_value,
        authors=authors,
        url=_optional_string(entry.get("URL")),
        type_token=type_token if isinstance(type_token, str) else None,
        resource_type=normalize_type(type_token) if isinstance(type_token, str) else None,
        accessions=[],
    )


def _datacite_to_metadata(payload: dict[str, Any]) -> _Metadata:
    """Normalize a DataCite ``data.attributes`` object."""
    raw_data: object = payload.get("data")
    attributes: object = None
    if isinstance(raw_data, dict):
        attributes = cast(dict[str, Any], raw_data).get("attributes")
    if not isinstance(attributes, dict):
        attributes = payload
    entry = cast(dict[str, Any], attributes)
    types = entry.get("types")
    type_token: str | None = None
    if isinstance(types, dict):
        candidate = cast(dict[str, Any], types).get("resourceTypeGeneral")
        if isinstance(candidate, str):
            type_token = candidate
    authors: list[str] = []
    creators = entry.get("creators")
    if isinstance(creators, list):
        for item in cast(list[object], creators):
            if not isinstance(item, dict):
                continue
            creator = cast(dict[str, Any], item)
            raw_name = creator.get("name")
            name = raw_name if isinstance(raw_name, str) else ""
            if not name.strip():
                name = " ".join(
                    part
                    for part in (creator.get("givenName"), creator.get("familyName"))
                    if isinstance(part, str) and part.strip()
                ).strip()
            if name.strip():
                authors.append(name.strip())
    rights = entry.get("rightsList")
    license_value = None
    if isinstance(rights, list):
        for item in cast(list[object], rights):
            if isinstance(item, dict):
                candidate = cast(dict[str, Any], item).get("rightsUri")
                if isinstance(candidate, str) and candidate.strip():
                    license_value = candidate.strip()
                    break
    titles = entry.get("titles")
    title = None
    if isinstance(titles, list):
        for item in cast(list[object], titles):
            if isinstance(item, dict):
                candidate = cast(dict[str, Any], item).get("title")
                if isinstance(candidate, str) and candidate.strip():
                    title = candidate.strip()
                    break
    descriptions = entry.get("descriptions")
    description = None
    if isinstance(descriptions, list):
        for item in cast(list[object], descriptions):
            if isinstance(item, dict):
                candidate = cast(dict[str, Any], item).get("description")
                if isinstance(candidate, str) and candidate.strip():
                    description = candidate.strip()
                    break
    return _Metadata(
        title=title,
        description=description,
        license=license_value,
        authors=authors,
        url=_optional_string(entry.get("url")),
        type_token=type_token,
        resource_type=normalize_type(type_token),
    )


def _zenodo_metadata(payload: dict[str, Any]) -> _Metadata:
    """Normalize a Zenodo record API payload."""
    metadata: dict[str, Any] = {}
    raw_metadata = payload.get("metadata")
    if isinstance(raw_metadata, dict):
        metadata = cast(dict[str, Any], raw_metadata)
    creators: list[str] = []
    raw_creators = metadata.get("creators")
    if isinstance(raw_creators, list):
        for item in cast(list[object], raw_creators):
            if isinstance(item, dict):
                name = cast(dict[str, Any], item).get("name")
                if isinstance(name, str) and name.strip():
                    creators.append(name.strip())
    license_value: str | None = None
    license_payload = metadata.get("license")
    if isinstance(license_payload, dict):
        candidate = cast(dict[str, Any], license_payload).get("id")
        if isinstance(candidate, str):
            license_value = candidate
    elif isinstance(license_payload, str):
        license_value = license_payload
    files: list[str] = []
    raw_files = payload.get("files")
    if isinstance(raw_files, list):
        for item in cast(list[object], raw_files):
            if isinstance(item, dict):
                candidate = cast(dict[str, Any], item).get("key")
                if isinstance(candidate, str) and candidate.strip():
                    files.append(candidate.strip())
    title = metadata.get("title")
    description = metadata.get("description")
    return _Metadata(
        title=title if isinstance(title, str) else None,
        description=description if isinstance(description, str) else None,
        license=license_value,
        authors=creators,
        type_token="record",
        resource_type=ResourceType.RECORD,
        files=files,
    )


# Small helpers ------------------------------------------------------------


def _first_string(value: object) -> str | None:
    if isinstance(value, list):
        for item in cast(list[object], value):
            if isinstance(item, str) and item.strip():
                return item.strip()
        return None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _optional_string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _first_license(value: object) -> str | None:
    if isinstance(value, list):
        for item in cast(list[object], value):
            if isinstance(item, dict):
                candidate = cast(dict[str, Any], item).get("URL")
                if isinstance(candidate, str) and candidate.strip():
                    return candidate.strip()
    return None


def _is_api_host(url: str) -> bool:
    host = host_of(url)
    return host in {CROSSREF_HOST, DATACITE_HOST, GITHUB_API_HOST}


_DATA_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".csv",
        ".tsv",
        ".json",
        ".jsonl",
        ".ndjson",
        ".xlsx",
        ".xls",
        ".parquet",
        ".feather",
        ".rds",
        ".rda",
        ".txt",
    }
)


def _type_from_url(url: str) -> ResourceType | None:
    """Infer the resource type from a URL, keeping raw data files as datasets."""
    base = type_for_host(url)
    host = host_of(url)
    if base is ResourceType.CODE and host in {
        "raw.githubusercontent.com",
        "gist.githubusercontent.com",
    }:
        suffix = Path(urlsplit(url).path).suffix.lower()
        if suffix in _DATA_SUFFIXES:
            return ResourceType.DATASET
    return base


def _github_owner_repo(url: str) -> str | None:
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    pieces = [piece for piece in parts.path.split("/") if piece]
    if (
        parts.hostname is not None
        and parts.hostname.lower() == GITHUB_API_HOST
        and len(pieces) >= 3
        and pieces[0] == "repos"
    ):
        pieces = pieces[1:]
    if len(pieces) < 2:
        return None
    owner, repo = pieces[0], pieces[1]
    repo = repo.removesuffix(".git")
    if not owner or not repo:
        return None
    return f"{owner}/{repo}"


def _zenodo_record_id(url: str) -> str | None:

    try:
        path = urlsplit(url).path
    except ValueError:
        return None
    match = re.search(r"/(?:records?|abs)/(\d+)", path)
    return None if match is None else match.group(1)


def _canonical_accession(value: str) -> str:
    if value.lower().startswith("syn"):
        return "syn" + value[3:]
    return value.upper()


def _trim_url(value: str) -> str:
    trimmed = value.rstrip(".,;:)]}\u2019'\"")
    if trimmed.lower() in {"http://", "https://"}:
        return ""
    return trimmed


def _trim_doi(value: str) -> str:
    return value.rstrip(".,;:)]}\u2019'\"")


def _bounded_preview(body: bytes | None, content_type: str) -> str:
    """Return a small text/CSV preview for the inspector tool, never HTML."""
    if body is None:
        return ""
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type in {"text/html", "application/xhtml+xml", "application/xml", "text/xml"}:
        return ""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return ""
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    preview = "\n".join(lines[:_MAX_PREVIEW_LINES])
    if len(preview) > _MAX_PREVIEW_CHARS:
        preview = preview[: _MAX_PREVIEW_CHARS - 1] + "…"
    return preview


def _doi_from_url(url: str) -> str | None:
    """Normalize a doi.org resolver URL into its DOI identifier."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.hostname is None or parts.hostname.lower() not in {"doi.org", "dx.doi.org"}:
        return None
    candidate = unquote(parts.path.lstrip("/"))
    if candidate.lower().startswith("10.") and "/" in candidate:
        return candidate
    return None


def _inside_ranges(position: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in ranges)


def _is_readme(path: str) -> bool:
    stem = Path(path).stem.lower()
    return stem == "readme"


def _is_paper_file(path: str) -> bool:
    return not _is_readme(path) and Path(path).suffix.lower() in {".pdf", ".xml", ".txt", ".md"}


def _in_resource_scope(path: str, files_by_path: dict[str, FileRecord]) -> bool:
    record = files_by_path.get(path)
    if record is None:
        return False
    return record.label in {"paper", "supplement"}


def _author_line(line: str) -> list[str]:
    text = " ".join(line.split())
    if not text or len(text) > 300 or _AFFILIATION_RE.search(text):
        return []
    if text.lower().startswith(("abstract", "keywords", "introduction")):
        return []
    if not any(separator in text for separator in (",", " and ", " & ", ";")):
        return []
    segments = [segment.strip() for segment in _AUTHOR_SPLIT_RE.split(text) if segment.strip()]
    names: list[str] = []
    for segment in segments:
        cleaned = re.sub(r"[\d*†‡§¶#]+", "", segment).strip(" .")
        words = [word for word in cleaned.split() if word[:1].isupper()]
        if len(cleaned.split()) < 2 or len(words) < 2:
            continue
        surname = cleaned.split()[-1].strip(".,")
        if not surname.isalpha() or len(surname) < 2:
            continue
        names.append(surname)
    return names if len(names) >= 2 else []


def _surname(value: str) -> str:
    words = [word for word in re.split(r"[\s,]+", value.strip()) if word]
    return words[-1].lower() if words else ""


def _atomic_write(path: Path, payload: bytes) -> None:
    """Write bytes atomically inside the cache directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=path.name, dir=path.parent)
    try:
        with open(descriptor, "wb") as handle:
            _ = handle.write(payload)
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


__all__ = [
    "ResolutionOutcome",
    "Resolver",
    "ResourceResolution",
    "accession_target",
    "assess_independence",
    "extract_identifiers",
    "extract_paper_author_surnames",
    "resource_scope",
    "run_resolution",
]
