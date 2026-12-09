# Design

## Context

The browser UI runs `ReviewService.start` in a worker thread through
`asyncio.to_thread`. The run page polls every 0.75 s and currently clears and
rebuilds the whole page body, which resets the scroll position. The service
loops over papers and model calls without a cancellation check. The live
reasoning panel shows long text in `ui.code`, which can overflow horizontally.

## Goals / Non-Goals

**Goals:**

- Let the user stop a running review without killing the process.
- Keep the processed dossiers and publish an honest partial result.
- Preserve the user's scroll position while live events arrive.
- Keep long text inside the viewport without horizontal page scrolling.

**Non-Goals:**

- Aborting an in-flight HTTP request at the socket level.
- Killing or abandoning the worker thread.
- A new exit code or a new run status; a stopped run is a partial run (exit 3).
- Changing the reasoning or execution-results contracts.

## Decisions

### D1. Cancellation is cooperative and checked at safe points

`ReviewService.start` accepts `cancel: CancelToken | None`. A `CancelToken` is a
small protocol with `is_set() -> bool`; `threading.Event` satisfies it. The
service checks it:

- before each paper in the run loop, and
- before each model call through a `_CancelableClient` wrapper around the
  existing client.

The wrapper raises `RunCancelled` (a `BaseException`, so the per-paper
`except Exception` handlers do not turn it into a failed paper). The paper loop
catches `RunCancelled`, sets `stop_reason = "stopped_by_user"`, and breaks. An
in-flight call may complete; no new call starts. This is the same cooperative
model used by the budget/deadline stops, not a thread kill.

Alternative considered: aborting the HTTP socket. Rejected: the OpenAI client is
synchronous and the provider connection is not exposed; a thread kill would
corrupt the store. A cooperative stop is honest and safe.

### D2. A stopped run is a partial run

The existing post-loop code marks every unprocessed paper `not_reviewed`,
publishes the index and collection artifacts from the processed dossiers, and
derives exit code 3. The service adds a `run_cancelled` event with the reason and
leaves the processed dossiers intact. The `finally` releases the run lock and
closes the database and debug log. No new exit code or status is added.

### D3. The UI owns a `threading.Event` and a `Stop run` button

`RunSession` gains `cancel_event: threading.Event`, `cancel_requested: bool`, and
`request_cancel()`, which sets both. `ReviewServiceLike.start` gains
`cancel: CancelToken | None = None`; `_execute_run` passes the session event. The
run page renders a **Stop run** button while the view is absent and the run is
not requested to stop. On click it calls `request_cancel()`, disables the
button, and shows "Stopping after the current model call…". The timer keeps
polling until `start()` returns and the partial view is rendered.

The UI never imports the service; `CancelToken` lives in `aivony.types`.

### D4. Live updates are append-only and preserve scroll

The run page builds the static frame once: the title/output card, the live
container, the stop control, and a final container. The timer drains the
progress queue and appends only new events to the live container; it never clears
the page or re-creates existing elements. A `rendered` set keyed by `call_id`
prevents duplicates. The live container is a fixed-height vertical scroll area;
new events are appended chronologically (oldest first) so the user's position
does not jump. The final view is rendered once when `start()` returns and the
live container is hidden. If the run fails, the error card is rendered once.

No auto-scroll is added: a user reading earlier text keeps their position. A user
who wants the latest event can scroll down.

### D5. Long text wraps; tables keep horizontal scroll

A small CSS rule applies to reasoning, live events, error text, and code:

```css
.aivony-wrap, .aivony-wrap pre, .aivony-wrap code {
  white-space: pre-wrap !important;
  overflow-wrap: anywhere !important;
  word-break: break-word !important;
  max-width: 100% !important;
}
```

`ui.code` blocks for reasoning and live events carry `aivony-wrap`. Markdown
tables keep `aivony-scroll` (horizontal scroll inside the table container), so the
page itself never grows wider than the viewport. Paths and error labels already
use `break-all`/`whitespace-pre-wrap`; they also get `aivony-wrap`.

### D6. Tests are offline

The service tests use a fake client that blocks on a threading event or returns
immediately; they set the cancel token and assert the stop reason, the partial
results, the absence of new calls, and the released lock. UI tests use a fake
service that records the cancel token; a page test clicks **Stop run** and checks
the event and the "Stopping…" state. The append-only test renders two events,
then a third, and asserts the first two elements are still present. A CSS class
test checks that the live/reasoning code carries `aivony-wrap`.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A long in-flight call delays the stop. | The button says "after the current model call"; no new call starts. |
| A `BaseException` skips a cleanup. | The run `finally` releases the lock, closes the DB, and closes the debug log; tests assert it. |
| A canceled paper is half-written. | The paper is not appended to the results; the post-loop marks it `not_reviewed`; the processed dossiers remain. |
| The live container grows without bound. | The session keeps the last 200 events; the rendered list is bounded. |
| Wrapping code blocks hides indentation. | `pre-wrap` keeps newlines and spaces; `overflow-wrap: anywhere` only breaks long tokens. |
| Tables still overflow the page. | The table wrapper keeps `overflow-x: auto` and `max-width: 100%`. |
| The UI imports the service. | `CancelToken` lives in `aivony.types`; the import-boundary test still passes. |

## Migration Plan

Additive. No store, dossier, policy, or CLI migration. Old runs and clients keep
working with `cancel=None`. Rollback removes the token/button and the incremental
renderer; the UI returns to the polling rebuild.

## Open Questions

None. The stop is cooperative by design; an in-flight call may complete.
