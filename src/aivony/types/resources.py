"""External-resource records: identifiers, fetch attempts, cards, and slices.

The resolver records every attempt in ``fetches`` and every catalog card in
``resources``. A card never carries the resource body; it carries deterministic
metadata, a content hash, and the access and independence status that decide
whether the resource can support the ``independent_data`` evidence tier.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .enums import IndependenceStatus, ResourceAccess, ResourceType


class ResourceIdentifier(BaseModel):
    """One URL, DOI, or accession found in a visible paper span."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    identifier: str
    kind: Literal["url", "doi", "accession"]
    span_id: str
    in_scope: bool = True


class ResourceTable(BaseModel):
    """One deterministic table summary extracted from a fetched resource."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1)
    headers: list[str] = []
    row_count: int | None = None


class FetchRecord(BaseModel):
    """One resource-resolution attempt, successful or not."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fetch_id: str
    run_id: str
    paper_id: str
    identifier: str
    url: str
    doi: str | None = None
    resource_type: ResourceType | None = None
    license: str | None = None
    size_bytes: int | None = None
    access_status: ResourceAccess | None = None
    http_status: int | None = None
    sha256: str | None = None
    failure_class: str | None = None
    created_at: str


class ResourceCard(BaseModel):
    """The deterministic catalog card the reviewer is allowed to see."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    resource_id: str
    evidence_id: str
    paper_id: str
    identifier: str
    name: str
    provider: str
    resource_type: ResourceType
    accessions: list[str] = []
    tables: list[ResourceTable] = []
    sample_sizes: list[str] = []
    license: str = "unknown"
    access_status: ResourceAccess = ResourceAccess.UNKNOWN
    sha256: str | None = None
    size_bytes: int | None = None
    http_status: int | None = None
    description: str = ""
    independence: IndependenceStatus = IndependenceStatus.UNKNOWN
    in_scope: bool = True
    failure_class: str | None = None
    authors: list[str] = []
    unknown: list[str] = []

    @property
    def evidence_available(self) -> bool:
        """Whether this resource can support ``independent_data`` at all."""
        return (
            self.failure_class is None
            and self.access_status is ResourceAccess.OPEN
            and self.in_scope
            and self.independence is IndependenceStatus.INDEPENDENT
            and self.sha256 is not None
        )


class ResourceSlice(BaseModel):
    """A bounded, catalog-only slice handed to the ``fetch_resource`` tool."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    resource_id: str
    content: str
    status: str = "ok"
    truncated: bool = False
    in_scope: bool = True
