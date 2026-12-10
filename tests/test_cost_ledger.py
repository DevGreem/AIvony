"""Cost persistence, per-paper aggregation, and the mock-run cost path."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from aivony.service import ReviewService
from aivony.store import SCHEMA_VERSION, Database, Repository
from aivony.types import AppConfig, LLMCall, PaperStatus, Role

_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "mini_paper"
_RUN_ID = "run-cost"
_NOW = datetime.now(UTC).isoformat()


def _call(
    call_id: str,
    *,
    paper_id: str | None,
    free: float | None,
    paid: float | None,
    cache_hit: bool = False,
) -> LLMCall:
    """One model-call row with explicit free and paid costs."""
    return LLMCall(
        call_id=call_id,
        run_id=_RUN_ID,
        paper_id=paper_id,
        role=Role.REVIEWER,
        provider_id="fixture",
        configured_model="fixture-model",
        provider_model_version="fixture-model",
        prompt_hash=f"hash-{call_id}",
        prompt_tokens=10,
        cached_tokens=0,
        output_tokens=5,
        reasoning_tokens=0,
        image_tokens=0,
        finish_reason="stop",
        latency_ms=1,
        retry_count=0,
        http_status=200,
        cost_free_usd=free,
        cost_paid_usd=paid,
        cache_hit=cache_hit,
        created_at=_NOW,
    )


def test_llm_call_cost_defaults_are_unavailable() -> None:
    call = LLMCall(
        call_id="defaults",
        role=Role.REVIEWER,
        provider_id="fixture",
        prompt_hash="hash-defaults",
        created_at=_NOW,
    )

    assert call.cost_free_usd is None
    assert call.cost_paid_usd is None
    assert call.cache_hit is False


def _database(tmp_path: Path) -> Database:
    """A migrated temporary database."""
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    return database


def test_cost_columns_are_nullable(tmp_path: Path) -> None:
    database = _database(tmp_path)
    columns = {
        str(row["name"]): int(row["notnull"])
        for row in database.connect().execute("PRAGMA table_info(model_calls)").fetchall()
    }
    database.close()

    assert columns["cost_free_usd"] == 0
    assert columns["cost_paid_usd"] == 0


def test_unavailable_cost_round_trips_as_null(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = Repository(database)
    repository.insert_model_call(_call("c1", paper_id="paper-a", free=None, paid=None))

    row = (
        database.connect()
        .execute("SELECT cost_free_usd, cost_paid_usd FROM model_calls WHERE call_id = 'c1'")
        .fetchone()
    )
    database.close()

    assert row is not None
    assert row["cost_free_usd"] is None
    assert row["cost_paid_usd"] is None


def test_cache_hit_is_persisted_and_costs_zero(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = Repository(database)
    repository.insert_model_call(
        _call("cache", paper_id="paper-c", free=0.0, paid=0.0, cache_hit=True)
    )

    row = (
        database.connect()
        .execute("SELECT cache_hit, cost_paid_usd FROM model_calls WHERE call_id = 'cache'")
        .fetchone()
    )
    database.close()

    assert row is not None
    assert int(row["cache_hit"]) == 1
    assert float(row["cost_paid_usd"]) == 0.0


def test_paper_cost_sums_priced_calls_once(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = Repository(database)
    repository.insert_model_call(_call("a1", paper_id="paper-a", free=0.0, paid=0.001))
    repository.insert_model_call(_call("a2", paper_id="paper-a", free=0.0, paid=0.002))
    repository.insert_model_call(_call("b1", paper_id="paper-b", free=0.0, paid=0.004))

    assert repository.paper_cost_usd(_RUN_ID, "paper-a") == 0.003
    assert repository.paper_cost_usd(_RUN_ID, "paper-b") == 0.004
    assert repository.paper_cost_usd(_RUN_ID, "paper-absent") is None
    database.close()


def test_paper_cost_is_partial_when_one_call_is_unavailable(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = Repository(database)
    repository.insert_model_call(_call("p1", paper_id="partial", free=0.0, paid=0.001))
    repository.insert_model_call(_call("p2", paper_id="partial", free=None, paid=None))

    assert repository.paper_cost_usd(_RUN_ID, "partial") is None
    database.close()


def test_failed_paper_keeps_the_cost_of_its_calls(tmp_path: Path) -> None:
    database = _database(tmp_path)
    repository = Repository(database)
    repository.insert_model_call(_call("f1", paper_id="failed", free=0.0, paid=0.005))

    assert repository.paper_cost_usd(_RUN_ID, "failed") == 0.005
    database.close()


def test_v1_database_migrates_both_tables_without_losing_rows(tmp_path: Path) -> None:
    path = tmp_path / "v1.sqlite"
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        conn.executescript(
            """
            CREATE TABLE files (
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
            CREATE TABLE parse_quality (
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
            CREATE TABLE model_calls (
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
            PRAGMA user_version = 1;
            """
        )
        _ = conn.execute(
            "INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                _RUN_ID,
                "paper-a",
                "paper.pdf",
                "paper.pdf",
                "h1",
                "Article PDF",
                "paper",
                "paper_table",
                1,
                None,
            ),
        )
        _ = conn.execute(
            "INSERT INTO parse_quality VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (_RUN_ID, "paper-a", 1, 1000, 1, 0, 0, None),
        )
        _ = conn.execute(
            "INSERT INTO model_calls VALUES "
            "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "legacy",
                _RUN_ID,
                "paper-a",
                "reviewer",
                "fixture",
                "fixture-model",
                "fixture-model",
                "hash-legacy",
                10,
                0,
                5,
                0,
                0,
                "stop",
                None,
                1,
                0,
                200,
                0.0,
                0.0,
                _NOW,
            ),
        )
    finally:
        conn.close()

    database = Database(path)
    database.migrate()
    try:
        repository = Repository(database)
        version = database.connect().execute("PRAGMA user_version").fetchone()
        assert version is not None and int(version[0]) == SCHEMA_VERSION
        quality = repository.get_parse_quality(_RUN_ID, "paper-a")
        assert [(page.file, page.page) for page in quality] == [("paper.pdf", 1)]

        repository.insert_model_call(
            _call("after", paper_id="paper-a", free=None, paid=None, cache_hit=True)
        )
        legacy = (
            database.connect()
            .execute("SELECT cost_paid_usd, cache_hit FROM model_calls WHERE call_id = 'legacy'")
            .fetchone()
        )
        after = (
            database.connect()
            .execute("SELECT cost_paid_usd, cache_hit FROM model_calls WHERE call_id = 'after'")
            .fetchone()
        )
        assert legacy is not None and float(legacy["cost_paid_usd"]) == 0.0
        assert int(legacy["cache_hit"]) == 0
        assert after is not None and after["cost_paid_usd"] is None
        assert int(after["cache_hit"]) == 1
    finally:
        database.close()


def test_mock_run_records_a_measured_zero_paper_cost(tmp_path: Path) -> None:
    config = AppConfig(data_root=str(tmp_path / "data"), out_root=str(tmp_path / "out"))
    result = ReviewService(config, mock=True, out=tmp_path / "run").start(_FIXTURE)

    assert result.exit_code == 0
    database = Database(Path(config.data_root or "") / "runs" / result.run_id / "run.sqlite")
    try:
        paper = Repository(database).get_paper(result.run_id, "mini_paper")
    finally:
        database.close()

    assert paper is not None
    assert paper.status is PaperStatus.OK
    assert paper.cost_usd == 0.0
