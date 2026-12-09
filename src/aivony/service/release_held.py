"""Release one held page or span after an explicit, auditable decision.

The release re-parses the paper from the input root recorded by the run,
re-classifies it with the release override, refuses any label the deny
overrides still prohibit, writes a new immutable manifest version, and
re-reviews only the affected paper. A failed re-review leaves the active
manifest and the published dossier untouched.
"""

from __future__ import annotations

import getpass
import hashlib
import os
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from aivony.classify import HeldRecord, PageManifests, classify_pages
from aivony.ingest import FileManifest, PaperFolder, ingest_files
from aivony.llm import LLMClient
from aivony.parse import ParsedDocument, parse_folder
from aivony.store import (
    LOCK_FILENAME,
    RUN_DB_FILENAME,
    STAGING_DIRNAME,
    Database,
    LockError,
    ManifestVersion,
    Repository,
    RunPaths,
    acquire_lock,
    release_lock,
)
from aivony.types import AppConfig, RunManifest

from .debug_log import DebugLog
from .errors import PreflightError
from .review_service import CallRecorder, ReviewService

_DECISION_RELEASED = "released"
_DECISION_REFUSED = "refused"
_DECISION_FAILED = "failed"
_VALIDATION_FAILED_DETAIL = "validation_failed"

_EXIT_OK = 0
_EXIT_RUN_ERROR = 2
_EXIT_REVIEW_FAILED = 3
_EXIT_VALIDATION_FAILED = 4


@dataclass(frozen=True, slots=True)
class ReleaseResult:
    """The outcome of one release attempt and its exit code."""

    run_id: str
    out_dir: str
    paper_id: str | None
    held_id: str | None
    span_id: str | None
    decision: str
    old_manifest_hash: str | None
    new_manifest_hash: str | None
    version: int | None
    prior_dossier_hash: str | None
    dossier_paths: dict[str, str] = field(default_factory=dict[str, str])
    artifacts: dict[str, str] = field(default_factory=dict[str, str])
    reason: str | None = None
    exit_code: int = _EXIT_OK


class ReleaseHeldService:
    """Release a held record, re-review one paper, and record the audit trail."""

    def __init__(
        self,
        config: AppConfig,
        *,
        llm: LLMClient | None = None,
        mock: bool | None = None,
        debug: bool = False,
    ) -> None:
        self._config: AppConfig = config
        self._llm: LLMClient | None = llm
        self._mock_override: bool | None = mock
        self._debug: bool = debug

    def release(
        self,
        run: str | Path,
        *,
        held: str | None = None,
        span: str | None = None,
        actor: str | None = None,
        reason: str | None = None,
    ) -> ReleaseResult:
        """Release ``held`` or ``span``; never mutate on refusal or failure."""
        if (held is None) == (span is None):
            raise PreflightError(
                "release-held needs exactly one held record or span",
                cause="pass --held <id> or --span <id>, not both and not neither",
                fix="run 'aivony plan FOLDER' or inspect the run events to find the held ID",
            )
        out_dir = self._resolve_run_dir(run)
        paths = self._open_run(out_dir)
        debug_log: DebugLog | None = None
        database: Database | None = None
        try:
            database = Database(paths.run_db)
            try:
                database.migrate()
            except sqlite3.DatabaseError as error:
                raise PreflightError(
                    f"cannot open the run database at {paths.run_db}",
                    cause=f"the file is not a valid SQLite run database ({type(error).__name__})",
                    fix="pass the run directory created by aivony",
                ) from None
            repository = Repository(database)
            debug_log = DebugLog(paths.out_dir / "debug.jsonl") if self._debug else None
            return self._release(
                repository,
                paths,
                debug_log,
                held=held,
                span=span,
                actor=actor,
                reason=reason,
            )
        finally:
            if database is not None:
                database.close()
            release_lock(paths.lock_path)
            if debug_log is not None:
                debug_log.close()

    def _release(
        self,
        repository: Repository,
        paths: RunPaths,
        debug_log: DebugLog | None,
        *,
        held: str | None,
        span: str | None,
        actor: str | None,
        reason: str | None,
    ) -> ReleaseResult:
        """Run the release against an opened, locked run."""
        run_id = paths.run_id
        started = repository.get_event_record(run_id, "run_started")
        input_root = None if started is None else started.get("input_root")
        if not isinstance(input_root, str) or not input_root.strip():
            raise PreflightError(
                "the run does not record its input folder",
                cause="the run was created before input roots were recorded, or is incomplete",
                fix="start a new review of the same collection and release from that run",
            )
        mock = self._mock_override
        if mock is None:
            mock = bool(started is not None and started.get("mock"))
        checks_enabled = bool(started is None or started.get("checks_enabled", True))
        actor_name = actor or _default_actor()
        run_manifest = repository.get_run(run_id)
        if run_manifest is None:
            raise PreflightError(
                f"run database at {paths.run_db} does not contain run {run_id!r}",
                cause="the database belongs to a different run or is incomplete",
                fix="pass the run directory that owns this database",
            )

        versions = repository.list_active_manifest_versions(run_id)
        if not versions:
            raise PreflightError(
                "the run has no manifest versions",
                cause="legacy runs did not store a manifest version and cannot be released",
                fix="review the collection again with this version of aivony",
            )
        match = _find_held(versions, held_id=held, span_id=span)
        if not match:
            event = _base_event(None, held, span, actor_name, reason, None, None, None)
            event["decision"] = _DECISION_REFUSED
            event["detail"] = "unknown_held"
            repository.insert_event(run_id, "release_requested", event)
            repository.insert_event(run_id, "release_refused", event)
            _log_release(debug_log, None, event)
            return ReleaseResult(
                run_id=run_id,
                out_dir=str(paths.out_dir),
                paper_id=None,
                held_id=held,
                span_id=span,
                decision=_DECISION_REFUSED,
                old_manifest_hash=None,
                new_manifest_hash=None,
                version=None,
                prior_dossier_hash=None,
                reason="unknown_held",
                exit_code=_EXIT_RUN_ERROR,
            )
        if len(match) > 1:
            raise PreflightError(
                f"held ID {(held or span)!r} is ambiguous across papers",
                cause=(
                    "held and span IDs restart in every paper, and several active "
                    "manifest versions contain this ID"
                ),
                fix="release the paper in its own run or use an ID that is unique in the run",
            )

        old = match[0]
        held_record = _held_record(old, held_id=held, span_id=span)
        # A held record that names a span is released as a span even when the
        # caller addressed it by its held ID; releasing the page would expose
        # content the initial classification kept out.
        if span is None:
            span = _str_field(held_record, "span_id")
        event = _base_event(
            old.paper_id,
            held,
            span,
            actor_name,
            reason,
            old.hash,
            None,
            None,
        )
        repository.insert_event(run_id, "release_requested", event)
        if debug_log is not None:
            debug_log.write("release_requested", old.paper_id, event)

        try:
            manifest_path = (
                None if run_manifest.manifest_path is None else Path(run_manifest.manifest_path)
            )
            ingested = ingest_files(Path(input_root), manifest_path)
            paper = _find_paper(ingested, old.paper_id)
            if paper is None:
                return self._refuse(
                    repository,
                    paths,
                    debug_log,
                    event,
                    "source_missing",
                    "the input root no longer contains the paper",
                )
            parsed = parse_folder(paper.files, paper.paper_id, paper.path)
        except (OSError, ValueError) as error:
            return self._refuse(
                repository,
                paths,
                debug_log,
                event,
                "source_unreadable",
                f"the source cannot be re-parsed ({type(error).__name__})",
            )

        released_pages: frozenset[tuple[str, int]] = frozenset()
        released_spans: frozenset[str] = frozenset()
        if span is not None:
            if not any(item.span_id == span for item in parsed.spans):
                return self._refuse(
                    repository,
                    paths,
                    debug_log,
                    event,
                    "source_changed",
                    "the span is not present in the re-parsed source",
                )
            released_spans = frozenset({span})
        else:
            file = _str_field(held_record, "file")
            page = _int_field(held_record, "page")
            if file is None or page is None:
                return self._refuse(
                    repository,
                    paths,
                    debug_log,
                    event,
                    "unknown_held",
                    "the held record does not name a page or span",
                )
            released_pages = frozenset({(file, page)})

        manifests = classify_pages(
            parsed,
            released_pages=released_pages,
            released_spans=released_spans,
        )
        event["new_manifest_hash"] = manifests.visible_hash
        prohibited = _prohibited_label(manifests, held_record, span)
        if prohibited is not None:
            return self._refuse(
                repository,
                paths,
                debug_log,
                event,
                f"prohibited:{prohibited}",
                "the deny override still prohibits this material",
            )
        if not _is_visible(manifests, held_record, span):
            return self._refuse(
                repository,
                paths,
                debug_log,
                event,
                "release_not_visible",
                "the re-classification did not make the record visible",
            )

        version = repository.next_manifest_version(run_id, old.paper_id)
        event["version"] = version
        dossier_path = paths.out_dir / old.paper_id
        prior_hash = _dossier_hash(dossier_path / "dossier.json")
        event["dossier_hash"] = prior_hash
        backup = self._backup_dossier(paths, old.paper_id)

        recorder = CallRecorder(repository, run_id, debug_log)
        service = ReviewService(
            self._config,
            mock=mock,
            llm=self._llm,
            debug=self._debug,
            too_long_policy=run_manifest.too_long_policy,
        )
        try:
            result, error, _record = service.rereview_for_release(
                repository,
                paths,
                run_manifest,
                paper,
                ingested.warnings,
                parsed,
                manifests,
                recorder,
                checks_enabled=checks_enabled,
                metadata_extra={
                    "release": {
                        "held_id": held,
                        "span_id": span,
                        "actor": actor_name,
                        "reason": reason,
                        "old_manifest_hash": old.hash,
                        "new_manifest_hash": manifests.visible_hash,
                        "version": version,
                        "prior_dossier_hash": prior_hash,
                    }
                },
                debug_log=debug_log,
            )
        except Exception as error:  # noqa: BLE001 - a release failure must stay local
            self._restore_dossier(paths, old.paper_id, backup)
            event["decision"] = _DECISION_FAILED
            event["detail"] = _failure_detail(error)
            event["timestamp"] = _now()
            repository.insert_event(run_id, "release_failed", event)
            _log_release(debug_log, old.paper_id, event)
            return ReleaseResult(
                run_id=run_id,
                out_dir=str(paths.out_dir),
                paper_id=old.paper_id,
                held_id=held,
                span_id=span,
                decision=_DECISION_FAILED,
                old_manifest_hash=old.hash,
                new_manifest_hash=manifests.visible_hash,
                version=None,
                prior_dossier_hash=prior_hash,
                reason=_failure_detail(error),
                exit_code=_EXIT_REVIEW_FAILED,
            )

        if result.validation_status != "ok":
            self._restore_dossier(paths, old.paper_id, backup)
            event["decision"] = _DECISION_FAILED
            event["detail"] = (
                result.validation_status
                if result.validation_status == _VALIDATION_FAILED_DETAIL
                else (error or result.validation_status)
            )
            event["timestamp"] = _now()
            repository.insert_event(run_id, "release_failed", event)
            _log_release(debug_log, old.paper_id, event)
            exit_code = (
                _EXIT_VALIDATION_FAILED
                if result.validation_status == "validation_failed"
                else _EXIT_REVIEW_FAILED
            )
            return ReleaseResult(
                run_id=run_id,
                out_dir=str(paths.out_dir),
                paper_id=old.paper_id,
                held_id=held,
                span_id=span,
                decision=_DECISION_FAILED,
                old_manifest_hash=old.hash,
                new_manifest_hash=manifests.visible_hash,
                version=None,
                prior_dossier_hash=prior_hash,
                reason=result.validation_status if error is None else error,
                exit_code=exit_code,
            )

        try:
            repository.insert_manifest_version(
                ManifestVersion(
                    run_id=run_id,
                    paper_id=old.paper_id,
                    version=version,
                    hash=manifests.visible_hash,
                    visible=_release_visible_ids(parsed, manifests),
                    held=[_held_to_dict(item) for item in manifests.held],
                    reason=reason or "release",
                    actor=actor_name,
                    created_at=_now(),
                    active=True,
                )
            )
        except BaseException:
            self._restore_dossier(paths, old.paper_id, backup)
            raise
        self._discard_backup(paths, old.paper_id)
        artifacts = self._regenerate_artifacts(
            service,
            repository,
            paths,
            run_manifest,
            ingested,
            recorder,
        )
        event["decision"] = _DECISION_RELEASED
        event["detail"] = None
        event["artifacts"] = sorted(artifacts)
        event["timestamp"] = _now()
        repository.insert_event(run_id, "release_completed", event)
        _log_release(debug_log, old.paper_id, event)

        return ReleaseResult(
            run_id=run_id,
            out_dir=str(paths.out_dir),
            paper_id=old.paper_id,
            held_id=held,
            span_id=span,
            decision=_DECISION_RELEASED,
            old_manifest_hash=old.hash,
            new_manifest_hash=manifests.visible_hash,
            version=version,
            prior_dossier_hash=prior_hash,
            dossier_paths={
                "json": str(dossier_path / "dossier.json"),
                "markdown": str(dossier_path / "dossier.md"),
            },
            artifacts=artifacts,
            exit_code=_EXIT_OK,
        )

    def _refuse(
        self,
        repository: Repository,
        paths: RunPaths,
        debug_log: DebugLog | None,
        event: dict[str, Any],
        detail: str,
        reason: str,
    ) -> ReleaseResult:
        """Record a refused release and return its result without mutation."""
        event["decision"] = _DECISION_REFUSED
        event["detail"] = detail
        event["timestamp"] = _now()
        repository.insert_event(paths.run_id, "release_refused", event)
        _log_release(debug_log, _event_paper(event), event)
        return ReleaseResult(
            run_id=paths.run_id,
            out_dir=str(paths.out_dir),
            paper_id=_event_paper(event),
            held_id=_event_str(event, "held_id"),
            span_id=_event_str(event, "span_id"),
            decision=_DECISION_REFUSED,
            old_manifest_hash=_event_str(event, "old_manifest_hash"),
            new_manifest_hash=_event_str(event, "new_manifest_hash"),
            version=None,
            prior_dossier_hash=None,
            reason=reason,
            exit_code=_EXIT_RUN_ERROR,
        )

    def _backup_dossier(self, paths: RunPaths, paper_id: str) -> Path | None:
        """Copy the published paper directory before a re-review can replace it."""
        source = paths.out_dir / paper_id
        if not source.is_dir():
            return None
        backup = paths.staging_dir / f".release-previous-{paper_id}"
        if backup.exists():
            shutil.rmtree(backup)
        _ = shutil.copytree(source, backup)
        return backup

    def _restore_dossier(self, paths: RunPaths, paper_id: str, backup: Path | None) -> None:
        """Restore the prior dossier directory after a failed re-review."""
        if backup is None or not backup.is_dir():
            return
        target = paths.out_dir / paper_id
        if target.exists():
            shutil.rmtree(target)
        os.replace(backup, target)

    def _discard_backup(self, paths: RunPaths, paper_id: str) -> None:
        """Remove a successful release's dossier backup."""
        backup = paths.staging_dir / f".release-previous-{paper_id}"
        shutil.rmtree(backup, ignore_errors=True)

    def _regenerate_artifacts(
        self,
        service: ReviewService,
        repository: Repository,
        paths: RunPaths,
        manifest: RunManifest,
        ingested: FileManifest,
        recorder: CallRecorder,
    ) -> dict[str, str]:
        """Best-effort regeneration of the collection artifacts after a release."""
        errors: list[str] = []
        try:
            return service.publish_release_artifacts(
                repository,
                paths,
                manifest,
                ingested,
                None,
                errors,
                recorder,
            )
        except Exception:  # noqa: BLE001 - the release itself already succeeded
            return {}

    def _resolve_run_dir(self, run: str | Path) -> Path:
        """Accept a run directory or a run ID under the configured output root."""
        candidate = Path(run).expanduser()
        if candidate.is_dir():
            return candidate.resolve()
        out_root = self._config.out_root or os.environ.get("AIVONY_OUT")
        if not out_root:
            data_root = self._config.data_root or os.environ.get("AIVONY_DATA_ROOT") or "~/.aivony"
            out_root = str(Path(data_root).expanduser() / "out")
        candidate = Path(out_root).expanduser() / str(run)
        if candidate.is_dir():
            return candidate.resolve()
        raise PreflightError(
            f"run directory not found: {run}",
            cause="--run accepts a run directory or a run ID under the output root",
            fix="pass the directory printed as 'output:' by 'aivony review'",
        )

    def _open_run(self, out_dir: Path) -> RunPaths:
        """Open an existing run, validate its database, and take the run lock."""
        run_id = out_dir.name
        data_root = (
            Path(self._config.data_root or os.environ.get("AIVONY_DATA_ROOT") or "~/.aivony")
            .expanduser()
            .resolve()
        )
        data_dir = data_root / "runs" / run_id
        run_db = data_dir / RUN_DB_FILENAME
        if not run_db.is_file():
            raise PreflightError(
                f"no run database for {run_id!r} at {run_db}",
                cause="the run ID is not present under the configured data root",
                fix="check --run and AIVONY_DATA_ROOT, or review the collection again",
            )
        lock_path = out_dir / LOCK_FILENAME
        try:
            acquire_lock(lock_path)
        except LockError:
            raise PreflightError(
                f"run directory is already locked: {out_dir}",
                cause="another writer (a run, resume, or release) owns this run",
                fix="wait for the other process to finish and try the release again",
            ) from None
        staging_dir = out_dir / STAGING_DIRNAME
        try:
            staging_dir.mkdir(parents=True, exist_ok=True)
        except BaseException:
            release_lock(lock_path)
            raise
        return RunPaths(
            run_id=run_id,
            data_dir=data_dir,
            run_db=run_db,
            out_dir=out_dir,
            staging_dir=staging_dir,
            lock_path=lock_path,
        )


def _find_held(
    versions: list[ManifestVersion],
    *,
    held_id: str | None,
    span_id: str | None,
) -> list[ManifestVersion]:
    """Return every active version that owns the requested held record."""
    matches: list[ManifestVersion] = []
    for version in versions:
        for record in version.held:
            if held_id is not None and record.get("held_id") == held_id:
                matches.append(version)
                break
            if span_id is not None and record.get("span_id") == span_id:
                matches.append(version)
                break
    return matches


def _held_record(
    version: ManifestVersion,
    *,
    held_id: str | None,
    span_id: str | None,
) -> dict[str, Any]:
    """Return the held record inside ``version`` matching the request."""
    for record in version.held:
        if held_id is not None and record.get("held_id") == held_id:
            return record
        if span_id is not None and record.get("span_id") == span_id:
            return record
    raise AssertionError("held record disappeared from its version")


def _prohibited_label(
    manifests: PageManifests,
    held_record: dict[str, Any],
    span_id: str | None,
) -> str | None:
    """Return the label of a matching quarantine record, if any."""
    for record in manifests.quarantine:
        if span_id is not None:
            if record.span_id == span_id:
                return record.label
            continue
        if (
            record.span_id is None
            and record.page is not None
            and record.file == held_record.get("file")
            and record.page == held_record.get("page")
        ):
            return record.label
    return None


def _is_visible(
    manifests: PageManifests,
    held_record: dict[str, Any],
    span_id: str | None,
) -> bool:
    """Whether the released record is part of the new visible manifest."""
    if span_id is not None:
        return any(span.span_id == span_id for span in manifests.visible_spans)
    return (held_record.get("file"), held_record.get("page")) in manifests.visible_pages


def _release_visible_ids(
    parsed: ParsedDocument,
    manifests: PageManifests,
) -> dict[str, list[str]]:
    """Build the visible-ID payload stored with a released manifest version."""
    files = sorted(record.path for record in parsed.files if record.visible)
    pages = [f"{file}:{page}" for file, page in manifests.visible_pages]
    spans = sorted(span.span_id for span in manifests.visible_spans)
    return {"files": files, "pages": pages, "spans": spans}


def _held_to_dict(record: HeldRecord) -> dict[str, Any]:
    """Serialize one held record without importing its concrete class."""
    return {
        "held_id": record.held_id,
        "paper_id": record.paper_id,
        "file": record.file,
        "page": record.page,
        "reason": record.reason,
        "redacted_header": record.redacted_header,
        "span_id": record.span_id,
    }


def _find_paper(ingested: FileManifest, paper_id: str) -> PaperFolder | None:
    """Return the ingested paper with ``paper_id``, if the root still has it."""
    for paper in ingested.papers:
        if paper.paper_id == paper_id:
            return paper
    return None


def _dossier_hash(path: Path) -> str | None:
    """Return the sha256 of the published dossier JSON, or ``None``."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _base_event(
    paper_id: str | None,
    held_id: str | None,
    span_id: str | None,
    actor: str,
    reason: str | None,
    old_hash: str | None,
    new_hash: str | None,
    version: int | None,
) -> dict[str, Any]:
    """Build the append-only release event payload without body text."""
    return {
        "paper_id": paper_id,
        "held_id": held_id,
        "span_id": span_id,
        "actor": actor,
        "reason": reason,
        "old_manifest_hash": old_hash,
        "new_manifest_hash": new_hash,
        "version": version,
        "timestamp": _now(),
    }


def _default_actor() -> str:
    """Return the OS user as the default release actor."""
    try:
        return getpass.getuser()
    except OSError:
        return "unknown"


def _failure_detail(error: BaseException) -> str:
    """Return a stable, body-free failure detail."""
    failure_class = getattr(error, "failure_class", None)
    if isinstance(failure_class, str) and failure_class:
        return failure_class
    return type(error).__name__


def _log_release(debug_log: DebugLog | None, paper_id: str | None, event: dict[str, Any]) -> None:
    """Write the release event to the optional debug log."""
    if debug_log is not None:
        debug_log.write(f"release_{event.get('decision', 'unknown')}", paper_id, event)


def _event_paper(event: dict[str, Any]) -> str | None:
    """Read a paper ID from an event payload."""
    value = event.get("paper_id")
    return value if isinstance(value, str) else None


def _event_str(event: dict[str, Any], key: str) -> str | None:
    """Read a string field from an event payload."""
    value = event.get(key)
    return value if isinstance(value, str) else None


def _str_field(record: dict[str, Any], key: str) -> str | None:
    """Read a string field from a held record."""
    value = cast(object, record.get(key))
    return value if isinstance(value, str) else None


def _int_field(record: dict[str, Any], key: str) -> int | None:
    """Read an integer field from a held record."""
    value = cast(object, record.get(key))
    return value if isinstance(value, int) else None


def _now() -> str:
    """Return the current UTC timestamp in ISO-8601 form."""
    return datetime.now(UTC).isoformat()


__all__ = ["ReleaseHeldService", "ReleaseResult"]
