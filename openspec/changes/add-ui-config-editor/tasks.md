# Tasks

## 1. Configuration backend

- [x] 1.1 Add `src/aivony/service/config_io.py` with the resolved path
  (`AIVONY_CONFIG` then `~/.aivony/config.toml`), a text reader that falls back
  to the shipped example or the default document when the file is absent, and a
  `ConfigStore` class that implements the UI protocol; verify path precedence
  and the missing-file text. (evidence: `service/config_io.py`
  `resolve_config_file`/`load_config_text`; `tests/test_config_io.py` path and
  missing-file tests.)
- [x] 1.2 Add parse/validate helpers that reuse `load_app_config` and
  `validate_app_config`, so the UI accepts exactly what the CLI accepts; verify
  a valid document, invalid TOML, an unknown role provider, and a bad cap.
  (evidence: `parse_config_text` in `service/config_io.py`;
  `tests/test_config_io.py` parse tests.)
- [x] 1.3 Add a canonical TOML writer for `AppConfig`: root scalars, `[caps]`,
  `[budget]`, `[roles.<role>]`, and `[[providers]]` with every non-`None` field;
  verify a full round-trip, including a new optional provider field and a new
  root boolean. (evidence: `config_to_toml` in `service/config_io.py`;
  `tests/test_config_io.py` round-trip tests.)
- [x] 1.4 Add atomic save with parent `0700`, temporary sibling, file `0600`,
  and `os.replace`; verify the mode, the replacement, and that a failed parse or
  write leaves the previous bytes intact. (evidence: `DefaultConfigStore.save_text`
  in `service/config_io.py`; `tests/test_config_io.py` save/mode/rollback tests.)
- [x] 1.5 Add import (validate then save), export (canonical text without
  reading the environment), and reset (timestamped `0600` backup then the
  shipped example, with the default document as fallback); verify each path.
  (evidence: `import_text`/`export_text`/`reset` in `service/config_io.py`;
  `tests/test_config_io.py` import/export/reset tests.)
- [x] 1.6 Map failures to `ConfigError` with problem, cause, and fix; verify
  the UI can render them without a traceback or a key. (evidence:
  `_failure` in `service/config_io.py`; `tests/test_config_io.py`
  `test_config_error_carries_problem_cause_and_fix`.)
- [x] 1.7 Add `tests/test_config_io.py` for all of the above; no network, no
  NiceGUI. (evidence: `tests/test_config_io.py`, 18 tests, no network or
  NiceGUI imports.)

## 2. Settings screen

- [x] 2.1 Add a `ConfigStore` protocol to `src/aivony/ui/state.py` using only
  strings and the problem/cause/fix shape; keep the module free of service,
  store, parser, reviewer, and validator imports. (evidence: `ui/state.py`
  `ConfigStore`; `tests/test_ui_imports.py` and `tests/test_ui_state.py`.)
- [x] 2.2 Extend `run_ui(..., config_store=None)` and the `UiRunner` protocol;
  a missing store renders a clear "settings backend not available" state
  instead of failing the server. (evidence: `ui/app.py`, `ui/__init__.py`,
  `tests/test_ui_app.py`, `tests/test_ui_config.py`.)
- [x] 2.3 Add the Settings page: TOML editor, resolved path, read-only summary
  of providers/roles/caps/budget/roots/toggles, Save, Validate, Import, Export,
  Reset (confirmation), and Load example (preview only); show success and
  problem/cause/fix errors. (evidence: `ui/screens.py`, `build_config_summary`
  in `ui/state.py`, `tests/test_ui_config.py`.)
- [x] 2.4 Add a header link to Settings on every page; keep the existing runs,
  new-run, run, and dossier pages unchanged. (evidence: `_header` in
  `ui/screens.py`; `tests/test_ui_config.py` header test.)
- [x] 2.5 In `cli/main.py`, construct the real store for `aivony ui` and make
  the service factory reload `load_app_config()` on every run; verify a saved
  change is used by the next run without a restart. (evidence: `ui_command`
  and `_load_config_store`; `tests/test_ui_cli.py` reload and injection tests.)
- [x] 2.6 Add `tests/test_ui_config.py` with a fake store covering save,
  invalid input, import, export, reset confirmation, load example, and the
  missing-store state; skip without NiceGUI. (evidence:
  `tests/test_ui_config.py`, 11 tests.)
- [x] 2.7 Verify the core suite and the import-boundary test still pass without
  NiceGUI; the UI package must import no service module. (evidence: full suite
  and `tests/test_ui_imports.py` pass with and without the `ui` extra.)

## 3. Documentation

- [x] 3.1 Update `README.md` with the Settings screen, the resolved file path,
  save/import/export/reset behavior, the backup name, and the rule that keys
  remain environment variables. (evidence: `README.md` "Settings" subsection
  and the updated limitations.)
- [ ] 3.2 Verify the documented commands (`uv sync --extra ui`, `aivony ui`,
  `aivony desktop`) still work.

## 4. Verification and integration

- [ ] 4.1 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and
  `uv run openspec validate add-ui-config-editor --strict`; verify all pass.
- [ ] 4.2 Run the NiceGUI page tests with the optional extra installed and the
  core suite without it; verify the skips are the only difference.
- [ ] 4.3 Manual smoke on a temporary config: save a valid edit, reload, export,
  import the exported text, reset with backup, and confirm the next run uses the
  saved configuration.
- [ ] 4.4 Verify no key value, competition data, or full paper text is written
  by the screen or its tests.

## Workflow follow-up

- Sync the `ui-config-editor` capability into the main specs when the change is
  archived, after `add-browser-ui` is synced. Do not archive before the user
  approves.
