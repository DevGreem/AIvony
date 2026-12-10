# Tasks

## 1. Manifest versions and audit

- [x] 1.1 Add the `manifest_versions` table and repository methods for the active version, hash, visible IDs, held IDs, reason, actor, and timestamp; verify migration and round-trip.
  Evidence: `src/aivony/store/migrations.py` (`SCHEMA_VERSION = 4`, additive table and index), `src/aivony/store/repository.py` (`ManifestVersion`, `insert_manifest_version`, `get_active_manifest_version`, `list_active_manifest_versions`, `list_manifest_versions`, `next_manifest_version`). Tests: `tests/test_store.py::test_migration_adds_manifest_versions_to_a_v3_database` and `::test_manifest_versions_keep_one_active_and_preserve_old_rows`.
- [x] 1.2 Record the initial visible manifest as version 1 for new runs; verify the active version and hash match the current event.
  Evidence: `src/aivony/service/review_service.py` writes version 1 after `classify_pages` and `persist_visible` when no active version exists. Test: `tests/test_quarantine.py::test_initial_manifest_version_matches_the_visible_event`.

## 2. Release service

- [x] 2.1 Implement `service/release_held.py` with `--held`/`--span`, re-parse, re-classify, deny-override check, new version, and audit event; verify a held page, an unknown ID, and a prohibited label.
  Evidence: `src/aivony/service/release_held.py` (`ReleaseHeldService`, `ReleaseResult`), `src/aivony/classify/pages.py` (`released_pages`, `released_spans`, held span records). Tests: `tests/test_quarantine.py::test_release_held_page_creates_a_version_and_only_rereviews_that_paper`, `::test_release_held_span_adds_the_span_to_the_visible_manifest`, `::test_release_unknown_held_changes_nothing`, `::test_release_prohibited_source_is_refused`.
- [x] 2.2 Re-review only the affected paper with atomic dossier replacement and the prior hash; verify another paper is untouched and a failed re-review keeps the old dossier.
  Evidence: `review_service.rereview_for_release` reuses the re-parsed source and never publishes a failure; `release_held.py` backs up and restores the paper directory. Tests: `::test_release_held_page_creates_a_version_and_only_rereviews_that_paper` (paper-b dossier hash unchanged), `::test_failed_rereview_keeps_the_dossier_and_active_version`, `::test_validation_failure_keeps_the_dossier_and_exits_four`.
- [x] 2.3 Verify a refused release changes no manifest or dossier and records the reason.
  Evidence: `tests/test_quarantine.py::test_release_unknown_held_changes_nothing` and `::test_release_prohibited_source_is_refused` assert the dossier hash, the single manifest version, and the `release_refused` event detail.

## 3. Quarantine guard

- [x] 3.1 Populate `LLMRequest.quarantine_texts` from the run quarantine records for every pipeline request; verify a normal prompt passes and an injected quarantined body is rejected before the network call.
  Evidence: `review_service._quarantine_texts` and `_QuarantineArmedClient` wrap extractor, classifier, reviewer, and too-long calls. Tests: `tests/test_quarantine.py::test_guard_rejects_a_registered_quarantine_body_before_the_network` (zero network calls) and `::test_guard_allows_a_request_without_a_registered_body`.
- [x] 3.2 Verify the refusal record contains no body text and the three canaries still pass.
  Evidence: the guard test asserts the body is absent from the error and the call record; the existing canary suite (`tests/test_end_to_end.py::test_mock_run_canaries` and `::test_mock_run_reproduces_expected_dossier`) passes unchanged in the full suite.

## 4. CLI and output

- [x] 4.1 Add `aivony release-held` with text and `--json` output and the 0/2/3/4 exit mapping; verify success, unknown, prohibited, and re-review failure.
  Evidence: `src/aivony/cli/main.py` (`release_held_command`, `_release_payload`). Tests: `tests/test_quarantine.py::test_release_held_cli_text_and_json` (success and unknown), `::test_release_held_cli_maps_review_and_validation_exit_codes` (3/4), and the service tests for prohibited and re-review failure.
- [x] 4.2 Add the release event to the debug log and the index/dossier metadata; verify the old and new manifest hashes are visible.
  Evidence: `release_held.py` writes `release_requested`, `release_refused`, `release_completed`, and `release_failed` to the append-only events and to `debug.jsonl` with `--debug`; the re-review dossier metadata carries the old/new hashes and version. Collection artifacts (`index.md`, `collection_summary.md`, `run_log.json`) are regenerated after success when possible; the release event is not rendered into the index because the index renderer is outside this change's ownership.

## 5. Documentation and verification

- [x] 5.1 Update `README.md` to remove the “guard is not armed” limitation and document the release command; verify the documented example.
  Evidence: `README.md` “Quarantine and held releases” documents the release command, manifest versions, deny overrides, exit codes, and the armed in-memory guard; the limitation bullet was removed.
- [x] 5.2 Add tests for release, deny-overrides, manifest immutability, guard rejection, and concurrency; verify the offline suite.
  Evidence: `tests/test_quarantine.py` (17 test items), `tests/test_classify.py` (held span, release overrides, prohibited override), `tests/test_store.py` (version round-trip and v3→v4 migration); `uv run pytest -q` reports 657 passed, 11 skipped.
- [x] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-quarantine-controls --strict`; verify all pass.
  Evidence: `uv run pytest -q` → 657 passed, 11 skipped; `uv run ruff check .` → all checks passed; `uv run pyright` → 0 errors; `uv run openspec validate add-quarantine-controls --strict` → change is valid.

## Workflow follow-up

- Archive the change and sync the `quarantine-controls`, `cli`, and `model-gateway` main specs.
