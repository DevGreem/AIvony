"""Typed insert and query methods over the per-run SQLite store.

Rows are stored as columns plus JSON blobs (serialized with ``json.dumps`` and
``default=str``); callers only ever see frozen domain models from
``aivony.types``. The repository also satisfies the linter's ``SpanResolver``
protocol structurally: :meth:`get_span`, :meth:`get_derived_value`,
:meth:`is_quarantined`, :meth:`get_policy_version`, and
:meth:`get_parse_quality`.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any, cast

from aivony.types import (
    BasisCode,
    Budget,
    CheckResult,
    CheckStatus,
    Claim,
    ClaimStatus,
    ClaimType,
    ClaimTypeSource,
    Confidence,
    DerivedValue,
    EvidenceCandidate,
    EvidenceRef,
    EvidenceTier,
    ExecutionRecord,
    FetchRecord,
    FileRecord,
    IsolationTier,
    LLMCall,
    LocatorKind,
    PageQuality,
    PaperRecord,
    PaperStatus,
    ProviderConfig,
    QuantitativeClaim,
    QuarantineRecord,
    ResourceAccess,
    ResourceCard,
    ResourceType,
    Role,
    RoleConfig,
    RunManifest,
    RunStatus,
    SourceKind,
    Span,
    TypeDispute,
    VerdictReason,
    VerdictRecord,
    VerdictValue,
    locator_from_json,
    locator_to_json,
)

from .db import Database


def _dumps(value: Any) -> str:
    """Serialize a JSON-ready value, falling back to ``str`` for odd leaves."""
    return json.dumps(value, default=str)


def _loads_object(raw: str) -> dict[str, Any]:
    """Parse a stored JSON object or fail loudly on corrupt data."""
    value: object = json.loads(raw)
    if not isinstance(value, dict):
        raise TypeError("stored JSON is not an object")
    return cast(dict[str, Any], value)


def _loads_list(raw: str) -> list[Any]:
    """Parse a stored JSON array or fail loudly on corrupt data."""
    value: object = json.loads(raw)
    if not isinstance(value, list):
        raise TypeError("stored JSON is not an array")
    return cast(list[Any], value)


def _optional_str(value: object) -> str | None:
    """Return a text column as ``str`` or ``None``."""
    return None if value is None else str(value)


def _optional_int(value: object) -> int | None:
    """Return an integer column as ``int`` or ``None``."""
    return None if value is None else int(cast(Any, value))


def _load_bbox(raw: object) -> tuple[float, float, float, float] | None:
    """Rebuild a span bounding box from its JSON array column."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise TypeError("stored bounding box is not text")
    value: object = json.loads(raw)
    if not isinstance(value, list) or len(cast(list[Any], value)) != 4:
        raise TypeError("stored bounding box must have four numbers")
    items = cast(list[Any], value)
    return (float(items[0]), float(items[1]), float(items[2]), float(items[3]))


@dataclass(frozen=True, slots=True)
class ManifestVersion:
    """One immutable visible-manifest version of a paper.

    ``visible`` holds the IDs of the visible files, pages, and spans. ``held``
    holds the serialized held records, including a held span's ``span_id``.
    The active version is the highest ``version`` with ``active`` set.
    """

    run_id: str
    paper_id: str
    version: int
    hash: str
    visible: dict[str, list[str]]
    held: list[dict[str, Any]]
    reason: str | None
    actor: str | None
    created_at: str
    active: bool


class Repository:
    """Typed access to the run database."""

    def __init__(self, db: Database) -> None:
        self.db: Database = db

    # Runs -----------------------------------------------------------------

    def insert_run(self, manifest: RunManifest) -> None:
        """Insert the provenance record for a new run in ``running`` state."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT INTO runs (
                    run_id, name, schema_version, pipeline_version, policy_version,
                    prompt_version, git_commit, config_hash, manifest_path,
                    execution_consent, vision_enabled, resolve_enabled,
                    allow_in_repo, too_long_policy, budget_json, providers_json,
                    roles_json, input_hashes_json, started_at, ended_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    manifest.run_id,
                    manifest.name,
                    manifest.schema_version,
                    manifest.pipeline_version,
                    manifest.policy_version,
                    manifest.prompt_version,
                    manifest.git_commit,
                    manifest.config_hash,
                    manifest.manifest_path,
                    manifest.execution_consent,
                    int(manifest.vision_enabled),
                    int(manifest.resolve_enabled),
                    int(manifest.allow_in_repo),
                    manifest.too_long_policy,
                    _dumps(manifest.budget.model_dump(mode="json")),
                    _dumps([provider.model_dump(mode="json") for provider in manifest.providers]),
                    _dumps(
                        {
                            role.value: config.model_dump(mode="json")
                            for role, config in manifest.roles.items()
                        }
                    ),
                    _dumps(manifest.input_hashes),
                    manifest.started_at,
                    manifest.ended_at,
                    RunStatus.RUNNING.value,
                ),
            )

    def get_run(self, run_id: str) -> RunManifest | None:
        """Rebuild a run manifest from its row, if the run exists."""
        row = self.db.connect().execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        roles: dict[Role, RoleConfig] = {}
        for key, payload in _loads_object(str(row["roles_json"])).items():
            roles[Role(key)] = RoleConfig.model_validate(payload)
        return RunManifest(
            run_id=str(row["run_id"]),
            name=_optional_str(row["name"]),
            schema_version=str(row["schema_version"]),
            pipeline_version=str(row["pipeline_version"]),
            policy_version=str(row["policy_version"]),
            prompt_version=str(row["prompt_version"]),
            git_commit=str(row["git_commit"]),
            config_hash=str(row["config_hash"]),
            manifest_path=_optional_str(row["manifest_path"]),
            providers=[
                ProviderConfig.model_validate(payload)
                for payload in _loads_list(str(row["providers_json"]))
            ],
            roles=roles,
            execution_consent=str(row["execution_consent"]),
            vision_enabled=bool(row["vision_enabled"]),
            resolve_enabled=bool(row["resolve_enabled"]),
            allow_in_repo=bool(row["allow_in_repo"]),
            too_long_policy=str(row["too_long_policy"]),
            budget=Budget.model_validate(_loads_object(str(row["budget_json"]))),
            input_hashes={
                key: str(value)
                for key, value in _loads_object(str(row["input_hashes_json"])).items()
            },
            started_at=str(row["started_at"]),
            ended_at=_optional_str(row["ended_at"]),
        )

    def set_run_status(
        self,
        run_id: str,
        status: RunStatus,
        ended_at: str | None = None,
    ) -> None:
        """Update the run status and, when given, its end timestamp.

        Raises:
            KeyError: if the run does not exist.
        """
        with self.db.transaction() as conn:
            cursor = conn.execute(
                "UPDATE runs SET status = ?, ended_at = COALESCE(?, ended_at) WHERE run_id = ?",
                (status.value, ended_at, run_id),
            )
            if cursor.rowcount == 0:
                raise KeyError(f"unknown run: {run_id}")

    def set_too_long_policy(self, run_id: str, policy: str) -> None:
        """Record the effective too-long policy of a resumed run."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                "UPDATE runs SET too_long_policy = ? WHERE run_id = ?",
                (policy, run_id),
            )

    def set_execution_consent(self, run_id: str, consent: str) -> None:
        """Record the effective execution consent of a resumed run."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                "UPDATE runs SET execution_consent = ? WHERE run_id = ?",
                (consent, run_id),
            )

    def set_vision_enabled(self, run_id: str, enabled: bool) -> None:
        """Record the effective vision toggle of a resumed run."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                "UPDATE runs SET vision_enabled = ? WHERE run_id = ?",
                (int(enabled), run_id),
            )

    def set_resolve_enabled(self, run_id: str, enabled: bool) -> None:
        """Record the effective resource-resolution toggle of a resumed run."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                "UPDATE runs SET resolve_enabled = ? WHERE run_id = ?",
                (int(enabled), run_id),
            )

    # Papers ---------------------------------------------------------------

    def upsert_paper(self, record: PaperRecord) -> None:
        """Insert or replace the per-paper run record."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT INTO papers (
                    run_id, paper_id, title, status, failure_reason,
                    sections_not_assessed_json, started_at, ended_at, cost_usd,
                    validation_status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, paper_id) DO UPDATE SET
                    title = excluded.title,
                    status = excluded.status,
                    failure_reason = excluded.failure_reason,
                    sections_not_assessed_json = excluded.sections_not_assessed_json,
                    started_at = excluded.started_at,
                    ended_at = excluded.ended_at,
                    cost_usd = excluded.cost_usd,
                    validation_status = excluded.validation_status
                """,
                (
                    record.run_id,
                    record.paper_id,
                    record.title,
                    record.status.value,
                    record.failure_reason,
                    _dumps(record.sections_not_assessed),
                    record.started_at,
                    record.ended_at,
                    record.cost_usd,
                    record.validation_status,
                ),
            )

    def get_paper(self, run_id: str, paper_id: str) -> PaperRecord | None:
        """Read the per-paper run record, if present."""
        row = (
            self.db.connect()
            .execute(
                "SELECT * FROM papers WHERE run_id = ? AND paper_id = ?",
                (run_id, paper_id),
            )
            .fetchone()
        )
        if row is None:
            return None
        return PaperRecord(
            run_id=str(row["run_id"]),
            paper_id=str(row["paper_id"]),
            title=_optional_str(row["title"]),
            status=PaperStatus(str(row["status"])),
            failure_reason=_optional_str(row["failure_reason"]),
            sections_not_assessed=[
                str(item) for item in _loads_list(str(row["sections_not_assessed_json"]))
            ],
            started_at=str(row["started_at"]),
            ended_at=_optional_str(row["ended_at"]),
            cost_usd=None if row["cost_usd"] is None else float(row["cost_usd"]),
            validation_status=_optional_str(row["validation_status"]),
        )

    # Files ----------------------------------------------------------------

    def insert_file(self, run_id: str, paper_id: str, record: FileRecord) -> None:
        """Insert or replace one classified input file."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO files (
                    run_id, paper_id, path, name, sha256, material_type, label,
                    tier, visible, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    paper_id,
                    record.path,
                    record.name,
                    record.sha256,
                    record.material_type,
                    record.label,
                    record.tier.value,
                    int(record.visible),
                    record.reason,
                ),
            )

    def get_files(self, run_id: str, paper_id: str) -> list[FileRecord]:
        """Read every classified file of a paper, ordered by path."""
        rows = (
            self.db.connect()
            .execute(
                "SELECT * FROM files WHERE run_id = ? AND paper_id = ? ORDER BY path",
                (run_id, paper_id),
            )
            .fetchall()
        )
        return [
            FileRecord(
                path=str(row["path"]),
                name=str(row["name"]),
                sha256=str(row["sha256"]),
                material_type=_optional_str(row["material_type"]),
                label=str(row["label"]),
                tier=EvidenceTier(str(row["tier"])),
                visible=bool(row["visible"]),
                reason=_optional_str(row["reason"]),
            )
            for row in rows
        ]

    # Spans ----------------------------------------------------------------

    def insert_span(self, run_id: str, paper_id: str, span: Span) -> None:
        """Insert or replace one parsed span."""
        with self.db.transaction() as conn:
            self._insert_span(conn, run_id, paper_id, span)

    def insert_spans(self, run_id: str, paper_id: str, spans: list[Span]) -> None:
        """Insert or replace many spans in a single transaction."""
        with self.db.transaction() as conn:
            for span in spans:
                self._insert_span(conn, run_id, paper_id, span)

    def _insert_span(
        self,
        conn: sqlite3.Connection,
        run_id: str,
        paper_id: str,
        span: Span,
    ) -> None:
        """Write one span row on an existing connection."""
        _ = conn.execute(
            """
            INSERT OR REPLACE INTO spans (
                run_id, paper_id, span_id, file, kind, page, char_start,
                char_end, bbox_json, text, text_hash, section, table_id,
                figure_id, sheet, row, col, line_start, line_end, visible,
                instruction_like, image_hash, model_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                paper_id,
                span.span_id,
                span.file,
                span.kind.value,
                span.page,
                span.char_start,
                span.char_end,
                None if span.bbox is None else _dumps(list(span.bbox)),
                span.text,
                span.text_hash,
                span.section,
                span.table_id,
                span.figure_id,
                span.sheet,
                span.row,
                span.col,
                span.line_start,
                span.line_end,
                int(span.visible),
                int(span.instruction_like),
                span.image_hash,
                span.model_version,
            ),
        )

    def get_span(self, span_id: str, paper_id: str | None = None) -> Span | None:
        """Read one span by its stable ID, optionally scoped to a paper.

        Span IDs restart per paper, so callers that already know the paper
        must pass ``paper_id``. Without it the first paper in ID order wins.
        """
        query = "SELECT * FROM spans WHERE span_id = ?"
        parameters: list[object] = [span_id]
        if paper_id is not None:
            query += " AND paper_id = ?"
            parameters.append(paper_id)
        query += " ORDER BY paper_id LIMIT 1"
        row = self.db.connect().execute(query, tuple(parameters)).fetchone()
        if row is None:
            return None
        return _span_from_row(row)

    def get_spans(
        self,
        run_id: str,
        paper_id: str,
        visible_only: bool = True,
    ) -> list[Span]:
        """Read a paper's spans in deterministic numeric ID order."""
        query = "SELECT * FROM spans WHERE run_id = ? AND paper_id = ?"
        if visible_only:
            query += " AND visible = 1"
        query += " ORDER BY CAST(SUBSTR(span_id, 2) AS INTEGER), span_id"
        rows = self.db.connect().execute(query, (run_id, paper_id)).fetchall()
        return [_span_from_row(row) for row in rows]

    # Parse quality --------------------------------------------------------

    def insert_parse_quality(self, run_id: str, paper_id: str, page: PageQuality) -> None:
        """Insert or replace the parse quality of one file page."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO parse_quality (
                    run_id, paper_id, file, page, chars, tables, figures,
                    figures_with_caption, skipped_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    paper_id,
                    page.file,
                    page.page,
                    page.chars,
                    page.tables,
                    page.figures,
                    page.figures_with_caption,
                    page.skipped_reason,
                ),
            )

    def get_parse_quality(self, run_id: str, paper_id: str) -> list[PageQuality]:
        """Read the parse quality of a paper, ordered by file and page."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM parse_quality
                WHERE run_id = ? AND paper_id = ?
                ORDER BY file, page
                """,
                (run_id, paper_id),
            )
            .fetchall()
        )
        return [
            PageQuality(
                file=str(row["file"]),
                page=int(row["page"]),
                chars=int(row["chars"]),
                tables=int(row["tables"]),
                figures=int(row["figures"]),
                figures_with_caption=int(row["figures_with_caption"]),
                skipped_reason=_optional_str(row["skipped_reason"]),
            )
            for row in rows
        ]

    # Claims and evidence decisions ----------------------------------------

    def insert_claim(self, run_id: str, paper_id: str, claim: Claim) -> None:
        """Insert or replace one extracted claim."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO claims (
                    run_id, paper_id, claim_id, text, claim_type,
                    claim_type_source, type_dispute_json, is_main, is_central,
                    status, quantitative_json, locator_json, span_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    paper_id,
                    claim.id,
                    claim.text,
                    None if claim.claim_type is None else claim.claim_type.value,
                    None if claim.claim_type_source is None else claim.claim_type_source.value,
                    _dumps(claim.type_dispute.model_dump(mode="json"))
                    if claim.type_dispute is not None
                    else None,
                    int(claim.is_main),
                    int(claim.is_central),
                    claim.status.value,
                    _dumps(claim.quantitative.model_dump(mode="json"))
                    if claim.quantitative is not None
                    else None,
                    _dumps(locator_to_json(claim.locator)) if claim.locator is not None else None,
                    claim.span_id,
                ),
            )

    def get_claims(self, run_id: str, paper_id: str) -> list[Claim]:
        """Read a paper's claims in deterministic numeric ID order."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM claims
                WHERE run_id = ? AND paper_id = ?
                ORDER BY CAST(SUBSTR(claim_id, 2) AS INTEGER), claim_id
                """,
                (run_id, paper_id),
            )
            .fetchall()
        )
        return [_claim_from_row(row) for row in rows]

    def insert_claim_decision(
        self,
        run_id: str,
        paper_id: str,
        claim_id: str,
        candidate: EvidenceCandidate,
        updated_by: str,
    ) -> None:
        """Record one ranked evidence candidate considered for a claim."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO claim_decisions (
                    run_id, paper_id, claim_id, candidate_span_id, rank,
                    selected, reject_reason, review_call_id, updated_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    run_id,
                    paper_id,
                    claim_id,
                    candidate.span_id,
                    candidate.rank,
                    int(candidate.selected),
                    candidate.reject_reason,
                    updated_by,
                ),
            )

    # Verdicts -------------------------------------------------------------

    def insert_verdict(
        self,
        run_id: str,
        paper_id: str,
        claim_id: str,
        verdict: VerdictRecord,
    ) -> None:
        """Insert or replace the verdict of one claim."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO verdicts (
                    run_id, paper_id, claim_id, value, reason_code,
                    basis_code, basis_refs_json, evidence_confidence,
                    evidence_confidence_rationale, evidence_refs_json,
                    model_call_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    run_id,
                    paper_id,
                    claim_id,
                    verdict.value.value,
                    verdict.reason_code.value,
                    verdict.basis_code.value,
                    _dumps(verdict.basis_refs),
                    verdict.evidence_confidence.value,
                    verdict.evidence_confidence_rationale,
                    _dumps(
                        [reference.model_dump(mode="json") for reference in verdict.evidence_refs]
                    ),
                ),
            )

    def get_verdict(self, run_id: str, paper_id: str, claim_id: str) -> VerdictRecord | None:
        """Read the verdict of one claim, if present."""
        row = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM verdicts
                WHERE run_id = ? AND paper_id = ? AND claim_id = ?
                """,
                (run_id, paper_id, claim_id),
            )
            .fetchone()
        )
        if row is None:
            return None
        return _verdict_from_row(row)

    def get_verdicts(self, run_id: str, paper_id: str) -> dict[str, VerdictRecord]:
        """Read every verdict of a paper keyed by claim ID."""
        rows = (
            self.db.connect()
            .execute(
                "SELECT * FROM verdicts WHERE run_id = ? AND paper_id = ?",
                (run_id, paper_id),
            )
            .fetchall()
        )
        verdicts: dict[str, VerdictRecord] = {}
        for row in rows:
            verdicts[str(row["claim_id"])] = _verdict_from_row(row)
        return verdicts

    # Derived values -------------------------------------------------------

    def insert_derived_value(self, run_id: str, paper_id: str, value: DerivedValue) -> None:
        """Insert or replace an arithmetic value computed from stored spans."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO derived_values (
                    run_id, paper_id, derived_id, operation,
                    input_span_ids_json, unit, precision, computed_output
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    paper_id,
                    value.id,
                    value.operation,
                    _dumps(value.input_span_ids),
                    value.unit,
                    value.precision,
                    value.computed_output,
                ),
            )

    def get_derived_value(
        self,
        derived_id: str,
        paper_id: str | None = None,
    ) -> DerivedValue | None:
        """Read one derived value by ID, optionally scoped to a paper.

        Derived IDs restart per paper; without ``paper_id`` the first paper in
        ID order wins.
        """
        query = "SELECT * FROM derived_values WHERE derived_id = ?"
        parameters: list[object] = [derived_id]
        if paper_id is not None:
            query += " AND paper_id = ?"
            parameters.append(paper_id)
        query += " ORDER BY paper_id LIMIT 1"
        row = self.db.connect().execute(query, tuple(parameters)).fetchone()
        if row is None:
            return None
        return DerivedValue(
            id=str(row["derived_id"]),
            operation=str(row["operation"]),
            input_span_ids=[str(item) for item in _loads_list(str(row["input_span_ids_json"]))],
            unit=_optional_str(row["unit"]),
            precision=int(row["precision"]),
            computed_output=_optional_str(row["computed_output"]),
        )

    # Check results --------------------------------------------------------

    def insert_check_result(self, run_id: str, paper_id: str, check: CheckResult) -> None:
        """Insert or replace one deterministic check result."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO check_results (
                    run_id, paper_id, check_id, claim_id, template_id,
                    inputs_json, output, reported_value, locator_json, status,
                    basis_code, tier, source_kind, evidence_ref_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    paper_id,
                    check.check_id,
                    check.claim_id,
                    check.template_id,
                    _dumps(check.inputs),
                    check.output,
                    check.reported_value,
                    None if check.locator is None else _dumps(locator_to_json(check.locator)),
                    check.status.value,
                    check.basis_code.value,
                    check.tier.value,
                    check.source_kind.value,
                    None
                    if check.evidence_ref is None
                    else _dumps(check.evidence_ref.model_dump(mode="json")),
                ),
            )

    def get_check_results(self, run_id: str, paper_id: str) -> list[CheckResult]:
        """Read a paper's check results in deterministic check-ID order."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM check_results
                WHERE run_id = ? AND paper_id = ?
                ORDER BY CAST(SUBSTR(check_id, 2) AS INTEGER), check_id
                """,
                (run_id, paper_id),
            )
            .fetchall()
        )
        results: list[CheckResult] = []
        for row in rows:
            locator_json = _optional_str(row["locator_json"])
            evidence_json = _optional_str(row["evidence_ref_json"])
            results.append(
                CheckResult(
                    check_id=str(row["check_id"]),
                    claim_id=str(row["claim_id"]),
                    template_id=str(row["template_id"]),
                    inputs=_loads_object(str(row["inputs_json"])),
                    output=_optional_str(row["output"]),
                    reported_value=_optional_str(row["reported_value"]),
                    locator=None
                    if locator_json is None
                    else locator_from_json(_loads_object(locator_json)),
                    status=CheckStatus(str(row["status"])),
                    basis_code=BasisCode(str(row["basis_code"])),
                    tier=EvidenceTier(str(row["tier"])),
                    source_kind=SourceKind(str(row["source_kind"])),
                    evidence_ref=None
                    if evidence_json is None
                    else EvidenceRef.model_validate(_loads_object(evidence_json)),
                )
            )
        return results

    # Executions -----------------------------------------------------------

    def insert_execution(self, record: ExecutionRecord) -> None:
        """Insert or replace one bounded execution record.

        The execution ID is deterministic, so replaying the same execution
        rewrites one row instead of duplicating it.
        """
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO executions (
                    execution_id, run_id, paper_id, command, isolation_tier,
                    exit_code, duration_ms, input_hash, output_hash,
                    failure_class, output_summary
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.execution_id,
                    record.run_id,
                    record.paper_id,
                    record.command,
                    record.isolation_tier.value,
                    record.exit_code,
                    record.duration_ms,
                    record.input_hash,
                    record.output_hash,
                    record.failure_class,
                    record.output_summary,
                ),
            )

    def get_execution(self, execution_id: str) -> ExecutionRecord | None:
        """Return one stored execution by its deterministic ID."""
        row = (
            self.db.connect()
            .execute("SELECT * FROM executions WHERE execution_id = ?", (execution_id,))
            .fetchone()
        )
        return None if row is None else _execution_from_row(row)

    def get_executions(self, run_id: str, paper_id: str) -> list[ExecutionRecord]:
        """Read a paper's executions in deterministic ID order."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM executions
                WHERE run_id = ? AND paper_id = ?
                ORDER BY execution_id
                """,
                (run_id, paper_id),
            )
            .fetchall()
        )
        return [_execution_from_row(row) for row in rows]

    # Resource resolver ----------------------------------------------------

    def insert_fetch(self, record: FetchRecord) -> None:
        """Insert or replace one resource fetch attempt."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO fetches (
                    fetch_id, run_id, paper_id, identifier, url, doi,
                    resource_type, license, size_bytes, access_status,
                    http_status, sha256, failure_class, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.fetch_id,
                    record.run_id,
                    record.paper_id,
                    record.identifier,
                    record.url,
                    record.doi,
                    None if record.resource_type is None else record.resource_type.value,
                    record.license,
                    record.size_bytes,
                    None if record.access_status is None else record.access_status.value,
                    record.http_status,
                    record.sha256,
                    record.failure_class,
                    record.created_at,
                ),
            )

    def get_fetches(self, run_id: str, paper_id: str | None = None) -> list[FetchRecord]:
        """Read resource fetch attempts in insertion order."""
        query = "SELECT * FROM fetches WHERE run_id = ?"
        parameters: tuple[object, ...] = (run_id,)
        if paper_id is not None:
            query += " AND paper_id = ?"
            parameters = (run_id, paper_id)
        rows = self.db.connect().execute(query + " ORDER BY rowid", parameters).fetchall()
        records: list[FetchRecord] = []
        for row in rows:
            resource_type = _optional_str(row["resource_type"])
            access_status = _optional_str(row["access_status"])
            records.append(
                FetchRecord(
                    fetch_id=str(row["fetch_id"]),
                    run_id=str(row["run_id"]),
                    paper_id=str(row["paper_id"]),
                    identifier=str(row["identifier"]),
                    url=str(row["url"]),
                    doi=_optional_str(row["doi"]),
                    resource_type=None if resource_type is None else ResourceType(resource_type),
                    license=_optional_str(row["license"]),
                    size_bytes=_optional_int(row["size_bytes"]),
                    access_status=None if access_status is None else ResourceAccess(access_status),
                    http_status=_optional_int(row["http_status"]),
                    sha256=_optional_str(row["sha256"]),
                    failure_class=_optional_str(row["failure_class"]),
                    created_at=str(row["created_at"]),
                )
            )
        return records

    def insert_resource(self, run_id: str, card: ResourceCard, created_at: str) -> None:
        """Insert or replace one resource catalog card."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO resources (
                    run_id, paper_id, resource_id, card_json, sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    card.paper_id,
                    card.resource_id,
                    _dumps(card.model_dump(mode="json")),
                    card.sha256,
                    created_at,
                ),
            )

    def get_resources(self, run_id: str, paper_id: str) -> list[ResourceCard]:
        """Read a paper's resource cards in resource-ID order."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM resources
                WHERE run_id = ? AND paper_id = ?
                ORDER BY resource_id
                """,
                (run_id, paper_id),
            )
            .fetchall()
        )
        return [ResourceCard.model_validate(_loads_object(str(row["card_json"]))) for row in rows]

    def get_resource(
        self,
        run_id: str,
        paper_id: str,
        resource_id: str,
    ) -> ResourceCard | None:
        """Return one stored catalog card or ``None``."""
        row = (
            self.db.connect()
            .execute(
                """
                SELECT card_json FROM resources
                WHERE run_id = ? AND paper_id = ? AND resource_id = ?
                """,
                (run_id, paper_id, resource_id),
            )
            .fetchone()
        )
        if row is None:
            return None
        return ResourceCard.model_validate(_loads_object(str(row["card_json"])))

    def insert_model_call(self, call: LLMCall) -> None:
        """Insert or replace one normalized provider attempt."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO model_calls (
                    call_id, run_id, paper_id, role, provider_id,
                    configured_model, provider_model_version, prompt_hash,
                    prompt_tokens, cached_tokens, output_tokens,
                    reasoning_tokens, image_tokens, finish_reason,
                    error_class, latency_ms, retry_count, http_status,
                    cost_free_usd, cost_paid_usd, cache_hit, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    call.call_id,
                    call.run_id,
                    call.paper_id,
                    call.role.value,
                    call.provider_id,
                    call.configured_model,
                    call.provider_model_version,
                    call.prompt_hash,
                    call.prompt_tokens,
                    call.cached_tokens,
                    call.output_tokens,
                    call.reasoning_tokens,
                    call.image_tokens,
                    call.finish_reason,
                    call.error_class,
                    call.latency_ms,
                    call.retry_count,
                    call.http_status,
                    call.cost_free_usd,
                    call.cost_paid_usd,
                    int(call.cache_hit),
                    call.created_at,
                ),
            )

    def paper_cost_usd(self, run_id: str, paper_id: str) -> float | None:
        """Return the paper's paid-equivalent cost, or ``None`` when partial.

        A paper with no recorded calls is unknown (``None``). If any call has
        an unavailable paid cost the total is not presented as complete, even
        when the other calls are priced; the per-call rows keep the known
        values for the run log.
        """
        row = (
            self.db.connect()
            .execute(
                """
                SELECT
                    COUNT(*) AS calls,
                    SUM(CASE WHEN cost_paid_usd IS NULL THEN 1 ELSE 0 END) AS unknown,
                    SUM(cost_paid_usd) AS total
                FROM model_calls
                WHERE run_id = ? AND paper_id = ?
                """,
                (run_id, paper_id),
            )
            .fetchone()
        )
        if row is None or int(row["calls"]) == 0:
            return None
        if int(row["unknown"] or 0) > 0:
            return None
        total = row["total"]
        return None if total is None else float(total)

    def count_cache_hits(self, run_id: str) -> int:
        """Return the number of cache hits recorded for the run."""
        row = (
            self.db.connect()
            .execute(
                "SELECT COUNT(*) AS hits FROM model_calls WHERE run_id = ? AND cache_hit = 1",
                (run_id,),
            )
            .fetchone()
        )
        return 0 if row is None else int(row["hits"])

    # Quarantine -----------------------------------------------------------

    def insert_quarantine(self, record: QuarantineRecord) -> None:
        """Store quarantine metadata only; the body text is never accepted."""
        with self.db.transaction() as conn:
            _ = conn.execute(
                """
                INSERT OR REPLACE INTO quarantine (
                    quarantine_id, run_id, paper_id, file, page, span_id, record_json
                ) VALUES (?, NULL, ?, ?, ?, ?, ?)
                """,
                (
                    record.quarantine_id,
                    record.paper_id,
                    record.file,
                    record.page,
                    record.span_id,
                    _dumps(record.model_dump(mode="json")),
                ),
            )

    def is_quarantined(
        self,
        span_id: str | None = None,
        file: str | None = None,
        page: int | None = None,
        paper_id: str | None = None,
    ) -> bool:
        """Whether any quarantine row matches the locator, scoped to a paper.

        A bare ``file`` matches file-level rows only (``page`` and ``span_id``
        are null); with ``page`` it also accepts a row for that page. ``span_id``
        is an independent check. Quarantine IDs restart per paper, so pass
        ``paper_id`` when more than one paper is stored.
        """
        clauses: list[str] = []
        parameters: list[object] = []
        if span_id is not None:
            clauses.append("span_id = ?")
            parameters.append(span_id)
        if file is not None and page is not None:
            clauses.append("(file = ? AND (page = ? OR (page IS NULL AND span_id IS NULL)))")
            parameters.extend((file, page))
        elif file is not None:
            clauses.append("(file = ? AND page IS NULL AND span_id IS NULL)")
            parameters.append(file)
        elif page is not None:
            clauses.append("page = ?")
            parameters.append(page)
        if not clauses:
            return False
        query = f"SELECT 1 FROM quarantine WHERE ({' OR '.join(clauses)})"
        if paper_id is not None:
            query += " AND paper_id = ?"
            parameters.append(paper_id)
        query += " LIMIT 1"
        row = self.db.connect().execute(query, tuple(parameters)).fetchone()
        return row is not None

    # Manifest versions ----------------------------------------------------

    def insert_manifest_version(self, record: ManifestVersion) -> None:
        """Insert one immutable version, deactivating older active rows first."""
        with self.db.transaction() as conn:
            if record.active:
                _ = conn.execute(
                    """
                    UPDATE manifest_versions SET active = 0
                    WHERE run_id = ? AND paper_id = ? AND active = 1
                    """,
                    (record.run_id, record.paper_id),
                )
            _ = conn.execute(
                """
                INSERT INTO manifest_versions (
                    run_id, paper_id, version, hash, visible_json, held_json,
                    reason, actor, created_at, active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.run_id,
                    record.paper_id,
                    record.version,
                    record.hash,
                    _dumps(record.visible),
                    _dumps(record.held),
                    record.reason,
                    record.actor,
                    record.created_at,
                    1 if record.active else 0,
                ),
            )

    def get_manifest_version(
        self,
        run_id: str,
        paper_id: str,
        version: int,
    ) -> ManifestVersion | None:
        """Return one stored manifest version, if it exists."""
        row = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM manifest_versions
                WHERE run_id = ? AND paper_id = ? AND version = ?
                """,
                (run_id, paper_id, version),
            )
            .fetchone()
        )
        return None if row is None else _manifest_from_row(row)

    def get_active_manifest_version(self, run_id: str, paper_id: str) -> ManifestVersion | None:
        """Return the active manifest version of one paper, if any."""
        row = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM manifest_versions
                WHERE run_id = ? AND paper_id = ? AND active = 1
                ORDER BY version DESC LIMIT 1
                """,
                (run_id, paper_id),
            )
            .fetchone()
        )
        return None if row is None else _manifest_from_row(row)

    def list_active_manifest_versions(self, run_id: str) -> list[ManifestVersion]:
        """Return every paper's active manifest version in a run."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM manifest_versions
                WHERE run_id = ? AND active = 1
                ORDER BY paper_id, version
                """,
                (run_id,),
            )
            .fetchall()
        )
        return [_manifest_from_row(row) for row in rows]

    def list_manifest_versions(self, run_id: str, paper_id: str) -> list[ManifestVersion]:
        """Return every stored version of one paper, oldest first."""
        rows = (
            self.db.connect()
            .execute(
                """
                SELECT * FROM manifest_versions
                WHERE run_id = ? AND paper_id = ?
                ORDER BY version
                """,
                (run_id, paper_id),
            )
            .fetchall()
        )
        return [_manifest_from_row(row) for row in rows]

    def next_manifest_version(self, run_id: str, paper_id: str) -> int:
        """Return the next version number for one paper (1 when none exists)."""
        row = (
            self.db.connect()
            .execute(
                """
                SELECT COALESCE(MAX(version), 0) + 1 AS next_version
                FROM manifest_versions WHERE run_id = ? AND paper_id = ?
                """,
                (run_id, paper_id),
            )
            .fetchone()
        )
        return 1 if row is None else int(row["next_version"])

    # Events ---------------------------------------------------------------

    def get_event_record(self, run_id: str, kind: str) -> dict[str, Any] | None:
        """Return the latest stored payload of ``kind``, if any."""
        row = (
            self.db.connect()
            .execute(
                """
                SELECT record_json FROM events
                WHERE run_id = ? AND kind = ?
                ORDER BY seq DESC LIMIT 1
                """,
                (run_id, kind),
            )
            .fetchone()
        )
        if row is None:
            return None
        try:
            return _loads_object(str(row["record_json"]))
        except (TypeError, ValueError):
            return None

    def insert_event(self, run_id: str, kind: str, record: dict[str, Any]) -> None:
        """Append one ordered event to the run log."""
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM events WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            seq = 1 if row is None else int(row["next_seq"])
            _ = conn.execute(
                """
                INSERT INTO events (event_id, run_id, seq, kind, record_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (f"E{seq}", run_id, seq, kind, _dumps(record)),
            )

    # Policy ---------------------------------------------------------------

    def get_policy_version(self, run_id: str) -> str | None:
        """Read the policy version recorded for a run."""
        row = (
            self.db.connect()
            .execute("SELECT policy_version FROM runs WHERE run_id = ?", (run_id,))
            .fetchone()
        )
        if row is None:
            return None
        return str(row["policy_version"])


def _manifest_from_row(row: sqlite3.Row) -> ManifestVersion:
    """Rebuild one manifest-version row into its typed record."""
    return ManifestVersion(
        run_id=str(row["run_id"]),
        paper_id=str(row["paper_id"]),
        version=int(row["version"]),
        hash=str(row["hash"]),
        visible=cast(dict[str, list[str]], _loads_object(str(row["visible_json"]))),
        held=[cast(dict[str, Any], item) for item in _loads_list(str(row["held_json"]))],
        reason=_optional_str(row["reason"]),
        actor=_optional_str(row["actor"]),
        created_at=str(row["created_at"]),
        active=bool(row["active"]),
    )


def _span_from_row(row: sqlite3.Row) -> Span:
    """Rebuild a span model from its row."""
    return Span(
        span_id=str(row["span_id"]),
        file=str(row["file"]),
        kind=LocatorKind(str(row["kind"])),
        page=_optional_int(row["page"]),
        char_start=_optional_int(row["char_start"]),
        char_end=_optional_int(row["char_end"]),
        bbox=_load_bbox(row["bbox_json"]),
        text=str(row["text"]),
        text_hash=str(row["text_hash"]),
        section=_optional_str(row["section"]),
        table_id=_optional_str(row["table_id"]),
        figure_id=_optional_str(row["figure_id"]),
        sheet=_optional_str(row["sheet"]),
        row=_optional_int(row["row"]),
        col=_optional_int(row["col"]),
        line_start=_optional_int(row["line_start"]),
        line_end=_optional_int(row["line_end"]),
        visible=bool(row["visible"]),
        instruction_like=bool(row["instruction_like"]),
        image_hash=_optional_str(row["image_hash"]),
        model_version=_optional_str(row["model_version"]),
    )


def _claim_from_row(row: sqlite3.Row) -> Claim:
    """Rebuild a claim model from its row."""
    claim_type = _optional_str(row["claim_type"])
    claim_type_source = _optional_str(row["claim_type_source"])
    type_dispute_json = _optional_str(row["type_dispute_json"])
    quantitative_json = _optional_str(row["quantitative_json"])
    locator_json = _optional_str(row["locator_json"])
    return Claim(
        id=str(row["claim_id"]),
        text=str(row["text"]),
        claim_type=None if claim_type is None else ClaimType(claim_type),
        claim_type_source=None if claim_type_source is None else ClaimTypeSource(claim_type_source),
        type_dispute=None
        if type_dispute_json is None
        else TypeDispute.model_validate(_loads_object(type_dispute_json)),
        is_main=bool(row["is_main"]),
        is_central=bool(row["is_central"]),
        status=ClaimStatus(str(row["status"])),
        quantitative=None
        if quantitative_json is None
        else QuantitativeClaim.model_validate(_loads_object(quantitative_json)),
        locator=None if locator_json is None else locator_from_json(_loads_object(locator_json)),
        span_id=_optional_str(row["span_id"]),
    )


def _verdict_from_row(row: sqlite3.Row) -> VerdictRecord:
    """Rebuild a verdict model from its row."""
    return VerdictRecord(
        value=VerdictValue(str(row["value"])),
        reason_code=VerdictReason(str(row["reason_code"])),
        basis_code=BasisCode(str(row["basis_code"])),
        basis_refs=[str(item) for item in _loads_list(str(row["basis_refs_json"]))],
        evidence_confidence=Confidence(str(row["evidence_confidence"])),
        evidence_confidence_rationale=str(row["evidence_confidence_rationale"]),
        evidence_refs=[
            EvidenceRef.model_validate(payload)
            for payload in _loads_list(str(row["evidence_refs_json"]))
        ],
    )


def _execution_from_row(row: sqlite3.Row) -> ExecutionRecord:
    """Rebuild an execution record from its row."""
    return ExecutionRecord(
        execution_id=str(row["execution_id"]),
        run_id=str(row["run_id"]),
        paper_id=str(row["paper_id"]),
        command=str(row["command"]),
        isolation_tier=IsolationTier(str(row["isolation_tier"])),
        exit_code=_optional_int(row["exit_code"]),
        duration_ms=int(row["duration_ms"]),
        input_hash=str(row["input_hash"]),
        output_hash=_optional_str(row["output_hash"]),
        failure_class=_optional_str(row["failure_class"]),
        output_summary=str(row["output_summary"]),
    )
