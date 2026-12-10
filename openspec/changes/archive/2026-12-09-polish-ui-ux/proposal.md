# Proposal

## Why

The local browser and desktop UI works, but a hands-on review found seven
usability defects that make the published evidence harder to read and the
new-run form misleading:

- The native window disables text selection because pywebview defaults
  `text_select` to `False`, so an evidence quote cannot be copied.
- The 14-column collection index renders wider than its card and is clipped on
  the right instead of scrolling.
- **Open dossier** is a decorative link, not an obvious primary action.
- A single-dossier run paints three empty `_Not assessed._` sections and a raw
  `Metadata: {...}` JSON line, which adds noise without evidence.
- The New run form has **Mock** and **Use response cache** on by default, so a
  normal run does not call the model and silently replays a recorded response.
- Code execution, vision, and resource resolution are unavailable from the
  form even though the CLI exposes them, so the UI and CLI construct different
  services.
- An old run without `run_log.json` shows the bare status `published`, which
  reads like a modern status instead of a legacy fallback.

## What Changes

- Pass `text_select=True` to `pywebview.create_window`; keep the
  `.aivony-selectable` rule as defense in depth.
- Add the `.aivony-scroll` rule (`overflow-x: auto; max-width: 100%`) and apply
  it, with `width: max-content; min-width: 100%` on tables, to the dossier,
  collection index, and collection summary Markdown.
- Replace the run page's dossier link with a primary **Open Dossier** button
  marked `ui-dossier-button`.
- Render a compact collection summary when the status is not `ok` and the three
  cross-paper sections are empty: title, status lines, one
  "Cross-paper findings cannot be assessed." sentence, and the deterministic
  synthesis. Remove the raw `Metadata: {...}` JSON line and keep the summarizer
  as readable text. Runs with real assertions keep the existing sections.
- Default **Mock** and **Use response cache** to off so a normal run calls the
  provider; `--no-cache` remains the explicit CLI bypass.
- Add three off-by-default switches to New run and forward them through
  `RunOptions` and the CLI service factory: code execution
  (`execution_consent="allowed"`, with a visible "process tier is not a
  security boundary" warning), vision (`vision_enabled=True`), and resource
  resolution (`resolve_enabled=True`).
- Present a run without a run log as **published (legacy, no run log)** without
  changing the recorded status.
- Update the README and the render/end-to-end expectations for the compact
  summary.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. This change fixes presentation and form wiring in the existing browser UI
and desktop shell; it does not add an externally visible capability. The change
declares `skip_specs: true`.

## Impact

- `src/aivony/ui/native.py` (`text_select`), `src/aivony/ui/screens.py` (CSS,
  New run switches, dossier button, legacy badge), `src/aivony/ui/state.py`
  (`RunOptions`, `ServiceFactory`), `src/aivony/cli/main.py` (the `ui` factory).
- `src/aivony/render/summary.py` and
  `examples/expected_out/collection_summary.md`.
- `tests/test_desktop.py`, `tests/test_ui_pages.py`, `tests/test_ui_state.py`,
  `tests/test_ui_cli.py`, `tests/test_render.py`, `tests/test_end_to_end.py`.
- `README.md`.
- No change to the dossier schema, the review pipeline, the store, the CLI
  review flags, or the exit codes. The mock dossier stays byte-identical.

## Sequencing

- Depends on the wave-2 integration branch: browser UI, run history,
  configuration form, sandbox, vision, and resolver.
- Blocks: none. It is a UX polish pass, not a new slice.
