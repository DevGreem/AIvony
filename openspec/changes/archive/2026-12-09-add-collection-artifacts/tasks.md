# Tasks

## 1. Summary model and derivation

- [x] 1.1 Add a `RunLog` Pydantic model and generate `schemas/run_log.schema.json`; verify the schema drift test fails when a field is added without regeneration.
  - Evidence: `src/aivony/types/run.py` (`RunLog`, `RunLogCall`, `RunLogPaper`, `RunLogTotals`); `schemas/run_log.schema.json`; `tests/test_schema.py::test_committed_run_log_schema_matches_generated_bytes` and `test_run_log_schema_check_detects_drift`.
- [x] 1.2 Implement `review/summary.py`: derive conflict, shared-data, and further-evidence assertions from dossiers, input hashes, and gaps; verify deterministic tests for each section, including the fewer-than-two-papers case.
  - Evidence: `src/aivony/review/summary.py`; `tests/test_collection.py::test_derive_conflicts_from_opposite_verdicts`, `test_derive_shared_data_from_equal_hashes`, `test_derive_further_evidence_from_missing_information_gaps`, `test_fewer_than_two_dossiers_is_not_assessed`.
- [x] 1.3 Add the optional summarizer request and deterministic fallback; verify a failed or missing summarizer publishes the fallback and records the reason.
  - Evidence: `src/aivony/review/summary.py` (`build_summary_request`, `SummaryBuild.metadata`); `src/aivony/service/preflight.py` (`summarizer_configured`); `tests/test_collection.py::test_service_uses_the_deterministic_fallback_when_the_summarizer_fails`, `test_service_publishes_a_not_assessed_summary_for_one_paper`.
- [x] 1.4 Add collection-summary validation rules for paper refs, locators, inference flags, and quarantine; verify good and bad summaries in `tests/test_linter.py` or a new collection test module.
  - Evidence: `src/aivony/validate/rules.py` (`CollectionSummaryResolver`, `validate_collection_summary`); `tests/test_collection.py::test_collection_validation_accepts_a_located_assertion`, `test_collection_validation_rejects_a_missing_locator`, `test_collection_validation_rejects_unknown_papers_and_quarantine`, `test_collection_validation_requires_an_inference_reason`.

## 2. Renderers

- [x] 2.1 Implement `render/index.py` with one row per paper, including failed and unreviewed papers, and unavailable cost; verify against a mixed complete/partial run.
  - Evidence: `src/aivony/render/index.py`; `tests/test_render.py::test_index_lists_failed_and_unreviewed_papers`; `tests/test_service.py::test_service_publishes_collection_artifacts_on_a_partial_run`.
- [x] 2.2 Implement `render/summary.py` for the three sections and their references; verify the Markdown mentions every paper and claim referenced in the record.
  - Evidence: `src/aivony/render/summary.py`; `tests/test_render.py::test_collection_summary_renders_assertions_and_fallback_metadata`, `test_collection_summary_marks_a_single_paper_run_as_not_assessed`.
- [x] 2.3 Implement `render/run_log.py` from SQLite; verify per-call, per-paper, and totals records against a mock run and that no key or prompt text appears.
  - Evidence: `src/aivony/render/run_log.py`; `tests/test_render.py::test_run_log_json_is_stable_and_carries_no_prompt_or_key`; `tests/test_end_to_end.py::test_mock_run_reproduces_expected_dossier`.

## 3. Service and CLI integration

- [x] 3.1 Publish the index, summary, and run log after the paper loop, including partial runs; verify a run with one failed paper still writes all three and keeps the existing exit code.
  - Evidence: `src/aivony/service/review_service.py` (`_publish_collection_artifacts`, `_publish_text`); `tests/test_service.py::test_service_publishes_collection_artifacts_on_a_partial_run`; `tests/test_collection.py::test_service_publishes_all_artifacts_when_every_paper_fails`.
- [x] 3.2 Extend `RunResult`/`PaperResult` and the CLI text and `--json` output with artifact paths; verify `aivony review --mock --json` names all three.
  - Evidence: `src/aivony/service/review_service.py` (`RunResult.artifacts`); `src/aivony/cli/main.py`; `tests/test_cli.py::test_review_json_publishes_dossiers`, `test_review_text_names_the_collection_artifacts`.
- [x] 3.3 Resolve the optional summarizer role without breaking mock or three-role real configurations; verify `doctor` and `review --mock` still pass with no summarizer role.
  - Evidence: `src/aivony/service/preflight.py` (`summarizer_configured`; `REQUIRED_ROLES` unchanged); `uv run aivony review examples/mini_paper --mock --out <tmp>` exits 0; existing `doctor --mock` and three-role preflight tests pass.

## 4. Fixtures and documentation

- [x] 4.1 Refresh `examples/expected_out/` with the mock index, summary, and run log; verify the offline end-to-end test compares all three.
  - Evidence: `examples/expected_out/{index.md,collection_summary.md,run_log.json}`; `tests/test_end_to_end.py::test_mock_run_reproduces_expected_dossier` (normalizes the time column; compares the stable run-log projection).
- [x] 4.2 Update `README.md` with the output tree and artifact descriptions; verify the documented mock command produces them.
  - Evidence: `README.md` "Output tree" and "Collection artifacts"; the functional mock run writes all three artifacts.
- [x] 4.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-collection-artifacts --strict`; verify all pass.
  - Evidence: `603 passed, 11 skipped`; `ruff` and `pyright` clean; OpenSpec change valid under `--strict`.

## Workflow follow-up

- Archive the change and sync the `collection-artifacts` and `cli` main specs.
