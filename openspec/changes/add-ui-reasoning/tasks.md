# Tasks

## 1. Gateway and shared types

- [x] 1.1 Add `src/aivony/types/reasoning.py` with `REASONING_SCHEMA_VERSION`,
  `MAX_REASONING_CHARS_PER_CALL` (64,000), `MAX_REASONING_CHARS_PER_ARTIFACT`
  (1,000,000), and the `ReasoningCall`/`ReasoningArtifact` Pydantic models;
  export them from `src/aivony/types/__init__.py`.
- [x] 1.2 Add `LLMResponse.reasoning: str = ""` and `src/aivony/llm/reasoning.py`
  with `extract_reasoning(message)` and `truncate_reasoning(text)`; read
  `reasoning_content` first and `reasoning` second, accept strings and lists,
  ignore unknown shapes, and append a truncation marker at the cap.
- [x] 1.3 Populate `LLMResponse.reasoning` in the real gateway and in the mock;
  add an optional `reasoning: Mapping[str, str]` to `MockLLMClient` keyed by
  prompt hash; keep the call record, prompt hash, and error messages free of
  reasoning text.
- [x] 1.4 Add `reasoning` to `CacheEntry` (`to_json`/`from_json`) and restore it
  on a cache hit; an old entry without the field reads as an empty string.
- [x] 1.5 Add tests for extraction precedence, absent reasoning, truncation,
  cache round-trip, old cache entry, and the mock map. Verify with
  `pytest tests/test_gateway.py tests/test_cache.py tests/test_mock.py`.

## 2. Service artifact

- [x] 2.1 Add `src/aivony/service/reasoning.py` with `ReasoningRecorder`: wrap an
  `LLMClient`, mirror `begin_paper`/`begin_run_scope`, append non-empty reasoning
  to `<run>/.reasoning/papers/<paper_id>.json` or
  `.reasoning/collection.json`, load an existing artifact first, write atomically,
  enforce the caps, and swallow write errors.
- [x] 2.2 Wire the recorder in `ReviewService.start` between `_client(recorder)`
  and `_BudgetedClient`; call `begin_paper` next to `CallRecorder.begin_paper`
  and `begin_run_scope` next to `CallRecorder.begin_run_scope`; do not change
  `PaperResult`, `RunResult`, `dossier_paths`, the dossier, or the exit code.
- [x] 2.3 Add `tests/test_reasoning.py` with a fake client: paper scope, run
  scope, absent reasoning, resume append, per-call cap, artifact cap, a write
  failure that does not raise, and a malformed existing artifact that is
  replaced. Add one mock-fixture integration test that asserts a per-paper
  artifact is published.
- [x] 2.4 Verify with `pytest tests/test_reasoning.py tests/test_service.py`.

## 3. UI view models

- [x] 3.1 Add `ReasoningCallView` and `ReasoningView` to
  `src/aivony/ui/state.py`; add `PaperView.reasoning` and
  `RunView.collection_reasoning`.
- [x] 3.2 Add `build_reasoning_view(path, base, *, label)`: read through
  `read_artifact`, validate with `ReasoningArtifact`, return an unavailable view
  with a note for a missing, malformed, oversized, or empty artifact, and never
  raise.
- [x] 3.3 Populate the paper view from
  `<run>/.reasoning/papers/<paper_id>.json` and the run view from
  `<run>/.reasoning/collection.json`; keep the UI imports to `aivony.types` and
  the standard library.
- [x] 3.4 Add tests for a valid paper artifact, a valid collection artifact,
  missing, malformed, empty, and truncated cases; verify with
  `pytest tests/test_ui_state.py tests/test_ui_imports.py`.

## 4. UI screens

- [x] 4.1 Add `_reasoning_card(reasoning, title, marker)` to
  `src/aivony/ui/screens.py`: a collapsed expansion labeled
  **… (not evidence)**, a fixed disclaimer, the role/model/token line per call,
  a truncation label, and `ui.code(call.text, language="text")` in a scrollable
  block; show the reason note when unavailable.
- [x] 4.2 Render the paper panel on the dossier page and the collection panel on
  the run page; keep the existing dossier, JSON, checks, and validation cards
  unchanged.
- [x] 4.3 Add page tests with a fake service: available paper reasoning, missing
  paper reasoning, escaped HTML/script/backticks, truncated reasoning, and
  collection reasoning. Use markers to open the expansion.
- [x] 4.4 Verify with `pytest tests/test_ui_pages.py`.

## 5. Documentation

- [x] 5.1 Update the browser UI section of `README.md`: the reasoning panel, the
  run-directory artifacts, provider dependence, the size caps, the not-evidence
  label, and the absence of live streaming.
- [x] 5.2 Update `docs/design/aivony.md` §11 (UI) and the model-gateway paragraph
  with the capture, the artifact, and the non-evidence rule.
- [x] 5.3 Verify that no documented command, output tree, or security claim
  contradicts the implementation.

## 6. Integration and verification

- [x] 6.1 Merge the gateway, service, UI-state, UI-screens, and docs branches
  into `feat/ui-reasoning`; resolve conflicts without changing the contract.
- [x] 6.2 Run `pytest -q`, `ruff check .`, `pyright`, and
  `openspec validate add-ui-reasoning --strict`.
- [x] 6.3 Smoke the UI with a synthetic run directory: open the dossier page,
  expand the reasoning panel, check escaping and the not-available state.
- [x] 6.4 Confirm the dossier, verdicts, confidence, recommendation, run log,
  and exit codes are unchanged; confirm no key, prompt, or competition data is
  written by the tests.

## 7. Review fixes

- [x] 7.1 Move the artifact directory from `reasoning/` to the hidden
  `.reasoning/papers/` in the service, the UI, the tests, the docs, and the
  specification, so a paper directory named `reasoning` or `collection` cannot
  collide; skip an unsafe paper scope instead of writing outside the run
  directory.
- [x] 7.2 Apply the 64,000-character per-call cap in the service recorder as
  well, so an injected or mock client cannot bypass it; add the test.
- [x] 7.3 Validate the artifact's `run_id` and `paper_id` in the UI and show a
  foreign artifact as not available.
- [x] 7.4 Fix the double `·` separator in the truncation metadata and assert the
  full line; strengthen the escaping test to inspect the rendered HTML
  (`&lt;script&gt;` present, `<script>` absent).
- [x] 7.5 Widen the gateway cache write guard so a serialization or encoding
  error cannot fail a successful completion; update the spec wording that
  allowed the cache.
- [x] 7.6 Re-run the full suite, ruff, pyright, and
  `openspec validate add-ui-reasoning --strict`; re-review the diff.

## 8. Live progress while the run is in progress

- [x] 8.1 Add `ReasoningProgress` and `ProgressSink` to
  `src/aivony/types/reasoning.py`; export them; define `run_id`, `paper_id`,
  and the completed `ReasoningCall`.
- [x] 8.2 Add an optional `on_reasoning` sink to `ReasoningRecorder`; invoke it
  after a successful artifact write, swallow a sink failure, and test the paper,
  collection, and failing-sink cases.
- [x] 8.3 Add `progress: ProgressSink | None = None` to `ReviewService.start`
  and pass it to the recorder; test that the mock fixture emits a paper event.
- [x] 8.4 Add the UI queue/drain and the live panel: `RunSession.push_progress`
  is thread-safe, the run-page timer drains it, the live card shows the latest
  escaped calls with a display cap, and the final view replaces it. Pass the
  sink from `_execute_run`; update the fake services.
- [x] 8.5 Add page/state tests for a live event, no event yet, the final
  replacement, and a sink failure.
- [x] 8.6 Update `README.md` and `docs/design/aivony.md`: reasoning is visible
  during the run (per call), not token by token; the final artifacts remain the
  source of truth.
- [x] 8.7 Run the full suite, ruff, pyright, and
  `openspec validate add-ui-reasoning --strict`, then push the branch to update
  PR #12.
