"""Closed allowlist and deny-overrides for the optional resource resolver.

The resolver may only read from the hosts and schemes listed here, and only
dataset, code, or record resources. Everything a paper cites that is a paper,
commentary, peer review, correction, retraction, replication, or published
re-analysis is refused even when its host is allowlisted. There is no
authentication: the fetch client is built without credentials and never writes
to the source.
"""

from __future__ import annotations

from typing import Final
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from aivony.types import ResourceType

ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"https"})

# Hosts are compared case-insensitively. Subdomains are not matched implicitly;
# add every endpoint the resolver actually uses.
ALLOWED_HOSTS: Final[frozenset[str]] = frozenset(
    {
        "api.crossref.org",
        "api.datacite.org",
        "api.github.com",
        "github.com",
        "raw.githubusercontent.com",
        "gist.githubusercontent.com",
        "zenodo.org",
        "www.zenodo.org",
        "ncbi.nlm.nih.gov",
        "www.ncbi.nlm.nih.gov",
        "eutils.ncbi.nlm.nih.gov",
        "www.ebi.ac.uk",
        "www.synapse.org",
        "synapse.org",
    }
)

# Canonical provider hosts used to build metadata endpoints from an accession.
CROSSREF_HOST: Final[str] = "api.crossref.org"
DATACITE_HOST: Final[str] = "api.datacite.org"
GITHUB_API_HOST: Final[str] = "api.github.com"
ZENODO_API_HOST: Final[str] = "zenodo.org"

ALLOWED_TYPES: Final[frozenset[ResourceType]] = frozenset(
    {ResourceType.DATASET, ResourceType.CODE, ResourceType.RECORD}
)

# Deny-overrides win over any allowlisted host or type hint.
FORBIDDEN_TYPE_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "article",
        "journal-article",
        "journal article",
        "proceedings-article",
        "proceedings article",
        "book-chapter",
        "book chapter",
        "commentary",
        "comment",
        "editorial",
        "erratum",
        "letter",
        "peer-review",
        "peer review",
        "correction",
        "retraction",
        "retraction notice",
        "replication",
        "replication study",
        "reanalysis",
        "re-analysis",
        "published re-analysis",
        "posted-content",
        "preprint",
    }
)

_TYPE_TOKENS: Final[dict[str, ResourceType]] = {
    "dataset": ResourceType.DATASET,
    "data set": ResourceType.DATASET,
    "database": ResourceType.DATASET,
    "collection": ResourceType.DATASET,
    "software": ResourceType.CODE,
    "code": ResourceType.CODE,
    "source code": ResourceType.CODE,
    "record": ResourceType.RECORD,
    "physicalobject": ResourceType.RECORD,
    "physical object": ResourceType.RECORD,
    "workflow": ResourceType.RECORD,
}

FAILURE_HOST_NOT_ALLOWED: Final[str] = "host_not_allowed"
FAILURE_FORBIDDEN_TYPE: Final[str] = "forbidden_type"
FAILURE_ACCESS_CONTROLLED: Final[str] = "access_controlled"
FAILURE_SIZE_CAP: Final[str] = "size_cap"
FAILURE_TIMEOUT: Final[str] = "timeout"
FAILURE_HTTP_ERROR: Final[str] = "http_error"
FAILURE_CONTENT_TYPE: Final[str] = "content_type"
FAILURE_UNKNOWN_IDENTIFIER: Final[str] = "unknown_identifier"
FAILURE_PARSE_ERROR: Final[str] = "parse_error"

FAILURE_CLASSES: Final[tuple[str, ...]] = (
    FAILURE_HOST_NOT_ALLOWED,
    FAILURE_FORBIDDEN_TYPE,
    FAILURE_ACCESS_CONTROLLED,
    FAILURE_SIZE_CAP,
    FAILURE_TIMEOUT,
    FAILURE_HTTP_ERROR,
    FAILURE_CONTENT_TYPE,
    FAILURE_UNKNOWN_IDENTIFIER,
    FAILURE_PARSE_ERROR,
)

MAX_RESOURCES_PER_PAPER: Final[int] = 6
MAX_BYTES: Final[int] = 2 * 1024 * 1024
MAX_METADATA_BYTES: Final[int] = 512 * 1024
MAX_SECONDS: Final[float] = 10.0
MAX_REDIRECTS: Final[int] = 1
FETCH_DEPTH: Final[int] = 1
USER_AGENT: Final[str] = "aivony-resolver/1 (offline-review; no auth)"

# Content types that can carry a dataset, code, or record. A PDF is refused as
# a forbidden article resource instead of being parsed as data.
_ALLOWED_CONTENT_PREFIXES: Final[tuple[str, ...]] = (
    "text/",
    "application/json",
    "application/ld+json",
    "application/x-ndjson",
    "application/xml",
    "application/zip",
    "application/gzip",
    "application/x-gzip",
    "application/x-tar",
    "application/octet-stream",
)
_FORBIDDEN_CONTENT_TYPES: Final[frozenset[str]] = frozenset(
    {"application/pdf", "application/x-pdf"}
)

# Query parameters that would carry a credential or a signed capability. The
# resolver never authenticates, so a URL that needs one is refused instead of
# being stored in the fetch audit trail.
_SENSITIVE_QUERY_NAMES: Final[frozenset[str]] = frozenset(
    {
        "access_token",
        "api_key",
        "apikey",
        "auth",
        "key",
        "password",
        "secret",
        "sig",
        "signature",
        "token",
    }
)


def host_of(url: str) -> str | None:
    """Return the lower-case host of a URL, or ``None`` when unparsable."""
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
    except ValueError:
        return None
    return None if hostname is None else hostname.lower()


def check_url(url: str) -> str | None:
    """Return the failure class for a URL, or ``None`` when it is allowed."""
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        scheme = parts.scheme.lower()
    except ValueError:
        return FAILURE_HOST_NOT_ALLOWED
    if scheme not in ALLOWED_SCHEMES or hostname is None:
        return FAILURE_HOST_NOT_ALLOWED
    if parts.username is not None or parts.password is not None:
        # Credentials in a URL are authentication; never fetch them.
        return FAILURE_HOST_NOT_ALLOWED
    if hostname.lower() not in ALLOWED_HOSTS:
        return FAILURE_HOST_NOT_ALLOWED
    try:
        query_names = {name.lower() for name, _value in parse_qsl(parts.query)}
    except ValueError:
        return FAILURE_HOST_NOT_ALLOWED
    if query_names & _SENSITIVE_QUERY_NAMES:
        return FAILURE_HOST_NOT_ALLOWED
    return None


def is_allowed_url(url: str) -> bool:
    """Whether a URL may be fetched at all."""
    return check_url(url) is None


def has_sensitive_query(url: str) -> bool:
    """Whether a URL carries a token or a signed capability in its query."""
    try:
        parts = urlsplit(url)
        names = {name.lower() for name, _value in parse_qsl(parts.query)}
    except ValueError:
        return False
    return bool(names & _SENSITIVE_QUERY_NAMES)


def redact_url(url: str) -> str:
    """Replace credential-like query values so audit rows never keep a secret."""
    if not has_sensitive_query(url):
        return url
    try:
        parts = urlsplit(url)
        pairs = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return url
    redacted = [
        (name, "REDACTED" if name.lower() in _SENSITIVE_QUERY_NAMES else value)
        for name, value in pairs
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(redacted), parts.fragment))


def normalize_type(value: str | None) -> ResourceType | None:
    """Map a provider type token to an allowed resource type, if possible."""
    if value is None:
        return None
    token = " ".join(value.strip().lower().replace("_", " ").split())
    if not token or token in FORBIDDEN_TYPE_TOKENS:
        return None
    return _TYPE_TOKENS.get(token)


def is_forbidden_type(value: str | None) -> bool:
    """Whether a provider type token is an explicit deny-override."""
    if value is None:
        return False
    token = " ".join(value.strip().lower().replace("_", " ").split())
    return token in FORBIDDEN_TYPE_TOKENS


def type_for_host(url: str) -> ResourceType | None:
    """Return the deterministic type implied by a provider host."""
    host = host_of(url)
    if host is None:
        return None
    if host in {
        "github.com",
        "raw.githubusercontent.com",
        "gist.githubusercontent.com",
        "api.github.com",
    }:
        return ResourceType.CODE
    if host in {"zenodo.org", "www.zenodo.org"}:
        return ResourceType.RECORD
    if host.endswith("ncbi.nlm.nih.gov") or host == "www.ebi.ac.uk":
        return ResourceType.DATASET
    if host in {"www.synapse.org", "synapse.org"}:
        return ResourceType.DATASET
    return None


def content_type_allowed(content_type: str) -> bool:
    """Whether a response content type can carry a bounded text/data sample."""
    media_type = content_type.split(";", 1)[0].strip().lower()
    if not media_type:
        return False
    if media_type in _FORBIDDEN_CONTENT_TYPES:
        return False
    return any(media_type.startswith(prefix) for prefix in _ALLOWED_CONTENT_PREFIXES)


def is_forbidden_content_type(content_type: str) -> bool:
    """Whether the response is a document the deny-overrides exclude."""
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in _FORBIDDEN_CONTENT_TYPES


__all__ = [
    "ALLOWED_HOSTS",
    "ALLOWED_SCHEMES",
    "ALLOWED_TYPES",
    "CROSSREF_HOST",
    "DATACITE_HOST",
    "FAILURE_ACCESS_CONTROLLED",
    "FAILURE_CLASSES",
    "FAILURE_CONTENT_TYPE",
    "FAILURE_FORBIDDEN_TYPE",
    "FAILURE_HOST_NOT_ALLOWED",
    "FAILURE_HTTP_ERROR",
    "FAILURE_PARSE_ERROR",
    "FAILURE_SIZE_CAP",
    "FAILURE_TIMEOUT",
    "FAILURE_UNKNOWN_IDENTIFIER",
    "FETCH_DEPTH",
    "FORBIDDEN_TYPE_TOKENS",
    "GITHUB_API_HOST",
    "MAX_BYTES",
    "MAX_METADATA_BYTES",
    "MAX_REDIRECTS",
    "MAX_RESOURCES_PER_PAPER",
    "MAX_SECONDS",
    "USER_AGENT",
    "ZENODO_API_HOST",
    "check_url",
    "content_type_allowed",
    "has_sensitive_query",
    "host_of",
    "is_allowed_url",
    "is_forbidden_content_type",
    "is_forbidden_type",
    "normalize_type",
    "redact_url",
    "type_for_host",
]
