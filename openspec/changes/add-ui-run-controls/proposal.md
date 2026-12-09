# Proposal

## Why

The local UI can start a review but cannot stop it: `ReviewService.start`
runs in a worker thread with no cancellation token. While the run is in
progress, the 0.75 s timer rebuilds the whole run page, which resets the scroll
position of whatever the user is reading. Long reasoning text, commands, and
paths also overflow the viewport, so the user needs a horizontal-scroll mouse to
read them.

These are usability blockers for a long review: the user cannot interrupt a run,
cannot read the live panel without being thrown back to the top, and cannot read
a long line without horizontal scrolling.

## What Changes

- Add cooperative cancellation to `ReviewService.start` through an optional
  `cancel: CancelToken` (a `threading.Event`-shaped object). The service checks
  it before each paper and before each model call, raises a private
  `RunCancelled` that the paper loop handles, records `stop_reason =
  "stopped_by_user"`, keeps the processed dossiers, marks the remaining papers
  `not_reviewed`, publishes the partial index/collection artifacts, releases the
  lock, and returns exit code 3. An in-flight model call may finish; no new call
  starts after the stop.
- Add a **Stop run** button to the run page while the run is in progress. The
  button sets the session's cancel event, disables itself, and shows
  "Stopping after the current model call…". The final partial result is rendered
  as the existing partial view.
- Stop rebuilding the whole run page on every timer tick. Build the frame once,
  append only new live reasoning events to a fixed-height scrollable container,
  and render the final view once when the run ends. The user's scroll position
  is preserved.
- Wrap long text (reasoning, code, errors, paths) inside the viewport with
  `white-space: pre-wrap`, `overflow-wrap: anywhere`, and `max-width: 100%`.
  Tables keep their existing horizontal scroll (`aivony-scroll`) instead of
  forcing the whole page wide.
- Add offline tests for the cancel token, the stop button, the append-only live
  update, and the wrap class; update `README.md` and `docs/design/aivony.md`.

Out of scope: aborting an in-flight HTTP request at the socket level, killing the
worker thread, a CLI `Ctrl+C` redesign, or changing the exit-code vocabulary.

## Capabilities

### New Capabilities

- `ui-run-control`: the service cancel token, the stop button, the partial
  result, the append-only live update that preserves scroll, the wrapping rules,
  the service-only boundary, and the no-thread-kill rule.

### Modified Capabilities

None. The existing partial-run exit code 3 and the run log keep their meaning; a
stopped run is a partial run with `stop_reason = "stopped_by_user"`.

## Impact

- `src/aivony/types/run.py` (`CancelToken`), `src/aivony/service/errors.py`
  (`RunCancelled`), `src/aivony/service/review_service.py` (cancel parameter,
  wrapper, paper loop, event), `tests/test_cancel.py` (new).
- `src/aivony/ui/state.py` (`cancel_event`, `cancel_requested`,
  `request_cancel`, `ReviewServiceLike.start`), `src/aivony/ui/screens.py`
  (stop button, incremental live container, wrap CSS), `tests/test_ui_state.py`,
  `tests/test_ui_pages.py`.
- `README.md`, `docs/design/aivony.md`.
- No change to the dossier schema, policy, store schema, CLI flags, or exit
  codes.

## Sequencing

- Priority: P1; it makes the live UI usable and interruptible.
- Depends on the current `feat/ui-reasoning` branch (live reasoning, execution
  results, browser UI).
- Blocks: none. It must not change the reasoning contract or the execution
  results contract.
