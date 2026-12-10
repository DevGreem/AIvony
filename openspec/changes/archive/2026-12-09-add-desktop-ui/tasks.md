# Tasks

## 1. Extra and command

- [x] 1.1 Add the optional `desktop` extra with a pinned `pywebview` and the `ui/native.py` skeleton; verify the core and `ui` installs still work.
  - Evidence: `pyproject.toml` adds `desktop = ["pywebview==6.2.1"]`; `uv lock` resolved pywebview 6.2.1 (plus bottle, proxy-tools, typing-extensions; pythonnet/pyobjc only on their platforms); `uv sync --extra dev`, `uv sync --extra ui --extra dev`, and `uv sync --extra dev --extra ui --extra desktop` all succeeded.
- [x] 1.2 Add `aivony desktop --port 0 --no-open` with the missing-extra/missing-webview exit 2; verify `aivony ui` and the other commands still work.
  - Evidence: `uv run aivony desktop --help` exits 0 without any extra; `uv run aivony desktop --no-open` without `ui` exits 2 with the `uv sync --extra ui` hint; with `ui` but without `desktop` it prints the local URL and exits 2 with the desktop install and `aivony ui` hints. `tests/test_desktop.py` covers both paths.

## 2. Native shell

- [x] 2.1 Start the browser UI server, wait for its local URL, and open it in pywebview; verify with a fake webview that the window receives the local URL.
  - Evidence: `native.start_ui_server` runs the existing `aivony ui --no-open` command in a child process, reads its `AIvony UI: <url>` line, validates it, waits for the TCP endpoint, and prints it once. `tests/test_desktop.py::test_fake_window_receives_the_local_url` checks the fake window receives that URL; `test_real_server_prints_a_tokenized_loopback_url` exercises the real server when NiceGUI is installed.
- [x] 2.2 Reuse the browser UI app and screens; verify `ui/native.py` imports no store or pipeline module and contains no screen code.
  - Evidence: `ui/native.py` imports only the standard library and `ui.security`; it starts the public `aivony ui` command instead of rebuilding the app. `tests/test_desktop.py::test_native_module_imports_no_ui_toolkit_or_pipeline` runs a fresh interpreter and asserts no `nicegui`, `webview`, `aivony.store`, `aivony.parse`, `aivony.review`, `aivony.validate`, or `aivony.service` import.
- [x] 2.3 Implement the missing-webview fallback with the printed URL and the `aivony ui` hint; verify a missing extra, a missing webview, and a successful start.
  - Evidence: `run_desktop` prints `AIvony UI: <url>` before loading pywebview; `DesktopUnavailable` keeps the URL visible and the CLI adds the install and `aivony ui` fixes. Covered by `test_missing_webview_prints_the_url_and_reports_the_fallback`, `test_load_webview_reports_the_missing_extra`, `test_platform_start_failure_is_reported_as_unavailable`, and `test_desktop_missing_webview_exits_two_with_the_url`. Manual run without the extra: `AIvony UI: http://127.0.0.1:42035/__aivony/auth?token=...` on stdout, exit 2, no traceback, child server stopped.
- [x] 2.4 Verify the shell loads only the localhost URL, inherits the token/Host boundary, and never receives a key.
  - Evidence: `validate_local_url` accepts only `http`, `127.0.0.1`/`localhost`/`::1`, the `/__aivony/auth` path, and a non-empty `token`; it rejects remote hosts, HTTPS, wrong paths, missing tokens, credentials, missing ports, and fragments. The URL comes from `aivony ui`, which keeps its `LocalOnlyMiddleware` token and `Host` allowlist; the shell passes no environment key or secret to pywebview. Covered by the `validate_local_url` tests and `test_remote_url_is_rejected_before_the_window_opens`.

## 3. Tests and documentation

- [x] 3.1 Add fake-webview tests and a no-display skip; verify the core and browser UI suites pass without the extra.
  - Evidence: `tests/test_desktop.py` has 29 tests: 25 pass without the extra, and four skip (real server without NiceGUI, platform-backend checks without pywebview, and the opt-in real window). Full core suite without any extra: `707 passed, 15 skipped`; with `ui` only: `719 passed, 3 skipped`; with `ui`+`desktop`: `721 passed, 1 skipped`.
- [x] 3.2 Update `README.md` and `CREDITS.md` with the desktop extra, the prerequisite, and the fallback; verify the documented commands.
  - Evidence: README "Native desktop window (optional)" documents `uv sync --extra ui --extra desktop`, `aivony desktop --port 0`, the `--no-open` server-only decision, the platform webview prerequisite, and the exit 2 fallback. CREDITS lists pywebview and its platform dependencies; the documented `aivony desktop --help` and missing-extra runs were executed.
- [x] 3.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-desktop-ui --strict`; verify all pass.
  - Evidence: `uv run pytest -q` -> `707 passed, 15 skipped` without extras and `721 passed, 1 skipped` with `ui`+`desktop`; `uv run ruff check .` -> all checks passed; `uv run pyright` -> 0 errors; `uv run openspec validate add-desktop-ui --strict` -> Change 'add-desktop-ui' is valid; `uv lock --check` -> lock is current. `uv run aivony review examples/mini_paper --mock --out <tmp>` also passed.
- [x] 3.4 Run a manual native smoke test on a machine with a webview; verify the window opens on the local UI.
  - Evidence: the opt-in `test_real_native_window_opens_and_closes` passed with GTK 3 + WebKitGTK 4.1 and PyGObject available (`PYTHONPATH=/tmp/opencode/desktop-gi AIVONY_DESKTOP_SMOKE=1 uv run pytest -q tests/test_desktop.py::test_real_native_window_opens_and_closes` -> 1 passed). The venv needs the system PyGObject binding because the `desktop` extra deliberately stays limited to pywebview; the fallback covers a missing binding.

## Workflow follow-up

- Archive the change and sync the `desktop-ui` and `cli` main specs.
