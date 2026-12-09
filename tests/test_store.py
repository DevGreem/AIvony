"""Store tests: migrations, typed round-trips, quarantine, and run layout."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from pydantic import ValidationError

from aivony.store import (
    SCHEMA_VERSION,
    TABLES,
    Database,
    LockError,
    ManifestVersion,
    Repository,
    UnsafePathError,
    compute_file_hashes,
    find_git_root,
    prepare_run,
    publish_dossier,
    release_lock,
    resolve_roots,
    write_validation,
)
from aivony.types import (
    BasisCode,
    Budget,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    Confidence,
    DerivedValue,
    EvidenceCandidate,
    EvidenceRef,
    EvidenceTier,
    FileRecord,
    LLMCall,
    LocatorKind,
    PageQuality,
    PaperRecord,
    PaperStatus,
    ProviderConfig,
    QuantitativeClaim,
    QuarantineRecord,
    Role,
    RoleConfig,
    RunManifest,
    RunStatus,
    SourceKind,
    Span,
    TypeDispute,
    ValidationFinding,
    ValidationReport,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
)

RUN_ID = "run-1"
PAPER_ID = "paper-a"
OTHER_PAPER_ID = "paper-b"
STARTED_AT = "2026-01-02T03:04:05+00:00"
ENDED_AT = "2026-01-02T04:05:06+00:00"
BBOX: tuple[float, float, float, float] = (10.0, 20.0, 30.0, 40.0)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[Database]:
    """A migrated temporary database closed after the test."""
    database = Database(tmp_path / "run.sqlite")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def repository(db: Database) -> Repository:
    """A repository with one inserted run."""
    repo = Repository(db)
    repo.insert_run(_manifest())
    return repo


def _manifest(allow_in_repo: bool = False) -> RunManifest:
    return RunManifest(
        run_id=RUN_ID,
        schema_version="1",
        pipeline_version="1",
        policy_version="1",
        prompt_version="1",
        git_commit="abc123",
        config_hash="config-hash",
        manifest_path=None,
        providers=[
            ProviderConfig(
                id="mock",
                base_url="http://127.0.0.1:9/v1",
                api_key_env="MOCK_API_KEY",
                supports_vision=False,
            )
        ],
        roles={Role.REVIEWER: RoleConfig(provider_id="mock", model="mock")},
        execution_consent="disabled",
        vision_enabled=False,
        allow_in_repo=allow_in_repo,
        too_long_policy="stop",
        budget=Budget(max_requests=10, budget_usd=1.5),
        input_hashes={"paper.pdf": "pdf-hash", "data/measurements.csv": "csv-hash"},
        started_at=STARTED_AT,
        ended_at=None,
    )


def _paper() -> PaperRecord:
    return PaperRecord(
        run_id=RUN_ID,
        paper_id=PAPER_ID,
        title="A synthetic trial",
        status=PaperStatus.OK,
        failure_reason=None,
        sections_not_assessed=["Methods"],
        started_at=STARTED_AT,
        ended_at=ENDED_AT,
        cost_usd=0.25,
        validation_status="pass",
    )


def _file_record(
    path: str,
    *,
    tier: EvidenceTier = EvidenceTier.PAPER_TABLE,
    label: str = "paper",
    visible: bool = True,
    reason: str | None = None,
) -> FileRecord:
    return FileRecord(
        path=path,
        name=Path(path).name,
        sha256=f"sha256-{path}",
        material_type="Article PDF" if path.endswith(".pdf") else "Processed study data",
        label=label,
        tier=tier,
        visible=visible,
        reason=reason,
    )


def _page_span(span_id: str = "S1", page: int = 1, visible: bool = True) -> Span:
    return Span(
        span_id=span_id,
        file="paper.pdf",
        kind=LocatorKind.PAGE_SPAN,
        page=page,
        char_start=0,
        char_end=42,
        bbox=BBOX,
        text="The intervention reduced the primary outcome by 20%.",
        text_hash=f"span-hash-{span_id}",
        section="Abstract",
        visible=visible,
    )


def _table_span() -> Span:
    return Span(
        span_id="S3",
        file="paper.pdf",
        kind=LocatorKind.TABLE_CELL,
        page=2,
        char_start=None,
        char_end=None,
        table_id="T1",
        row=3,
        col=2,
        text="12.4",
        text_hash="cell-hash",
        visible=True,
    )


def _claim() -> Claim:
    return Claim(
        id="C1",
        text="The intervention reduced the primary outcome by 20%.",
        claim_type=ClaimType.CAUSAL,
        claim_type_source=ClaimTypeSource.TRIGGER,
        type_dispute=TypeDispute(
            claim_id="C1",
            original_type=ClaimType.CAUSAL,
            proposed_type=ClaimType.DESCRIPTIVE,
            reason="No intervention arm is described.",
            rerun_result=ClaimType.CAUSAL,
        ),
        is_main=True,
        is_central=True,
        status=ClaimStatus.OK,
        quantitative=QuantitativeClaim(
            value=20.0,
            comparator="control",
            unit="%",
            numerator=20.0,
            denominator=100.0,
            reported_text="by 20%",
            source_span="S1",
        ),
        locator=_page_span().to_locator(),
        span_id="S1",
    )


def _verdict() -> VerdictRecord:
    return VerdictRecord(
        value=VerdictValue.VERIFIED,
        reason_code=VerdictReason.EVIDENCE_SUPPORTS,
        basis_code=BasisCode.RANDOMIZED,
        basis_refs=["C1", "S1"],
        evidence_confidence=Confidence.HIGH,
        evidence_confidence_rationale="Randomized trial with independent data.",
        evidence_refs=[
            EvidenceRef(
                span_id="S1",
                locator=_page_span().to_locator(),
                text="The intervention reduced the primary outcome by 20%.",
                tier=EvidenceTier.INDEPENDENT_DATA,
                source_kind=SourceKind.TEXT,
                matches_claim=True,
            )
        ],
    )


def _derived_value() -> DerivedValue:
    return DerivedValue(
        id="D1",
        operation="percentage",
        input_span_ids=["S1", "S3"],
        unit="%",
        precision=1,
        computed_output="12.5",
    )


def _model_call() -> LLMCall:
    return LLMCall(
        call_id="MC1",
        run_id=RUN_ID,
        paper_id=PAPER_ID,
        role=Role.REVIEWER,
        provider_id="mock",
        configured_model="mock",
        provider_model_version="mock",
        prompt_hash="prompt-hash",
        prompt_tokens=100,
        cached_tokens=0,
        output_tokens=50,
        reasoning_tokens=0,
        image_tokens=0,
        finish_reason="stop",
        error_class=None,
        latency_ms=12,
        retry_count=0,
        http_status=200,
        cost_free_usd=0.0,
        cost_paid_usd=0.0,
        created_at=STARTED_AT,
    )


def _quarantine() -> QuarantineRecord:
    return QuarantineRecord(
        quarantine_id="Q1",
        paper_id=PAPER_ID,
        file="supplements/correction.pdf",
        page=2,
        span_id="S9",
        label="correction",
        reason="prohibited_type",
        redacted_header="Correction to",
        text_hash="correction-hash",
    )


def _scalar_int(conn: sqlite3.Connection, query: str) -> int:
    row = conn.execute(query).fetchone()
    assert row is not None
    value = row[0]
    assert isinstance(value, int)
    return value


def _scalar_str(conn: sqlite3.Connection, query: str) -> str:
    row = conn.execute(query).fetchone()
    assert row is not None
    value = row[0]
    assert isinstance(value, str)
    return value


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return {str(row[0]) for row in rows}


def test_migration_creates_schema_and_is_idempotent(db: Database) -> None:
    db.migrate()

    conn = db.connect()
    assert _scalar_int(conn, "PRAGMA user_version") == SCHEMA_VERSION
    assert _table_names(conn) == set(TABLES)
    assert {"fetches", "resources"}.isdisjoint(_table_names(conn))
    assert "executions" in _table_names(conn)
    assert _scalar_str(conn, "PRAGMA journal_mode").lower() == "wal"
    assert _scalar_int(conn, "PRAGMA busy_timeout") == 5000
    assert _scalar_int(conn, "PRAGMA foreign_keys") == 1


def test_migration_adds_manifest_versions_to_a_v3_database(db: Database) -> None:
    db.migrate()
    conn = db.connect()
    _ = conn.execute("DROP TABLE manifest_versions")
    _ = conn.execute("PRAGMA user_version = 3")
    conn.commit()

    db.migrate()

    assert _scalar_int(conn, "PRAGMA user_version") == SCHEMA_VERSION
    assert "manifest_versions" in _table_names(conn)


def test_manifest_versions_keep_one_active_and_preserve_old_rows(
    repository: Repository,
    db: Database,
) -> None:
    first = ManifestVersion(
        run_id=RUN_ID,
        paper_id=PAPER_ID,
        version=1,
        hash="a" * 64,
        visible={"files": ["paper.pdf"], "pages": ["paper.pdf:1"], "spans": ["S1"]},
        held=[
            {
                "held_id": "H1",
                "paper_id": PAPER_ID,
                "file": "paper.pdf",
                "page": 2,
                "reason": "ambiguous_header",
                "redacted_header": "Corrections",
                "span_id": None,
            }
        ],
        reason="initial",
        actor="run",
        created_at=STARTED_AT,
        active=True,
    )
    repository.insert_manifest_version(first)

    stored = repository.get_active_manifest_version(RUN_ID, PAPER_ID)
    assert stored == first
    assert repository.next_manifest_version(RUN_ID, PAPER_ID) == 2

    second = ManifestVersion(
        run_id=RUN_ID,
        paper_id=PAPER_ID,
        version=2,
        hash="b" * 64,
        visible={"files": ["paper.pdf"], "pages": ["paper.pdf:1", "paper.pdf:2"], "spans": ["S1"]},
        held=[],
        reason="reviewed",
        actor="tester",
        created_at=ENDED_AT,
        active=True,
    )
    repository.insert_manifest_version(second)

    active = repository.get_active_manifest_version(RUN_ID, PAPER_ID)
    assert active == second
    versions = repository.list_manifest_versions(RUN_ID, PAPER_ID)
    assert [version.version for version in versions] == [1, 2]
    assert [version.active for version in versions] == [False, True]
    assert repository.get_manifest_version(RUN_ID, PAPER_ID, 1) == replace(first, active=False)
    assert repository.list_active_manifest_versions(RUN_ID) == [second]
    assert repository.next_manifest_version("missing", PAPER_ID) == 1
    row = (
        db.connect()
        .execute(
            "SELECT COUNT(*) FROM manifest_versions WHERE run_id = ? AND active = 1",
            (RUN_ID,),
        )
        .fetchone()
    )
    assert row is not None and int(row[0]) == 1


def test_run_manifest_round_trip(repository: Repository, db: Database) -> None:
    manifest = _manifest()
    assert repository.get_run(RUN_ID) == manifest
    assert repository.get_policy_version(RUN_ID) == "1"
    assert repository.get_run("missing") is None
    assert repository.get_policy_version("missing") is None

    repository.set_run_status(RUN_ID, RunStatus.PARTIAL, ended_at=ENDED_AT)
    stored = repository.get_run(RUN_ID)
    assert stored is not None
    assert stored.ended_at == ENDED_AT
    row = db.connect().execute("SELECT status FROM runs WHERE run_id = ?", (RUN_ID,)).fetchone()
    assert row is not None
    assert str(row["status"]) == RunStatus.PARTIAL.value

    with pytest.raises(KeyError):
        repository.set_run_status("missing", RunStatus.FAILED)


def test_paper_file_and_span_round_trip(repository: Repository) -> None:
    paper = _paper()
    repository.upsert_paper(paper)
    assert repository.get_paper(RUN_ID, PAPER_ID) == paper
    assert repository.get_paper(RUN_ID, "missing") is None

    repository.insert_file(RUN_ID, PAPER_ID, _file_record("paper.pdf"))
    repository.insert_file(
        RUN_ID,
        PAPER_ID,
        _file_record(
            "data/measurements.csv",
            tier=EvidenceTier.AUTHOR_DATA,
            label="data",
        ),
    )
    repository.insert_file(
        RUN_ID,
        PAPER_ID,
        _file_record(
            "supplements/correction.pdf",
            tier=EvidenceTier.NONE,
            label="correction",
            visible=False,
            reason="prohibited_type",
        ),
    )
    files = repository.get_files(RUN_ID, PAPER_ID)
    assert [record.path for record in files] == [
        "data/measurements.csv",
        "paper.pdf",
        "supplements/correction.pdf",
    ]
    assert files[0].name == "measurements.csv"
    assert files[2].reason == "prohibited_type"
    assert files[2].visible is False

    repository.insert_spans(
        RUN_ID,
        PAPER_ID,
        [_page_span("S1"), _page_span("S2", page=2, visible=False), _table_span()],
    )
    visible = repository.get_spans(RUN_ID, PAPER_ID)
    assert [span.span_id for span in visible] == ["S1", "S3"]
    every_span = repository.get_spans(RUN_ID, PAPER_ID, visible_only=False)
    assert [span.span_id for span in every_span] == ["S1", "S2", "S3"]
    assert repository.get_span("S1") == _page_span("S1")
    assert repository.get_span("S2") == _page_span("S2", page=2, visible=False)
    assert repository.get_span("S3") == _table_span()
    assert repository.get_span("S99") is None


def test_parse_quality_round_trip(repository: Repository) -> None:
    article_page_one = PageQuality(
        file="paper.pdf",
        page=1,
        chars=1200,
        tables=1,
        figures=1,
        figures_with_caption=1,
    )
    article_page_two = PageQuality(
        file="paper.pdf", page=2, chars=0, skipped_reason="no_text_layer"
    )
    supplement_page_one = PageQuality(
        file="supplements/supplementary_information.pdf",
        page=1,
        chars=640,
        tables=1,
    )
    repository.insert_parse_quality(RUN_ID, PAPER_ID, article_page_two)
    repository.insert_parse_quality(RUN_ID, PAPER_ID, supplement_page_one)
    repository.insert_parse_quality(RUN_ID, PAPER_ID, article_page_one)

    assert repository.get_parse_quality(RUN_ID, PAPER_ID) == [
        article_page_one,
        article_page_two,
        supplement_page_one,
    ]
    assert repository.get_parse_quality(RUN_ID, "missing") == []


def test_parse_quality_keeps_duplicate_pages_across_files(repository: Repository) -> None:
    article = PageQuality(file="paper.pdf", page=1, chars=1200)
    supplement = PageQuality(
        file="supplements/supplementary_information.pdf",
        page=1,
        chars=400,
        tables=1,
    )

    repository.insert_parse_quality(RUN_ID, PAPER_ID, article)
    repository.insert_parse_quality(RUN_ID, PAPER_ID, supplement)

    assert repository.get_parse_quality(RUN_ID, PAPER_ID) == [article, supplement]


def test_migration_rebuilds_parse_quality_and_copies_legacy_rows(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite"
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
            PRAGMA user_version = 1;
            """
        )
        conn.executemany(
            "INSERT INTO files VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    RUN_ID,
                    "single",
                    "paper.pdf",
                    "paper.pdf",
                    "h1",
                    "Article PDF",
                    "paper",
                    "paper_table",
                    1,
                    None,
                ),
                (
                    RUN_ID,
                    "multi",
                    "paper.pdf",
                    "paper.pdf",
                    "h2",
                    "Article PDF",
                    "paper",
                    "paper_table",
                    1,
                    None,
                ),
                (
                    RUN_ID,
                    "multi",
                    "supplements/supplementary_information.pdf",
                    "supplementary_information.pdf",
                    "h3",
                    "Supplement PDF",
                    "supplement",
                    "paper_table",
                    1,
                    None,
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO parse_quality VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (RUN_ID, "single", 1, 1000, 1, 0, 0, None),
                (RUN_ID, "single", 2, 800, 0, 1, 1, None),
                (RUN_ID, "multi", 1, 900, 0, 0, 0, None),
            ],
        )
    finally:
        conn.close()

    database = Database(path)
    database.migrate()
    try:
        repository = Repository(database)
        assert _scalar_int(database.connect(), "PRAGMA user_version") == SCHEMA_VERSION
        single = repository.get_parse_quality(RUN_ID, "single")
        assert [(page.file, page.page) for page in single] == [
            ("paper.pdf", 1),
            ("paper.pdf", 2),
        ]
        # A legacy paper with several visible PDFs cannot know the source file.
        assert repository.get_parse_quality(RUN_ID, "multi") == [
            PageQuality(file="", page=1, chars=900)
        ]
        repository.insert_parse_quality(
            RUN_ID,
            "multi",
            PageQuality(file="supplements/supplementary_information.pdf", page=1, chars=300),
        )
        assert [
            (page.file, page.page) for page in repository.get_parse_quality(RUN_ID, "multi")
        ] == [
            ("", 1),
            ("supplements/supplementary_information.pdf", 1),
        ]
    finally:
        database.close()


def test_failed_parse_quality_migration_keeps_the_old_table(tmp_path: Path) -> None:
    path = tmp_path / "broken.sqlite"
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        conn.executescript(
            """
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
            INSERT INTO parse_quality VALUES ('run-1', 'paper-a', 1, 10, 0, 0, 0, NULL);
            PRAGMA user_version = 1;
            """
        )
    finally:
        conn.close()

    database = Database(path)
    with pytest.raises(sqlite3.OperationalError, match="files"):
        database.migrate()

    columns = {
        str(row[1]) for row in database.connect().execute("PRAGMA table_info(parse_quality)")
    }
    assert "file" not in columns
    assert _scalar_int(database.connect(), "SELECT COUNT(*) FROM parse_quality") == 1
    assert _scalar_int(database.connect(), "PRAGMA user_version") == 1
    database.close()


def test_claim_decision_and_verdict_round_trip(repository: Repository, db: Database) -> None:
    claim = _claim()
    repository.insert_claim(RUN_ID, PAPER_ID, claim)
    assert repository.get_claims(RUN_ID, PAPER_ID) == [claim]

    candidate = EvidenceCandidate(
        span_id="S1",
        locator=claim.locator if claim.locator is not None else _page_span().to_locator(),
        text=claim.text,
        rank=1,
        selected=True,
        reject_reason=None,
        tier=EvidenceTier.INDEPENDENT_DATA,
        source_kind=SourceKind.TEXT,
    )
    repository.insert_claim_decision(RUN_ID, PAPER_ID, claim.id, candidate, "reviewer")
    decision = (
        db.connect()
        .execute(
            """
            SELECT rank, selected, reject_reason, updated_by FROM claim_decisions
            WHERE run_id = ? AND paper_id = ? AND claim_id = ? AND candidate_span_id = ?
            """,
            (RUN_ID, PAPER_ID, claim.id, candidate.span_id),
        )
        .fetchone()
    )
    assert decision is not None
    assert int(decision["rank"]) == 1
    assert bool(decision["selected"]) is True
    assert decision["reject_reason"] is None
    assert str(decision["updated_by"]) == "reviewer"

    verdict = _verdict()
    repository.insert_verdict(RUN_ID, PAPER_ID, claim.id, verdict)
    assert repository.get_verdict(RUN_ID, PAPER_ID, claim.id) == verdict
    assert repository.get_verdicts(RUN_ID, PAPER_ID) == {claim.id: verdict}
    assert repository.get_verdict(RUN_ID, PAPER_ID, "C99") is None


def test_derived_value_and_model_call_round_trip(repository: Repository, db: Database) -> None:
    derived = _derived_value()
    repository.insert_derived_value(RUN_ID, PAPER_ID, derived)
    assert repository.get_derived_value(derived.id) == derived
    assert repository.get_derived_value("D99") is None

    call = _model_call()
    repository.insert_model_call(call)
    row = (
        db.connect()
        .execute(
            "SELECT role, prompt_hash, http_status, cost_paid_usd FROM model_calls WHERE call_id = ?",
            (call.call_id,),
        )
        .fetchone()
    )
    assert row is not None
    assert str(row["role"]) == Role.REVIEWER.value
    assert str(row["prompt_hash"]) == "prompt-hash"
    assert int(row["http_status"]) == 200
    assert float(row["cost_paid_usd"]) == 0.0


def test_quarantine_stores_metadata_only(repository: Repository, db: Database) -> None:
    record = _quarantine()
    repository.insert_quarantine(record)

    assert repository.is_quarantined(span_id="S9")
    assert repository.is_quarantined(file="supplements/correction.pdf") is False
    assert repository.is_quarantined(file="supplements/correction.pdf", page=2)
    assert repository.is_quarantined(page=2)
    assert repository.is_quarantined(file="paper.pdf", page=2) is False
    assert repository.is_quarantined(span_id="S1") is False
    assert repository.is_quarantined() is False

    file_level = QuarantineRecord(
        quarantine_id="Q2",
        paper_id=PAPER_ID,
        file="paper.pdf",
        label="correction",
        reason="prohibited_type",
        redacted_header="Correction to",
        text_hash="file-hash",
    )
    repository.insert_quarantine(file_level)
    assert repository.is_quarantined(file="paper.pdf")
    assert repository.is_quarantined(file="paper.pdf", page=2)

    conn = db.connect()
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(quarantine)").fetchall()}
    assert "body" not in columns

    row = conn.execute(
        "SELECT record_json FROM quarantine WHERE quarantine_id = ? AND paper_id = ?",
        (record.quarantine_id, PAPER_ID),
    ).fetchone()
    assert row is not None
    raw: object = json.loads(str(row["record_json"]))
    assert isinstance(raw, dict)
    stored_keys = {str(key) for key in cast(dict[object, object], raw)}
    assert stored_keys == set(QuarantineRecord.model_fields)

    body = "Correction to the original article: the effect was not significant."
    payload = record.model_dump(mode="json")
    payload["body"] = body
    with pytest.raises(ValidationError):
        QuarantineRecord.model_validate(payload)


def test_file_quarantine_requires_a_file_level_row(repository: Repository) -> None:
    repository.insert_quarantine(
        QuarantineRecord(
            quarantine_id="Q7",
            paper_id=PAPER_ID,
            file="paper.pdf",
            page=2,
            label="correction",
            reason="prohibited_type",
        )
    )
    repository.insert_quarantine(
        QuarantineRecord(
            quarantine_id="Q8",
            paper_id=PAPER_ID,
            file="paper.pdf",
            page=3,
            span_id="S9",
            label="correction",
            reason="prohibited_type",
        )
    )

    assert repository.is_quarantined(page=2)
    assert repository.is_quarantined(file="paper.pdf", page=2)
    assert repository.is_quarantined(span_id="S9")
    assert repository.is_quarantined(file="paper.pdf") is False

    repository.insert_quarantine(
        QuarantineRecord(
            quarantine_id="Q9",
            paper_id=PAPER_ID,
            file="paper.pdf",
            label="correction",
            reason="prohibited_type",
        )
    )
    assert repository.is_quarantined(file="paper.pdf")
    assert repository.is_quarantined(file="paper.pdf", page=42)


def test_ids_are_scoped_per_paper(repository: Repository, db: Database) -> None:
    span_a = _page_span("S1", page=1)
    span_b = _page_span("S1", page=2)
    repository.insert_span(RUN_ID, PAPER_ID, span_a)
    repository.insert_span(RUN_ID, OTHER_PAPER_ID, span_b)

    assert repository.get_span("S1", PAPER_ID) == span_a
    assert repository.get_span("S1", OTHER_PAPER_ID) == span_b
    assert repository.get_span("S1") == span_a
    assert repository.get_span("S1", "missing") is None

    derived_a = DerivedValue(
        id="D1",
        operation="percentage",
        input_span_ids=["S1"],
        unit="%",
        precision=1,
        computed_output="10.0",
    )
    derived_b = DerivedValue(
        id="D1",
        operation="percentage",
        input_span_ids=["S1"],
        unit="%",
        precision=1,
        computed_output="20.0",
    )
    repository.insert_derived_value(RUN_ID, PAPER_ID, derived_a)
    repository.insert_derived_value(RUN_ID, OTHER_PAPER_ID, derived_b)

    assert repository.get_derived_value("D1", PAPER_ID) == derived_a
    assert repository.get_derived_value("D1", OTHER_PAPER_ID) == derived_b
    assert repository.get_derived_value("D1") == derived_a
    assert repository.get_derived_value("D1", "missing") is None

    repository.insert_quarantine(
        QuarantineRecord(
            quarantine_id="Q1",
            paper_id=PAPER_ID,
            file="paper.pdf",
            page=3,
            label="correction",
            reason="prohibited_type",
        )
    )
    repository.insert_quarantine(
        QuarantineRecord(
            quarantine_id="Q1",
            paper_id=OTHER_PAPER_ID,
            file="supplements/correction.pdf",
            label="correction",
            reason="prohibited_type",
        )
    )

    assert repository.is_quarantined(page=3, paper_id=PAPER_ID)
    assert repository.is_quarantined(page=3, paper_id=OTHER_PAPER_ID) is False
    assert repository.is_quarantined(file="supplements/correction.pdf", paper_id=OTHER_PAPER_ID)
    assert repository.is_quarantined(file="supplements/correction.pdf", paper_id=PAPER_ID) is False
    assert repository.is_quarantined(page=3)
    assert repository.is_quarantined(file="supplements/correction.pdf")

    rows = (
        db.connect()
        .execute("SELECT paper_id FROM quarantine WHERE quarantine_id = 'Q1' ORDER BY paper_id")
        .fetchall()
    )
    assert [str(row["paper_id"]) for row in rows] == [PAPER_ID, OTHER_PAPER_ID]


def test_events_append_in_order(repository: Repository, db: Database) -> None:
    repository.insert_event(RUN_ID, "paper_started", {"paper_id": PAPER_ID})
    repository.insert_event(RUN_ID, "paper_finished", {"paper_id": PAPER_ID, "status": "ok"})

    rows = (
        db.connect()
        .execute(
            "SELECT event_id, seq, kind FROM events WHERE run_id = ? ORDER BY seq",
            (RUN_ID,),
        )
        .fetchall()
    )
    assert [(str(row["event_id"]), int(row["seq"]), str(row["kind"])) for row in rows] == [
        ("E1", 1, "paper_started"),
        ("E2", 2, "paper_finished"),
    ]


def test_prepare_run_creates_layout_and_blocks_second_writer(tmp_path: Path) -> None:
    paths = prepare_run(tmp_path / "run-1", str(tmp_path / "data"), allow_in_repo=False)

    assert paths.run_id == "run-1"
    assert paths.out_dir == (tmp_path / "run-1").resolve()
    assert paths.data_dir == (tmp_path / "data" / "runs" / "run-1").resolve()
    assert paths.run_db == paths.data_dir / "run.sqlite"
    assert paths.staging_dir.is_dir()
    assert paths.lock_path.exists()

    with pytest.raises(LockError):
        prepare_run(tmp_path / "run-1", str(tmp_path / "data"), allow_in_repo=False)

    release_lock(paths.lock_path)
    assert paths.lock_path.exists() is False


def test_prepare_run_refuses_a_reused_run_database(tmp_path: Path) -> None:
    data_root = tmp_path / "data"
    first = prepare_run(tmp_path / "first" / "run-1", str(data_root), allow_in_repo=False)
    # The service creates this database right after prepare_run; the store must
    # refuse a second run with the same ID instead of overwriting it.
    _ = first.run_db.write_bytes(b"")

    with pytest.raises(UnsafePathError) as raised:
        prepare_run(tmp_path / "second" / "run-1", str(data_root), allow_in_repo=False)

    message = str(raised.value)
    assert "not empty" in message
    assert "database" in message
    assert "delete" in message
    assert str(first.data_dir) in message
    assert (tmp_path / "second" / "run-1").exists() is False
    assert first.run_db.exists()

    fresh = prepare_run(tmp_path / "second" / "run-2", str(data_root), allow_in_repo=False)
    assert fresh.run_id == "run-2"
    assert fresh.run_db == (data_root / "runs" / "run-2" / "run.sqlite").resolve()


def test_prepare_run_rejects_non_empty_out_dir(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "stale.txt").write_text("old run\n", encoding="utf-8")

    with pytest.raises(UnsafePathError):
        prepare_run(out, str(tmp_path / "data"), allow_in_repo=False)


def test_prepare_run_refuses_git_root_without_flag(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    nested = repo / "papers" / "run-1"
    assert find_git_root(nested) == repo.resolve()

    with pytest.raises(UnsafePathError):
        prepare_run(nested, str(tmp_path / "data"), allow_in_repo=False)

    paths = prepare_run(nested, str(tmp_path / "data"), allow_in_repo=True)
    assert paths.out_dir == nested.resolve()
    assert paths.run_id == "run-1"


def test_find_git_root_accepts_a_git_file(tmp_path: Path) -> None:
    worktree = tmp_path / "worktree"
    (worktree / "sub").mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /tmp/elsewhere\n", encoding="utf-8")

    assert find_git_root(worktree / "sub" / "missing") == worktree.resolve()
    assert find_git_root(tmp_path) is None


def test_resolve_roots_refuses_git_root_without_flag(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    roots = resolve_roots(str(tmp_path / "data"), str(tmp_path / "out"), allow_in_repo=False)
    assert roots.data_root == (tmp_path / "data").resolve()
    assert roots.out_root == (tmp_path / "out").resolve()

    with pytest.raises(UnsafePathError):
        resolve_roots(str(tmp_path / "data"), str(repo / "out"), allow_in_repo=False)

    allowed = resolve_roots(str(tmp_path / "data"), str(repo / "out"), allow_in_repo=True)
    assert allowed.out_root == (repo / "out").resolve()


def test_publish_dossier_and_write_validation(tmp_path: Path) -> None:
    paths = prepare_run(tmp_path / "run-1", str(tmp_path / "data"), allow_in_repo=False)

    publish_dossier(
        paths,
        PAPER_ID,
        {"dossier.json": '{"paper_id": "paper-a"}\n', "dossier.md": "# Dossier\n"},
    )

    assert (paths.out_dir / PAPER_ID / "dossier.json").read_text(encoding="utf-8") == (
        '{"paper_id": "paper-a"}\n'
    )
    assert (paths.out_dir / PAPER_ID / "dossier.md").read_text(encoding="utf-8") == "# Dossier\n"
    assert not (paths.staging_dir / PAPER_ID / "dossier.json").exists()
    assert not any(path.is_file() for path in paths.staging_dir.rglob("*"))

    failed = ValidationReport(
        paper_id=PAPER_ID,
        findings=[
            ValidationFinding(
                rule="check_schema",
                message="dossier failed the schema check",
                severity="error",
                paper_id=PAPER_ID,
                claim_id="C1",
            )
        ],
    )
    validation_path = write_validation(paths, PAPER_ID, failed)
    assert validation_path.name == "validation.json"
    payload = json.loads(validation_path.read_text(encoding="utf-8"))
    assert payload["paper_id"] == PAPER_ID
    assert payload["findings"][0]["rule"] == "check_schema"

    ok_report = ValidationReport(paper_id=PAPER_ID)
    assert ok_report.ok is True
    write_validation(paths, PAPER_ID, ok_report)
    rewritten = json.loads(validation_path.read_text(encoding="utf-8"))
    assert rewritten["findings"] == []

    with pytest.raises(UnsafePathError):
        publish_dossier(paths, "../escape", {"dossier.json": "{}\n"})


def test_publish_dossier_is_one_shot_and_validation_can_follow(tmp_path: Path) -> None:
    paths = prepare_run(tmp_path / "run-1", str(tmp_path / "data"), allow_in_repo=False)
    files = {"dossier.json": '{"paper_id": "paper-a"}\n', "dossier.md": "# Dossier\n"}

    publish_dossier(paths, PAPER_ID, files)

    published = paths.out_dir / PAPER_ID
    assert published.is_dir()
    assert not (paths.staging_dir / PAPER_ID).exists()
    assert (published / "dossier.json").read_text(encoding="utf-8") == files["dossier.json"]
    assert (published / "dossier.md").read_text(encoding="utf-8") == files["dossier.md"]

    with pytest.raises(UnsafePathError):
        publish_dossier(
            paths,
            PAPER_ID,
            {"dossier.json": "{}\n", "dossier.md": "# Another dossier\n"},
        )

    assert (published / "dossier.json").read_text(encoding="utf-8") == files["dossier.json"]
    assert (published / "dossier.md").read_text(encoding="utf-8") == files["dossier.md"]
    assert not (paths.staging_dir / PAPER_ID).exists()

    report = ValidationReport(
        paper_id=PAPER_ID,
        findings=[
            ValidationFinding(
                rule="check_schema",
                message="dossier failed the schema check",
                severity="error",
                paper_id=PAPER_ID,
            )
        ],
    )
    validation_path = write_validation(paths, PAPER_ID, report)

    assert validation_path == published / "validation.json"
    assert (published / "dossier.json").is_file()
    assert (published / "dossier.md").is_file()
    payload = json.loads(validation_path.read_text(encoding="utf-8"))
    assert payload["findings"][0]["severity"] == "error"


def test_publish_and_validation_keep_lf_newlines(tmp_path: Path) -> None:
    paths = prepare_run(tmp_path / "run-1", str(tmp_path / "data"), allow_in_repo=False)
    publish_dossier(
        paths,
        PAPER_ID,
        {
            "dossier.json": '{\n  "paper_id": "paper-a",\n  "summary": "two\\nlines"\n}\n',
            "dossier.md": "# Dossier\n\nSummary line.\n",
        },
    )

    for name in ("dossier.json", "dossier.md"):
        data = (paths.out_dir / PAPER_ID / name).read_bytes()
        assert b"\n" in data
        assert b"\r\n" not in data

    report = ValidationReport(
        paper_id=PAPER_ID,
        findings=[
            ValidationFinding(
                rule="check_schema",
                message="dossier failed the schema check",
                severity="error",
                paper_id=PAPER_ID,
            )
        ],
    )
    validation_path = write_validation(paths, PAPER_ID, report)
    validation_bytes = validation_path.read_bytes()
    assert b"\n" in validation_bytes
    assert b"\r\n" not in validation_bytes


def test_compute_file_hashes_is_stable(tmp_path: Path) -> None:
    folder = tmp_path / "paper"
    (folder / "data").mkdir(parents=True)
    pdf_bytes = b"%PDF-1.4\n"
    csv_bytes = b"a,b\n1,2\n"
    (folder / "paper.pdf").write_bytes(pdf_bytes)
    (folder / "data" / "measurements.csv").write_bytes(csv_bytes)

    hashes = compute_file_hashes(folder)

    assert hashes == {
        "data/measurements.csv": hashlib.sha256(csv_bytes).hexdigest(),
        "paper.pdf": hashlib.sha256(pdf_bytes).hexdigest(),
    }
    assert compute_file_hashes(folder) == hashes
