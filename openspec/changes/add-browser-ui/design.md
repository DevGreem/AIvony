# Design

## Context

The core is a typed Python package with a CLI over `ReviewService`; there is no `ui` package. NiceGUI is already the design's chosen UI framework because it serves a web page and can later be wrapped by pywebview. The app is downloaded and run locally, not hosted.

See `proposal.md` for motivation and `docs/design/aivony.md` §11. The native window is a separate change; this one owns the browser UI and the local server.

## Goals / Non-Goals

**Goals:**

- Give a user a local URL to start runs and inspect dossiers.
- Keep the UI a thin shell over the service.
- Make the local server safe by default: localhost, token, `Host` check.
- Degrade cleanly while the backend features are still landing.

**Non-Goals:**

- A hosted or multi-user service.
- Authentication or accounts.
- A native window; that is `add-desktop-ui`.
- Editing dossiers, papers, or the store.
- Reimplementing review logic or store queries.
- Pixel-perfect design.

## Decisions

### D1. Browser first, native later

NiceGUI serves the browser UI. The native change wraps the same app in pywebview; it does not duplicate screens. This keeps one UI implementation and lets the user test immediately on any OS. The browser is the primary path for development and the judge fallback.

### D2. The service is the only boundary

The UI imports `ReviewService`, `RunResult`, `PaperResult`, and public types, never `aivony.store` or `aivony.review` internals. `ui/state.py` builds read-only view models from the run result and the published artifacts. Tests use a fake service, so the UI can be verified without a model call or a database.

### D3. Localhost, token, and Host validation

The server binds to `127.0.0.1` and chooses a free port when `--port 0` is used. Every state-changing request carries a random per-session token (hidden field/header plus a SameSite cookie). The server validates the `Host` header against localhost and the chosen port. This blocks the common local-web-app attacks: a malicious page in another tab driving `localhost`, and DNS rebinding. There is no multi-user auth because the app is single-user and local; a public bind is not offered by default.

Alternative considered: no token because the server is local. Rejected because a browser page can issue cross-origin requests to localhost, and the app will later be able to execute code.

### D4. Coarse progress first, callback later

The current service exposes `resolve_out()` and `start()` but no progress stream. The first UI shows “running” and refreshes the result when `start()` returns. A live per-paper progress view needs a small public callback or event queue on `ReviewService`; that is an additive follow-up, not a reason to read SQLite from the UI. The UI must remain responsive (run in a background task) while the service works.

### D5. Optional data is rendered as unavailable

Collection artifacts, checks, cost, vision, and resume are separate changes. The UI reads what exists and shows “not available” for what does not. It must not invent a zero cost, an empty check as success, or a summary that does not exist. Each later change adds its panel; the UI's view model can grow without changing the boundary.

### D6. Dossier rendering is read-only and sanitized

The dossier viewer renders `dossier.md` with a Markdown renderer that escapes or sanitizes HTML. It never executes paper-supplied content, never writes a file, and never lets the user edit a finding. The JSON view is read-only and collapsible.

### D7. The extra is optional

`nicegui` lives in the `ui` extra. The core install stays small and the CLI remains the complete path. `aivony ui` exits 2 with an install hint when the extra is absent; CI runs the core suite without it and a browser smoke test only when it is installed.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A malicious page drives the local server. | Localhost bind, per-session token, `Host` validation, SameSite cookie. |
| The app is exposed on the LAN. | No public bind by default; explicit host override is documented as unsafe. |
| The UI shows a key or paper body. | The service never passes a key; errors use the CLI format; dossier text is escaped. |
| The UI drifts from the service. | Service-only boundary, view models, fake-service tests. |
| A long run blocks the page. | Background task and polling; the service owns the run. |
| Features are missing during development. | Explicit “not available” states; no fabricated values. |
| NiceGUI adds weight. | Optional extra; the CLI remains the judge path. |

## Migration Plan

Additive. The `ui` extra, package, and command are new; no schema or CLI behavior changes. Rollback removes the extra and the command; the core remains intact.

## Open Questions

- The exact NiceGUI version pin. It can be chosen at implementation time and recorded in `pyproject.toml` and `CREDITS.md` without changing the contract.
