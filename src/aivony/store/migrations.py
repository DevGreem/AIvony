"""Schema migrations for the per-run SQLite store.

The slice creates the review-pipeline tables from the design contract. Version 5
adds the ``executions`` table used by the opt-in sandbox; version 6 adds the
``fetches`` and ``resources`` audit tables for the opt-in resource resolver and
the additive ``runs.resolve_enabled`` toggle; version 7 adds the optional
``runs.name`` label. Every migration here is additive and keeps existing rows.
``check_results`` is present from version 3 for the deterministic data checks.
Columns beyond the design DDL are additive
fields the frozen domain models already carry (``files.name``/``reason``,
``spans.instruction_like``/``image_hash``/``model_version``, ``claims.span_id``,
and the run provenance JSON blobs needed to rebuild ``RunManifest``); the design
column list does not cover them.
"""

from __future__ import annotations

import sqlite3
from typing import Final

SCHEMA_VERSION: Final[int] = 7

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
    "check_results",
    "executions",
    "fetches",
    "resources",
    "model_calls",
    "quarantine",
    "manifest_versions",
    "events",
)

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY,
  name TEXT,
  schema_version TEXT NOT NULL,
  pipeline_version TEXT NOT NULL,
  policy_version TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  git_commit TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  manifest_path TEXT,
  execution_consent TEXT NOT NULL,
  vision_enabled INTEGER NOT NULL,
  resolve_enabled INTEGER NOT NULL DEFAULT 0,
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
  file TEXT NOT NULL,
  page INTEGER NOT NULL,
  chars INTEGER NOT NULL,
  tables INTEGER NOT NULL,
  figures INTEGER NOT NULL,
  figures_with_caption INTEGER NOT NULL,
  skipped_reason TEXT,
  PRIMARY KEY (run_id, paper_id, file, page)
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

CREATE TABLE IF NOT EXISTS check_results (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  check_id TEXT NOT NULL,
  claim_id TEXT NOT NULL,
  template_id TEXT NOT NULL,
  inputs_json TEXT NOT NULL,
  output TEXT,
  reported_value TEXT,
  locator_json TEXT,
  status TEXT NOT NULL,
  basis_code TEXT NOT NULL,
  tier TEXT NOT NULL,
  source_kind TEXT NOT NULL,
  evidence_ref_json TEXT,
  PRIMARY KEY (run_id, paper_id, check_id)
);

CREATE TABLE IF NOT EXISTS executions (
  execution_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  command TEXT NOT NULL,
  isolation_tier TEXT NOT NULL,
  exit_code INTEGER,
  duration_ms INTEGER NOT NULL,
  input_hash TEXT NOT NULL,
  output_hash TEXT,
  failure_class TEXT,
  output_summary TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fetches (
  fetch_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  identifier TEXT NOT NULL,
  url TEXT NOT NULL,
  doi TEXT,
  resource_type TEXT,
  license TEXT,
  size_bytes INTEGER,
  access_status TEXT,
  http_status INTEGER,
  sha256 TEXT,
  failure_class TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resources (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  resource_id TEXT NOT NULL,
  card_json TEXT NOT NULL,
  sha256 TEXT,
  created_at TEXT NOT NULL,
  PRIMARY KEY (run_id, paper_id, resource_id)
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
  cost_free_usd REAL,
  cost_paid_usd REAL,
  cache_hit INTEGER NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS manifest_versions (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  hash TEXT NOT NULL,
  visible_json TEXT NOT NULL,
  held_json TEXT NOT NULL,
  reason TEXT,
  actor TEXT,
  created_at TEXT NOT NULL,
  active INTEGER NOT NULL,
  PRIMARY KEY (run_id, paper_id, version)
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
CREATE INDEX IF NOT EXISTS idx_executions_run_paper ON executions (run_id, paper_id);
CREATE INDEX IF NOT EXISTS idx_fetches_run_paper ON fetches (run_id, paper_id);
CREATE INDEX IF NOT EXISTS idx_quarantine_file ON quarantine (file);
CREATE INDEX IF NOT EXISTS idx_quarantine_page ON quarantine (page);
CREATE INDEX IF NOT EXISTS idx_quarantine_span ON quarantine (span_id);
CREATE INDEX IF NOT EXISTS idx_manifest_versions_active
  ON manifest_versions (run_id, paper_id, active);
CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events (run_id, seq);
"""

# Version 1 keyed parse quality by ``(run_id, paper_id, page)``, which collides
# when a paper ships an article and a supplement with the same page number.
# SQLite cannot change a primary key in place, so the migration rebuilds the
# table and copies every legacy row into it.
_NEW_PARSE_QUALITY: Final[str] = """
CREATE TABLE parse_quality_new (
  run_id TEXT NOT NULL,
  paper_id TEXT NOT NULL,
  file TEXT NOT NULL,
  page INTEGER NOT NULL,
  chars INTEGER NOT NULL,
  tables INTEGER NOT NULL,
  figures INTEGER NOT NULL,
  figures_with_caption INTEGER NOT NULL,
  skipped_reason TEXT,
  PRIMARY KEY (run_id, paper_id, file, page)
);
"""

_COPY_PARSE_QUALITY: Final[str] = """
INSERT INTO parse_quality_new (
  run_id, paper_id, file, page, chars, tables, figures,
  figures_with_caption, skipped_reason
)
SELECT
  old.run_id,
  old.paper_id,
  COALESCE(
    (
      SELECT CASE WHEN COUNT(*) = 1 THEN MIN(pdf.path) ELSE '' END
      FROM files AS pdf
      WHERE pdf.run_id = old.run_id
        AND pdf.paper_id = old.paper_id
        AND pdf.visible = 1
        AND lower(pdf.path) LIKE '%.pdf'
    ),
    ''
  ),
  old.page,
  old.chars,
  old.tables,
  old.figures,
  old.figures_with_caption,
  old.skipped_reason
FROM parse_quality AS old
"""

# Version 1 declared model-call costs NOT NULL, but ``None`` is the cost
# ledger's "price unavailable" value and ``cache_hit`` marks a response served
# without a provider call. SQLite cannot relax NOT NULL in place, so the
# migration rebuilds the table and copies every legacy row with ``cache_hit``
# defaulting to 0.
_NEW_MODEL_CALLS: Final[str] = """
CREATE TABLE model_calls_new (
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
  cost_free_usd REAL,
  cost_paid_usd REAL,
  cache_hit INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
"""

_COPY_MODEL_CALLS: Final[str] = """
INSERT INTO model_calls_new (
  call_id, run_id, paper_id, role, provider_id, configured_model,
  provider_model_version, prompt_hash, prompt_tokens, cached_tokens,
  output_tokens, reasoning_tokens, image_tokens, finish_reason, error_class,
  latency_ms, retry_count, http_status, cost_free_usd, cost_paid_usd,
  cache_hit, created_at
)
SELECT
  call_id, run_id, paper_id, role, provider_id, configured_model,
  provider_model_version, prompt_hash, prompt_tokens, cached_tokens,
  output_tokens, reasoning_tokens, image_tokens, finish_reason, error_class,
  latency_ms, retry_count, http_status, cost_free_usd, cost_paid_usd,
  {cache_hit}, created_at
FROM model_calls
"""


def migrate(conn: sqlite3.Connection) -> None:
    """Create the slice tables and record the schema version.

    Idempotent: running it again on an up-to-date database is a no-op. A
    database written by a newer schema raises instead of being downgraded.

    Raises:
        RuntimeError: if the database schema version is newer than this code,
            or if a reconstructing migration cannot preserve every row.
    """
    row = conn.execute("PRAGMA user_version").fetchone()
    current = int(row[0]) if row is not None else 0
    if current > SCHEMA_VERSION:
        raise RuntimeError(
            f"database schema version {current} is newer than supported {SCHEMA_VERSION}"
        )
    _migrate_parse_quality(conn)
    _migrate_model_calls(conn)
    conn.executescript(_SCHEMA)
    _add_missing_columns(conn)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Add additive columns that ``CREATE TABLE IF NOT EXISTS`` cannot add.

    ``runs.resolve_enabled`` arrived with the resource resolver. Existing run
    databases keep their rows and default to resolution disabled.
    ``runs.name`` arrived with the optional run label; legacy rows stay ``NULL``.
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(runs)")}
    if columns and "resolve_enabled" not in columns:
        conn.execute("ALTER TABLE runs ADD COLUMN resolve_enabled INTEGER NOT NULL DEFAULT 0")
    if columns and "name" not in columns:
        conn.execute("ALTER TABLE runs ADD COLUMN name TEXT")


def _migrate_parse_quality(conn: sqlite3.Connection) -> None:
    """Rebuild a version-1 ``parse_quality`` table in one transaction.

    The single visible PDF path is copied into every legacy row. When the
    paper has several visible PDFs the file is unknowable, so the row keeps an
    empty string and is treated as legacy data; a new run writes complete rows.
    """
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(parse_quality)")}
    if not columns or "file" in columns:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(_NEW_PARSE_QUALITY)
        conn.execute(_COPY_PARSE_QUALITY)
        old_count = _count(conn, "parse_quality")
        new_count = _count(conn, "parse_quality_new")
        if old_count != new_count:
            raise RuntimeError(
                "parse_quality migration would lose rows: "
                f"{old_count} old rows, {new_count} copied rows"
            )
        conn.execute("DROP TABLE parse_quality")
        conn.execute("ALTER TABLE parse_quality_new RENAME TO parse_quality")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _migrate_model_calls(conn: sqlite3.Connection) -> None:
    """Rebuild a version-1 ``model_calls`` table with nullable costs.

    A missing price is stored as ``NULL`` and a cached response as
    ``cache_hit = 1``. Existing rows keep their costs and are marked as
    non-cache hits, which is what version 1 could represent.
    """
    info = {str(row[1]): row for row in conn.execute("PRAGMA table_info(model_calls)")}
    if not info:
        return
    costs_nullable = not bool(info["cost_free_usd"][3]) and not bool(info["cost_paid_usd"][3])
    if "cache_hit" in info and costs_nullable:
        return
    cache_hit = "cache_hit" if "cache_hit" in info else "0"
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(_NEW_MODEL_CALLS)
        conn.execute(_COPY_MODEL_CALLS.replace("{cache_hit}", cache_hit))
        old_count = _count(conn, "model_calls")
        new_count = _count(conn, "model_calls_new")
        if old_count != new_count:
            raise RuntimeError(
                "model_calls migration would lose rows: "
                f"{old_count} old rows, {new_count} copied rows"
            )
        conn.execute("DROP TABLE model_calls")
        conn.execute("ALTER TABLE model_calls_new RENAME TO model_calls")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _count(conn: sqlite3.Connection, table: str) -> int:
    """Return the row count of a trusted internal table name."""
    row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
    return 0 if row is None else int(row[0])
