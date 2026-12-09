# Proposal

## Why

A native window makes the local app feel like a desktop product instead of a browser tab. The browser UI already provides the screens and the local server, so the native window should be a thin shell over it, not a second implementation.

This change is intentionally separate from `add-browser-ui`: the browser UI is the base, and the native window is an optional wrapper.

## What Changes

- Add `aivony desktop [--port 0] [--no-open]` to start the browser UI server and open it in a native pywebview window.
- Add an optional `desktop` extra with `pywebview`; the `ui` extra and the browser UI remain the prerequisite.
- Reuse the browser UI app and screens; the native change MUST NOT duplicate a screen, a view model, or a business rule.
- If pywebview, WebView2, or WebKit is missing, print the local URL and exit 2 with a hint to use `aivony ui`; do not fail silently.
- Keep the browser UI's local-only security: `127.0.0.1`, per-session token, and `Host` validation. The native window MUST load only the local URL, never a remote one.
- Add a fake-webview test and a missing-webview test; no browser smoke test is required for the native shell.

## Capabilities

### New Capabilities

- `desktop-ui`: the optional native shell over the browser UI, its command, its fallback, and its reuse boundary.

### Modified Capabilities

- `cli`: adds the `desktop` command and its port/open flags.

## Impact

- `src/aivony/ui/native.py`, `src/aivony/ui/__init__.py`.
- `src/aivony/cli/main.py`, `pyproject.toml` (optional `desktop` extra), `tests/`, `README.md`, `CREDITS.md`.
- No change to the browser UI screens, pipeline, dossier schema, policy, or exit codes.
- Priority: P2; optional and not graded. It depends on `add-browser-ui`.

## Sequencing

- Priority: P2; optional, not graded, and cut-first.
- Depends on: `add-browser-ui` for the app, screens, and local server.
- Blocks: none.
