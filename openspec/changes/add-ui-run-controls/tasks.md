# Tasks

## 1. Cooperative cancellation in the service

- [x] 1.1 Add `CancelToken` to `src/aivony/types/run.py` (or a new
  `types/control.py`) and export it; `threading.Event` must satisfy it.
- [x] 1.2 Add `RunCancelled` to `src/aivony/service/errors.py` as a
  `BaseException`; add `cancel: CancelToken | None = None` to
  `ReviewService.start`.
- [x] 1.3 Add a `_CancelableClient` wrapper that checks the token before each
  `complete` and raises `RunCancelled`; check the token before each paper.
- [x] 1.4 Catch `RunCancelled` in the paper loop, set
  `stop_reason = "stopped_by_user"`, insert a `run_cancelled` event, keep the
  processed dossiers, mark the rest `not_reviewed`, release the lock, and return
  exit 3; add `tests/test_cancel.py`.
- [x] 1.5 Verify `pytest tests/test_cancel.py tests/test_service.py`, ruff,
  pyright.

## 2. Stop control in the UI

- [x] 2.1 Add `cancel_event: threading.Event`, `cancel_requested`, and
  `request_cancel()` to `RunSession`; extend `ReviewServiceLike.start` with
  `cancel: CancelToken | None = None`.
- [x] 2.2 Pass `cancel=session.cancel_event` from `_execute_run`; render the
  **Stop run** button while the view is absent, disable it on click, and show
  "Stopping after the current model call…"; stop the timer when the final view
  arrives.
- [x] 2.3 Verify the page test clicks Stop run, the event is set, and the
  partial result renders.

## 3. Stable live rendering and wrapping

- [x] 3.1 Build the run page frame once; append only new live events keyed by
  `call_id`, never clear the page on a poll; render the final view once and hide
  the live container.
- [x] 3.2 Use a bounded vertical scroll container for live events; keep the
  existing event order and do not auto-scroll away from the user's position.
- [x] 3.3 Add `.aivony-wrap` CSS and apply it to reasoning, live code, errors,
  and paths; keep `aivony-scroll` for tables.
- [x] 3.4 Add tests for append-only rendering (no duplicates, old elements
  remain), the wrap class, and the final-view replacement.

## 4. Documentation

- [x] 4.1 Update `README.md` and `docs/design/aivony.md`: Stop run, cooperative
  cancellation, partial results, stable live updates, and wrapping.
- [x] 4.2 Copy the OpenSpec change from the main repo into the branch and keep
  the tasks consistent.

## 5. Integration and verification

- [x] 5.1 Merge the service and UI branches into `feat/ui-reasoning`; resolve
  conflicts without changing the reasoning or execution-results contracts.
- [x] 5.2 Run `pytest -q`, `ruff check .`, `pyright`, and
  `openspec validate add-ui-run-controls --strict`.
- [x] 5.3 Smoke: stop a fake run, see the partial view, confirm the live panel
  does not duplicate or reset, and confirm a long line wraps.
- [x] 5.4 Push `feat/ui-reasoning` to update PR #12; do not merge the PR.
