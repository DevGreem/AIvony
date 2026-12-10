# Tasks

## 1. Artifact schema and builder

- [x] 1.1 Add `src/aivony/types/execution.py` with
  `EXECUTION_ARTIFACT_SCHEMA_VERSION = "execution-artifact-v1"`,
  `MAX_EXECUTION_ENTRIES` (100), `MAX_OUTPUT_LINES` (20),
  `MAX_OUTPUT_CHARS` (4,000), `MAX_CODE_CHARS` (20,000), and the
  `ExecutionEntry`/`ExecutionArtifact` Pydantic models from the contract.
  Export them from `src/aivony/types/__init__.py`.
- [x] 1.2 Add `src/aivony/service/executions.py` with
  `build_execution_artifact(...)` and `execution_artifact_json(...)`: map each
  `ExecutionRecord` to its `run_code` audit entry, resolve the paper-relative
  `file` safely under `paper_dir`, clip output to 20 lines/4,000 characters,
  clip code to 20,000 characters, set the truncation flags, and return `None`
  when there are no executions.
- [x] 1.3 Add tests in `tests/test_execution_artifact.py` for a normal
  artifact, the exact JSON schema, the output line/char clip, the code cap, a
  missing or unsafe code file, an empty execution list, and an audit entry
  without a file path (command fallback).
- [x] 1.4 Verify with `uv run pytest -q tests/test_execution_artifact.py`.

## 2. Service publication and history

- [x] 2.1 Extend `_publish` in `src/aivony/service/review_service.py` with an
  optional `ExecutionArtifact`; add `executions.json` to the same staged
  `publish_dossier` set and return `dossier_paths["executions"]` only when the
  file exists.
- [x] 2.2 Build the artifact from the `InspectorOutcome` after the inspector
  runs and pass it to the success and post-inspection failure `_publish` calls.
  Do not build it for papers with no executions. Do not change the dossier,
  policy, exit code, or store schema.
- [x] 2.3 Add `executions.json` to `DefaultRunHistory._dossier_paths`; keep old
  runs without it loadable. Add the same optional path to
  `_stored_paper_result`.
- [x] 2.4 Add tests in `tests/test_history.py` (artifact discovered, legacy run
  unaffected) and `tests/test_service.py` (a paper with a deterministic fake
  inspector publishes `executions.json` and the path; a paper without
  executions publishes none).
- [x] 2.5 Verify with
  `uv run pytest -q tests/test_execution_artifact.py tests/test_history.py tests/test_service.py`.

## 3. UI view models

- [x] 3.1 Add `ExecutionEntryView` and `ExecutionsView` to
  `src/aivony/ui/state.py`; add `PaperView.executions`.
- [x] 3.2 Add `build_executions_view(artifact: Artifact) -> ExecutionsView`:
  parse the JSON with the standard library, require
  `schema_version == "execution-artifact-v1"`, map every field, set `name`
  (`file` -> `command` -> `execution_id`), `language` (`.py` -> python,
  `.r`/`.R` -> r, else text), `result_text`, and clip output to 20 lines again.
  Missing, malformed, unsupported, or oversized artifacts become an unavailable
  view with a note; never raise.
- [x] 3.3 Populate `PaperView.executions` from
  `dossier_paths["executions"]` through `_dossier_artifact`/`read_artifact`.
- [x] 3.4 Add tests in `tests/test_ui_state.py` for a valid artifact, an empty
  entry list, missing, malformed, unsupported schema, name fallback, language,
  output clipping, and code truncation. Verify with
  `uv run pytest -q tests/test_ui_state.py tests/test_ui_imports.py`.

## 4. UI screens

- [x] 4.1 Add `_open_executions_dialog(paper)` to
  `src/aivony/ui/screens.py`: modal dialog with title, unavailable/empty states,
  one collapsed `ui.expansion` per entry labelled `<name> — <result_text>`,
  expanded code in `ui.code`, `Output (up to 20 lines)` in `ui.code` when
  non-empty, truncation notes, and a `Close` button. Use markers
  `ui-execution-results-button`, `ui-executions-dialog`, `ui-execution-entry`,
  `ui-execution-code`, and `ui-execution-output`.
- [x] 4.2 Render the button on every paper card (run page) and in the
  **Data and code check** card (dossier page). Keep the existing dossier, JSON,
  checks, and validation cards unchanged.
- [x] 4.3 Add page tests in `tests/test_ui_pages.py` for the button, collapsed
  name/result, expanded code/output, 20-line clipping, HTML/script escaping, and
  the unavailable/empty states.
- [x] 4.4 Verify with `uv run pytest -q tests/test_ui_pages.py`.

## 5. Documentation

- [x] 5.1 Update the output tree and the code-execution/UI sections of
  `README.md`: `executions.json`, the button, collapsed/expanded behavior, the
  20-line output bound, the code cap, and the not-available state for old runs.
- [x] 5.2 Update `docs/design/aivony.md` §11 (UI) and §14 (Observability): the
  artifact, its bounds, and the fact that it never changes a verdict.
- [x] 5.3 Confirm no documented command, output path, or security claim
  contradicts the implementation.

## 6. Integration and verification

- [x] 6.1 Integrate the backend, UI, and docs changes on
  `feat/ui-execution-results`; resolve only integration issues, never change the
  contract.
- [x] 6.2 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and
  `openspec validate add-ui-execution-results --strict`.
- [x] 6.3 Smoke a synthetic run directory: open the run page, press the button,
  expand one entry, check the code, the 20-line output clip, and the
  unavailable state for a paper without an artifact.
- [x] 6.4 Confirm the dossier JSON/Markdown, verdicts, confidence,
  recommendation, run log, store schema, CLI flags, and exit codes are unchanged;
  the CLI JSON may gain the optional `dossier_paths["executions"]` key.
