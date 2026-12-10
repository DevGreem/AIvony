# Proposal

## Why

The browser UI keeps its run list in process memory. When the user closes and
reopens the app, every previous run disappears from the UI even though its
dossiers, index, collection summary, and run log are still on disk. A user who
wants to compare a new run with an old one has to remember the output path and
open the files by hand.

The dossier is rendered with Markdown inside a native pywebview window, but the
content does not consistently allow text selection, and there is no copy action.
A reviewer cannot copy an evidence quote or a finding without leaving the app.

## What Changes

- Add a run-history backend that lists the runs published under the resolved
  output root and reconstructs a read-only `RunResult` from the published
  `run_log.json` and dossier files. It MUST NOT read SQLite, the store, the
  parser, the reviewer, or the validator.
- Show previous runs on the Runs page next to the runs started in the current
  session. Opening a previous run shows the same run and dossier pages.
- Handle old runs without `run_log.json` by synthesizing the paper list from the
  per-paper dossiers and validation files; never invent a status or a paper.
- Reject an output path outside the configured out root; the history backend
  must not become an arbitrary file reader.
- Make the dossier, index, and collection-summary text selectable with a
  `user-select: text` rule and add a **Copy dossier** button with feedback.
- Keep the existing service-only boundary: the history backend is injected like
  the configuration store; the UI package imports no store or pipeline module.
- Add offline tests for the history backend and the pages, including a run with
  a run log, an old run without one, a malformed log, a path outside the out
  root, and the selectable/copy controls.

## Capabilities

### New Capabilities

- `ui-run-history`: the output-root history listing, the artifact-based run
  reconstruction, the lazy open of a historical run, the no-SQLite boundary,
  and the selectable/copyable dossier content.

### Modified Capabilities

None. The browser UI capability from `add-browser-ui` is extended by this new
capability; the CLI flags and exit codes do not change.

## Impact

- `src/aivony/service/history.py` (new): output-root resolution, history
  listing, safe run loading, and `RunResult` reconstruction from artifacts.
- `src/aivony/types/run.py`: a shared `RunHistoryEntry` record.
- `src/aivony/ui/state.py` (the `RunHistory` protocol and the history session
  registration), `src/aivony/ui/screens.py` (Runs/History and the selectable
  dossier), `src/aivony/ui/app.py`/`__init__.py` (the injected history), and
  `src/aivony/cli/main.py` (construct the history backend for `aivony ui`).
- `tests/test_history.py` (new), `tests/test_ui_state.py`,
  `tests/test_ui_pages.py`, `tests/test_ui_app.py`, `tests/test_ui_cli.py`.
- `README.md`: run history, selectable text, and the copy action.
- No change to the review pipeline, the dossier schema, the store schema, the
  policy, or the exit codes.

## Sequencing

- Priority: P1; usability and review workflow, not a graded artifact.
- Depends on: `add-browser-ui` and `add-collection-artifacts` for the pages and
  the published `run_log.json`; old runs without it degrade honestly.
- Blocks: none. It is independent of the review pipeline.
