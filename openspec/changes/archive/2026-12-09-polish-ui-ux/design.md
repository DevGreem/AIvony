# Design

## Context

The browser UI (`aivony ui`) and the native shell (`aivony desktop`) share one
NiceGUI server and one set of screens. The desktop shell only starts that server,
reads its tokenized loopback URL, and hands it to pywebview. The screens render
`aivony.ui.state` view models and call the injected `ReviewService` through a
factory. The renderer writes `collection_summary.md` from a validated
`CollectionSummaryRecord`; a single-dossier run is honestly `not_assessed`
because cross-paper findings need at least two dossiers.

The seven defects are presentational or form-wiring issues. None of them needs a
new service, a new data model, or a spec-level capability.

## Goals / Non-Goals

**Goals:**

- Keep evidence text selectable in the browser and the native window.
- Keep wide Markdown tables inside their card with horizontal scrolling.
- Make opening a dossier an obvious primary action.
- Keep the honest `not_assessed` summary without empty sections or raw JSON.
- Make a normal UI run call the model, with the cache and mock as explicit
  opt-ins.
- Expose the existing execution, vision, and resolution switches in New run and
  forward them to the same `ReviewService` the CLI builds.
- Explain a legacy `published` run without changing its status or history.

**Non-Goals:**

- Changing the review pipeline, the dossier JSON, the run-log schema, the store,
  or the exit codes.
- Adding new provider roles, sandbox tiers, or resolver behavior.
- Adding a per-paper progress stream or a new screen.
- Re-rendering old `collection_summary.md` files; the compact format applies to
  newly published summaries.

## Decisions

### D1. Text selection is enabled at the webview boundary

`pywebview.create_window` defaults `text_select` to `False`. The shell now
passes `text_select=True`; the existing `.aivony-selectable` CSS stays as
defense in depth for the browser path and for Quasar containers that disable
selection. The fake webview test asserts the kwarg reaches `create_window`.

### D2. Wide tables scroll inside the card

The index has 14 columns. A table wider than the card must not widen the page.
The `.aivony-scroll` class sets `overflow-x: auto; max-width: 100%` on the
Markdown container and `width: max-content; min-width: 100%` on its table. The
class is applied, together with `aivony-selectable`, to the dossier, index, and
collection-summary Markdown.

### D3. The dossier action is a button

The run page renders `ui.button("Open Dossier", on_click=...)` with
`color=primary` and the `ui-dossier-button` marker. A button is announced and
focused as an action, while the old `ui.link` looked like secondary text. The
runs list keeps its **Open run** link.

### D4. A single-dossier summary is one honest sentence

When `status != "ok"` and all three sections are empty, the renderer writes:

- the title and the `Status`, `Assessed papers`, `Reason`, and `Summarizer`
  lines,
- `Cross-paper findings cannot be assessed.`,
- `## Synthesis` with the deterministic text.

It does not write the three section headings or `_Not assessed._`. The raw
`Metadata: {"summarizer": ...}` line is removed everywhere; the `Summarizer`
line already carries the status and reason in readable form. A summary with
real assertions keeps the current per-section format, and a status that is not
`ok` but does carry assertions still marks each section `_Not assessed._`.

### D5. Safe defaults for a normal run

`RunOptions` defaults `mock=False`, `use_cache=False`,
`execution_consent="disabled"`, `vision_enabled=False`, and
`resolve_enabled=False`. The form mirrors those defaults. A normal run therefore
calls the configured provider; an offline demo explicitly turns Mock on, and a
cache replay explicitly turns **Use response cache** on. `no_cache` is still
derived as `not use_cache`, so `review --no-cache` and the form keep the same
semantics.

### D6. The form forwards the existing service flags

The New run form adds:

- **Allow code execution (sandbox; process tier is not a security boundary)**
  → `execution_consent="allowed"` when on, `"disabled"` when off, with a visible
  warning under the switch.
- **Enable vision (requires a vision-capable provider)** → `vision_enabled`.
- **Resolve cited resources (network; allowlisted)** → `resolve_enabled`.

`RunOptions` and `ServiceFactory` carry the three fields; the `aivony ui` factory
passes them to `ReviewService`, which already accepts them from the CLI. This
keeps one construction path and one set of service defaults.

### D7. A legacy status is explained, not rewritten

The history reader sets `status="published"` when a directory has dossiers but
no `run_log.json`. The runs page keeps that real value in `RunSession` and
`RunHistoryEntry`; only the badge text changes to
**published (legacy, no run log)** when the status is `published` or the entry
has `has_run_log=False`. The run page and the loaded view keep their honest
status.

### D8. Documentation and tests are part of the fix

Each behavior is covered by the existing offline suites: the desktop fake
webview, the NiceGUI page simulation, the state defaults, the CLI factory, the
renderer, and the end-to-end mock run. The README documents the button, scroll,
selection, switches, and defaults; this change records the decisions and tasks.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| `text_select=True` is ignored by an older platform webview. | The CSS rule still applies to the DOM; the kwarg is best effort and does not break the shell. |
| A wide table still overflows a very narrow window. | The container scrolls instead of clipping; the page width does not grow. |
| Removing the raw metadata line loses machine-readable detail. | The same status and reason remain in `run_log.json` and in the readable Summarizer line. |
| A normal UI run now needs a provider key. | The form says so, and Mock remains one switch away for the offline path. |
| Forwarding execution consent could surprise a user. | The switch is off by default and the warning names the process tier as not a security boundary. |
| The legacy label is long for a badge. | It appears only for old runs; the underlying status is unchanged and current runs keep their short badge. |

## Migration Plan

Additive and backward compatible. New summaries use the compact format; old
published `collection_summary.md` files remain readable because the UI renders
whatever was published. No run needs to be re-reviewed.

## Open Questions

None.
