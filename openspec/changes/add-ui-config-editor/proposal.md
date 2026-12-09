# Proposal

## Why

The browser UI can start runs and inspect dossiers, but its settings screen is
read-only. The provider registry, role assignments, caps, budget, roots, and
toggles live only in a TOML file that a user must find and edit by hand.
Importing an existing configuration, exporting the effective one, and
recovering from a bad edit are also missing. That is the main usability gap in
the local app and the first thing a new user hits after the offline demo.

## What Changes

- Add an editable **Settings** screen to the browser UI. Its primary editor is a
  structured form: root paths and toggles, provider cards with add/remove,
  role-to-provider comboboxes with model fields, and numeric caps/budget
  fields. The raw TOML editor remains available as an **Advanced** view. The
  screen validates, saves, imports a TOML file, exports the effective
  configuration, and resets to the shipped example.
- Save and import MUST validate with the same loader and validation used by the
  CLI, write atomically, and create the file with mode `0600`. Invalid input
  MUST change nothing and MUST report problem, cause, and fix.
- Export MUST produce a canonical TOML document of the effective configuration.
  It MUST contain no secret: keys are environment variables named by
  `api_key_env`, never values.
- Reset MUST back up the current file to a timestamped sibling and then restore
  the shipped `config.example.toml` (or the default configuration when the
  example is absent).
- The screen MUST show the resolved configuration path, the effective
  providers/roles/caps/budget/toggles, and the validation result. It MUST NOT
  display, log, or persist a key.
- The UI keeps its service-only boundary: the configuration backend is injected
  into the UI; the UI package imports no store, parser, reviewer, validator, or
  service module.
- The new-run form MUST reload the configuration after a save, import, or reset
  so the next run uses the new values.
- Add offline tests for the backend and the Settings page, including invalid
  TOML, a successful save, export without secrets, import, reset with backup,
  and a failed write that leaves the previous file intact.

## Capabilities

### New Capabilities

- `ui-config-editor`: the editable Settings screen, the configuration backend,
  path resolution, validation, atomic writes, import/export/reset semantics,
  the service-only boundary, and the no-secrets rule.

### Modified Capabilities

None. The active `add-browser-ui` change defines a read-only settings screen;
this change is sequenced after it and supersedes that screen. No requirement in
`openspec/specs/**` changes, and the CLI contract is unchanged: `aivony ui` and
`aivony desktop` keep their flags and exit codes.

## Impact

- `src/aivony/service/config_io.py` (new): path resolution, TOML read/write,
  canonical export, atomic save, import, reset, backup, and `ConfigError`
  mapping.
- `src/aivony/ui/state.py` (a `ConfigStore` protocol only), `src/aivony/ui/screens.py`
  (the Settings page), `src/aivony/ui/app.py` (`run_ui(..., config_store=...)`),
  `src/aivony/ui/__init__.py` (runner protocol).
- `src/aivony/cli/main.py`: construct the real `ConfigStore` for `ui` and make
  the service factory reload the configuration per run.
- `tests/test_config_io.py` (new), `tests/test_ui_config.py` (new), and small
  updates to `tests/test_ui_pages.py`/`tests/test_ui_app.py` for the optional
  `config_store` argument.
- `README.md`: Settings screen, import/export/reset, file location, and the
  no-secrets rule.
- No change to the dossier schema, policy matrix, review pipeline, store schema,
  or exit codes. The desktop shell inherits the screen because it starts
  `aivony ui`.

## Sequencing

- Priority: P1; usability, not a graded artifact.
- Depends on: `add-browser-ui` for the local server and pages.
- Blocks: none. It is independent of the review pipeline and can be developed
  in parallel with the resolver and final calibration.
