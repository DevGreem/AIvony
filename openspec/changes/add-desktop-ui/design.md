# Design

## Context

`add-browser-ui` provides the local NiceGUI server, the screens, the service-only boundary, and the localhost/token security. This change adds a native window over that existing app; it does not own a screen.

See `proposal.md` for motivation and `docs/design/aivony.md` §11. The browser UI is the base; the native window is the optional shell.

## Goals / Non-Goals

**Goals:**

- Give the local app a native window without a second UI implementation.
- Keep the native dependency optional and the browser path always available.
- Reuse the browser UI's local server and security boundary.
- Fail clearly when the platform webview is missing.

**Non-Goals:**

- A new screen, a new view model, or a new business rule.
- A packaged `.exe`, installer, signing, or cross-compilation.
- A public or multi-user server.
- Editing dossiers or papers.
- Replacing the browser UI; the native shell is an alternative presentation.

## Decisions

### D1. The native shell loads the local URL

The browser UI owns the app and the server. `ui/native.py` starts that server, waits for its URL, and hands the URL to pywebview. The window is a client of the same app; this is why the change has no screen code and cannot drift from the browser UI.

Alternative considered: reimplement the screens in a native toolkit. Rejected for duplicate work, a second look and feel, and the design's rejection of a second toolchain.

### D2. A separate `desktop` command avoids a CLI collision

The browser UI owns `aivony ui`. This change adds `aivony desktop` instead of extending `ui --mode native`; this keeps the two changes independently mergeable. A later change can merge the commands or add `ui --native` without changing the shell.

### D3. The browser UI is a hard prerequisite

`aivony desktop` requires the `ui` extra and the browser app. If either is missing, it exits 2 with a hint to install the `ui` extra or use `aivony ui`. This avoids a second, degraded native implementation.

### D4. Missing webview is an explicit fallback

pywebview needs WebView2 on Windows and WebKitGTK on Linux. When it is missing, the command prints the local URL and exits 2 with `aivony ui` as the fix. The server may be left running only if the command explicitly says so; otherwise it shuts down cleanly. The user is never left with a silent failure.

### D5. Security is inherited, not reimplemented

The native window loads `127.0.0.1` with the browser UI's per-session token and `Host` validation. The shell never passes a key to the page; the service reads it from the environment. The window cannot be pointed at a remote URL.

### D6. Tests use a fake webview

The native tests inject a fake webview object and a fake server URL. They assert that the server starts, the fake window receives the local URL, and a missing webview produces the documented error. No test requires a real display; the core and browser UI suites stay independent.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| WebView2/WebKit is missing. | Explicit fallback to the browser UI with the URL and a fix. |
| pywebview adds platform dependencies. | Optional `desktop` extra; the browser UI remains the default. |
| The native shell drifts from the browser UI. | It loads the same URL and owns no screens. |
| The window points at a remote URL. | The shell only accepts the local server URL. |
| A long run blocks the window. | The browser UI already runs the service in a background task; the shell does not change it. |
| CI has no display. | Fake webview and skip the real window test. |

## Migration Plan

Additive. The `desktop` extra, package module, and command are new; no schema or CLI behavior changes. Rollback removes the extra and the command; the browser UI is unaffected.

## Open Questions

- The exact pywebview version pin. It can be chosen at implementation time and recorded in `pyproject.toml` and `CREDITS.md`.
