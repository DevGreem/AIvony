"""Schema generation, drift detection, and committed artifact tests."""

from __future__ import annotations

import json
from pathlib import Path

from aivony.render import check_run_log_schema, write_run_log_schema
from aivony.types.schema import check_schema, dossier_json_schema, write_schema

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "dossier.schema.json"
RUN_LOG_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schemas" / "run_log.schema.json"


def test_committed_schema_matches_generated_bytes(tmp_path: Path) -> None:
    generated = tmp_path / "dossier.schema.json"
    write_schema(generated)
    assert generated.read_bytes() == SCHEMA_PATH.read_bytes()


def test_check_schema_detects_drift(tmp_path: Path) -> None:
    path = tmp_path / "dossier.schema.json"
    write_schema(path)
    assert check_schema(path) is True

    path.write_text("{}\n", encoding="utf-8")
    assert check_schema(path) is False
    assert check_schema(tmp_path / "missing.json") is False


def test_schema_documents_both_records_and_policy_version() -> None:
    schema = dossier_json_schema()
    definitions = schema["$defs"]
    assert isinstance(definitions, dict)
    assert "DossierRecord" in definitions
    assert "CollectionSummaryRecord" in definitions

    text = SCHEMA_PATH.read_text(encoding="utf-8")
    assert "DossierRecord" in text
    assert "CollectionSummaryRecord" in text
    assert "policy_version" in text
    assert '"schema_version"' in text


def test_schema_documents_recommendation_confidence_percent() -> None:
    generated = json.dumps(dossier_json_schema())
    assert '"confidence_percent"' in generated
    assert '"minimum": 0' in generated
    assert '"maximum": 100' in generated

    committed = SCHEMA_PATH.read_text(encoding="utf-8")
    assert '"confidence_percent"' in committed


def test_committed_run_log_schema_matches_generated_bytes(tmp_path: Path) -> None:
    generated = tmp_path / "run_log.schema.json"
    write_run_log_schema(generated)
    assert generated.read_bytes() == RUN_LOG_SCHEMA_PATH.read_bytes()


def test_run_log_schema_check_detects_drift(tmp_path: Path) -> None:
    path = tmp_path / "run_log.schema.json"
    write_run_log_schema(path)
    assert check_run_log_schema(path) is True

    path.write_text("{}\n", encoding="utf-8")
    assert check_run_log_schema(path) is False
    assert check_run_log_schema(tmp_path / "missing.json") is False


def test_run_log_schema_documents_calls_papers_and_totals() -> None:
    schema = RUN_LOG_SCHEMA_PATH.read_text(encoding="utf-8")
    for definition in ("RunLog", "RunLogCall", "RunLogPaper", "RunLogTotals"):
        assert definition in schema
    for field in (
        "name",
        "elapsed_ms",
        "prompt_hash",
        "latency_ms",
        "cost_free_usd",
        "cost_paid_usd",
    ):
        assert field in schema
    assert "api_key" not in schema
