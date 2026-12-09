# Tasks

## 1. Extra and command

- [ ] 1.1 Add the optional `desktop` extra with a pinned `pywebview` and the `ui/native.py` skeleton; verify the core and `ui` installs still work.
- [ ] 1.2 Add `aivony desktop --port 0 --no-open` with the missing-extra/missing-webview exit 2; verify `aivony ui` and the other commands still work.

## 2. Native shell

- [ ] 2.1 Start the browser UI server, wait for its local URL, and open it in pywebview; verify with a fake webview that the window receives the local URL.
- [ ] 2.2 Reuse the browser UI app and screens; verify `ui/native.py` imports no store or pipeline module and contains no screen code.
- [ ] 2.3 Implement the missing-webview fallback with the printed URL and the `aivony ui` hint; verify a missing extra, a missing webview, and a successful start.
- [ ] 2.4 Verify the shell loads only the localhost URL, inherits the token/Host boundary, and never receives a key.

## 3. Tests and documentation

- [ ] 3.1 Add fake-webview tests and a no-display skip; verify the core and browser UI suites pass without the extra.
- [ ] 3.2 Update `README.md` and `CREDITS.md` with the desktop extra, the prerequisite, and the fallback; verify the documented commands.
- [ ] 3.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-desktop-ui --strict`; verify all pass.
- [ ] 3.4 Run a manual native smoke test on a machine with a webview; verify the window opens on the local UI.

## Workflow follow-up

- Archive the change and sync the `desktop-ui` and `cli` main specs.
