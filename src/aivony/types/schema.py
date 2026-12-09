"""Deterministic JSON Schema generation for committed dossier artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from .dossier import CollectionSummaryRecord, DossierRecord


class SchemaDocument(BaseModel):
    """Root wrapper that documents both record shapes in one schema file."""

    dossier: DossierRecord
    collection_summary: CollectionSummaryRecord


def dossier_json_schema() -> dict[str, Any]:
    """Return the JSON Schema for the dossier and collection summary records."""
    return SchemaDocument.model_json_schema()


def _schema_bytes() -> bytes:
    """Serialize the schema exactly as it is committed."""
    payload = json.dumps(dossier_json_schema(), indent=2, sort_keys=False) + "\n"
    return payload.encode("utf-8")


def write_schema(path: Path) -> None:
    """Write the schema to ``path``, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_schema_bytes())


def check_schema(path: Path) -> bool:
    """Return whether ``path`` already holds the generated schema bytes."""
    return path.is_file() and path.read_bytes() == _schema_bytes()
