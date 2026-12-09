# Proposal

## Why

AIvony is a local application that a user downloads and runs on their own machine. A local browser UI is the lowest-friction way to try it: no native webview, no installer, and the same experience on Windows, Linux, and macOS. It also gives the author a faster way to inspect runs and dossiers during development.

This is deliberately separate from `add-desktop-ui`: the browser UI is the base interface, and the native window is an optional shell over it.

## What Changes

- Add `aivony ui [--port 0] [--no-open] [--host 127.0.0.1]` to start a local NiceGUI server and print its URL.
- Screens for the current lifecycle: runs, new run (folder, `--mock`/real, output directory, manifest, debug), progress, per-paper result, dossier viewer, index/failure view, and a read-only settings screen.
- The UI calls `ReviewService` only; it MUST NOT read the SQLite store or import the pipeline. View models are built from `RunResult`, `PaperResult`, and the published artifacts.
- Handle the artifacts that do not exist yet (collection summary, checks, cost, vision) gracefully: show “not available” instead of breaking. Add their screens when the corresponding changes land.
- Bind only to `127.0.0.1`, choose a random port by default, print the URL, and use a per-session token plus `Host` validation so a local page cannot drive the app.
- Add an optional `ui` extra with NiceGUI; the core install and every CLI command keep working without it.
- Render `dossier.md` read-only with escaped content; no editing, no hand-written findings.
- Add tests with a fake service and a check that the UI package imports no store or pipeline module.

## Capabilities

### New Capabilities

- `browser-ui`: the local web server, screens, service-only boundary, local-only security, optional extra, and graceful degradation.

### Modified Capabilities

- `cli`: adds the `ui` command and its host/port/open flags.

## Impact

- `src/aivony/ui/app.py`, `src/aivony/ui/screens.py`, `src/aivony/ui/state.py`, `src/aivony/ui/__init__.py`.
- `src/aivony/cli/main.py`, `pyproject.toml` (optional `ui` extra), `tests/`, `README.md`, `CREDITS.md`.
- No pipeline, policy, dossier-schema, or exit-code change.
- Priority: P1; it accelerates manual testing and the demo, but it is not a graded artifact. It can run in parallel with the P0 backend changes.

## Sequencing

- Priority: P1; useful now for testing, not required for the submission.
- Depends on: the core `ReviewService` and the published dossier files only.
- Blocks: `add-desktop-ui` (the native window wraps this UI instead of duplicating screens).
