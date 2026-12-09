"""Schema migrations for the per-run SQLite store.

The slice creates the review-pipeline tables from the design contract and omits
``executions``, ``fetches``, ``resources``, and ``check_results`` because the
inspector, resolver, and deterministic checks are out of scope. Columns beyond
the design DDL are additive fields the frozen domain models already carry
(``files.name``/``reason``, ``spans.instruction_like``/``image_hash``/
``model_version``, ``claims.span_id``, and the run provenance JSON blobs needed
to rebuild ``RunManifest``); the design column list does not cover them.
"""

from __future__ import annotations

import sqlite3
from typing import Final

SCHEMA_VERSION: Final[int] = 1

TABLES: Final[tuple[str, ...]] = (
    "runs",
    "papers",
    "files",
    "spans",
    "parse_quality",
    "claims",
    "claim_decisions",
    "verdicts",
    "derived_values",
    "model_calls",
    "quarantine",
    "events",
)

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  schema_version TEXT NOT NULL,
  pipeline_version TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  git_commit TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  manifest_path TEXT,
  execution_consent TEXT NOT NULL,
  vision_enabled INTEGER NOT NULL,
  allow_in_repo INTEGER NOT NULL,
  too_long_policy TEXT NOT NULL,
  budget_json TEXT NOT NULL,
  providers_json TEXT NOT NULL,
  roles_json TEXT NOT NULL,
  input_hashes_json TEXT NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS papers (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  title TEXT,
  status TEXT NOT NULL,
  failure_reason TEXT,
  sections_not_assessed_json TEXT NOT NULL,
  started_at TEXT NOT NULL,
  ended_at TEXT,
  cost_usd REAL,
  validation_status TEXT,
  PRIMARY KEY (run_id, paper_id)
);

CREATE TABLE IF NOT EXISTS files (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  path TEXT NOT NULL,
  name TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  material_type TEXT,
  label TEXT NOT NULL,
  tier TEXT NOT NULL,
  visible INTEGER NOT NULL,
  reason TEXT,
  PRIMARY KEY (run_id, paper_id, path)
);

CREATE TABLE IF NOT EXISTS spans (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  span_id TEXT NOT NULL,
  file TEXT NOT NULL,
  kind TEXT NOT NULL,
  page INTEGER,
  char_start INTEGER,
  char_end INTEGER,
  bbox_json TEXT,
  text TEXT NOT NULL,
  text_hash TEXT NOT NULL,
  section TEXT,
  table_id TEXT,
  figure_id TEXT,
  sheet TEXT,
  row INTEGER,
  col INTEGER,
  line_start INTEGER,
  line_end INTEGER,
  visible INTEGER NOT NULL,
  instruction_like INTEGER NOT NULL,
  image_hash TEXT,
  model_version TEXT,
  PRIMARY KEY (paper_id, span_id)
);

CREATE TABLE IF NOT EXISTS parse_quality (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  page INTEGER NOT NULL,
  chars INTEGER NOT NULL,
  tables INTEGER NOT NULL,
  figures INTEGER NOT NULL,
  figures_with_caption INTEGER NOT NULL,
  skipped_reason TEXT,
  PRIMARY KEY (run_id, paper_id, page)
);

CREATE TABLE IF NOT EXISTS claims (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  claim_id TEXT NOT NULL,
  text TEXT NOT NULL,
  claim_type TEXT,
  claim_type_source TEXT,
  type_dispute_json TEXT,
  is_main INTEGER NOT NULL,
  is_central INTEGER NOT NULL,
  status TEXT NOT NULL,
  quantitative_json TEXT,
  locator_json TEXT,
  span_id TEXT,
  PRIMARY KEY (run_id, paper_id, claim_id)
);

CREATE TABLE IF NOT EXISTS claim_decisions (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  claim_id TEXT NOT NULL,
  candidate_span_id TEXT NOT NULL,
  rank INTEGER NOT NULL,
  selected INTEGER NOT NULL,
  reject_reason TEXT,
  review_call_id TEXT,
  updated_by TEXT NOT NULL,
  PRIMARY KEY (run_id, paper_id, claim_id, candidate_span_id)
);

CREATE TABLE IF NOT EXISTS verdicts (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  claim_id TEXT NOT NULL,
  value TEXT NOT NULL,
  reason_code TEXT NOT NULL,
  basis_code TEXT NOT NULL,
  basis_refs_json TEXT NOT NULL,
  evidence_confidence TEXT NOT NULL,
  evidence_confidence_rationale TEXT NOT NULL,
  evidence_refs_json TEXT NOT NULL,
  model_call_id TEXT,
  PRIMARY KEY (run_id, paper_id, claim_id)
);

CREATE TABLE IF NOT EXISTS derived_values (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  derived_id TEXT NOT NULL,
  operation TEXT NOT NULL,
  input_span_ids_json TEXT NOT NULL,
  unit TEXT,
  precision INTEGER NOT NULL,
  computed_output TEXT,
  PRIMARY KEY (paper_id, derived_id)
);

CREATE TABLE IF NOT EXISTS model_calls (
  call_id TEXT PRIMARY KEY,
  run_id TEXT,
  paper_id TEXT,
  role TEXT NOT NULL,
  provider_id TEXT NOT NULL,
  configured_model TEXT,
  provider_model_version TEXT,
  prompt_hash TEXT NOT NULL,
  prompt_tokens INTEGER NOT NULL,
  cached_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  reasoning_tokens INTEGER NOT NULL,
  image_tokens INTEGER NOT NULL,
  finish_reason TEXT,
  error_class TEXT,
  latency_ms INTEGER NOT NULL,
  retry_count INTEGER NOT NULL,
  http_status INTEGER,
  cost_free_usd REAL NOT NULL,
  cost_paid_usd REAL NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quarantine (
  quarantine_id TEXT NOT NULL,
  run_id TEXT,
  paper_id TEXT NOT NULL,
  file TEXT NOT NULL,
  page INTEGER,
  span_id TEXT,
  record_json TEXT NOT NULL,
  PRIMARY KEY (paper_id, quarantine_id)
);

CREATE TABLE IF NOT EXISTS events (
  event_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  kind TEXT NOT NULL,
  record_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_spans_run_paper ON spans (run_id, paper_id);
CREATE INDEX IF NOT EXISTS idx_claims_run_paper ON claims (run_id, paper_id);
CREATE INDEX IF NOT EXISTS idx_quarantine_file ON quarantine (file);
CREATE INDEX IF NOT EXISTS idx_quarantine_page ON quarantine (page);
CREATE INDEX IF NOT EXISTS idx_quarantine_span ON quarantine (span_id);
CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events (run_id, seq);
"""


def migrate(conn: sqlite3.Connection) -> None:
    """Create the slice tables and record the schema version.

    Idempotent: running it again on an up-to-date database is a no-op. A
    database written by a newer schema raises instead of being downgraded.

    Raises:
        RuntimeError: if the database schema version is newer than this code.
    """
    row = conn.execute("PRAGMA user_version").fetchone()
    current = int(row[0]) if row is not None else 0
    if current > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {current} is newer than supported {SCHEMA_VERSION}"
        )
    conn.executescript(_SCHEMA)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
