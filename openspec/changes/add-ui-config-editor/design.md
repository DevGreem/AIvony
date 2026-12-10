# Design

## Context

`src/aivony/service/config.py` loads, expands, and validates a TOML file but has
no writer. `src/aivony/ui/screens.py` has a read-only settings description; the
new-run form closes over the configuration loaded when `aivony ui` starts. The
configuration file never contains secrets: every provider names the environment
variable that holds its key through `api_key_env`. `config.example.toml` is the
documented starting point.

See `proposal.md` for motivation and `docs/design/aivony.md` §11.

## Goals / Non-Goals

**Goals:**

- Let a user view, edit, validate, save, import, export, and reset the
  configuration from the local UI.
- Never expose a key value; edit only the file that holds environment-variable
  names.
- Keep the UI a thin shell: the configuration backend is injected, not imported.
- Make a saved change effective on the next run without restarting the server.
- Fail safely: invalid input changes nothing and reports problem/cause/fix.

**Non-Goals:**

- A pixel-perfect dynamic form for every provider field.
- Multi-user configuration, profiles, or remote configuration.
- Storing keys in the configuration file or the browser.
- Changing the review pipeline, schema, policy, or CLI exit codes.
- A settings screen that edits dossiers or run artifacts.

## Decisions

### D1. A structured form with an advanced TOML view

The Settings screen has two views over the same document:

- **Form** (default): root paths and toggles, provider cards with add/remove
  (id, base URL, key env name, tier combobox, context/output numbers, capability
  switches, optional rate limits), a role-to-provider combobox plus a model
  field for every role, numeric caps, and numeric budget fields. Buttons:
  Save, Reset, Load example, Import, Export, and Add provider.
- **Advanced TOML**: the full document in a text area, for fields the form does
  not expose or for copy/paste between machines.

The form builds a document mapping; the backend merges it over the current
document (preserving unknown keys), validates with the same loader and
validator as the CLI, and writes it atomically. Switching views reloads the
other from the saved document. The structured form is the human-friendly path;
the TOML view keeps every current and future field reachable without a fragile
bespoke widget for every optional key.

The `ConfigStore` protocol grows document-level methods (`load_document`,
`example_document`, `save_document`, `export_document`) in addition to the text
methods, so the UI never imports the service layer and the backend owns TOML
serialization and validation.

Alternative considered: a TOML-only editor. Rejected after user testing: a plain
textarea is not usable for a non-technical reviewer, and the common fields
(providers, roles, caps, budget) are stable enough for a form.

### D2. The backend is injected into the UI

`ui/state.py` defines a `ConfigStore` protocol using only strings and the
problem/cause/fix shape. `ui/app.py` accepts an optional `config_store` and
passes it to the Settings page. `cli/main.py` constructs the real store from
`aivony.service.config_io`. The UI package keeps importing no service, store,
parser, reviewer, or validator module, so the import-boundary test remains
valid.

### D3. One resolved path, atomic writes, private permissions

`config_io` resolves the path exactly like the CLI: an explicit argument, then
`AIVONY_CONFIG`, then `~/.aivony/config.toml`. The UI never receives an
arbitrary path from the browser; it always reads and writes that resolved path.
Writes create the parent directory with `0700`, write a temporary sibling, set
`0600`, and `os.replace` it. A failed parse or write leaves the old file
untouched. The reset backup is a timestamped sibling with `0600`.

### D4. Import validates first, export canonicalizes, reset backs up

- **Save**: parse and validate the text; write only after both pass.
- **Import**: read the uploaded TOML into the text area, then run the same
  validate-and-save path. The file is not selected by a browser path; the
  upload content is the input.
- **Export**: parse and validate the current text, then download a canonical
  TOML document of the effective configuration. Export never reads the
  environment, so it cannot leak a key value.
- **Reset**: copy the current file to `<name>.bak-<UTC timestamp>` (mode 0600),
  then write the shipped `config.example.toml`. If the example is missing, write
  the default `AppConfig()` document. A confirmation dialog is required. The
  screen also offers a non-destructive "Load example" preview that fills the
  editor without writing.
- The canonical writer emits root scalars, `[caps]`, `[budget]`, `[roles.<role>]`,
  and `[[providers]]` with every non-`None` field. New scalar root fields and
  new provider fields are included by iterating the Pydantic model dump, so a
  later resolver/vision field does not silently disappear on save.

### D5. The next run uses the new configuration

The `aivony ui` factory currently closes over the configuration loaded at
startup. It must load the effective configuration on each factory call instead,
so a save/import/reset affects the next run without restarting the server. The
Settings screen reports "saved; the next run uses this configuration". This does
not change how a running review uses its manifest.

### D6. Secrets are out of scope by construction

The configuration schema contains no key value. The screen shows provider
`api_key_env` names, never environment values. Export and debug do not read the
environment. Error views use problem/cause/fix and never echo a key or a paper
body. The Settings page is served under the existing localhost token and `Host`
middleware like every other page.

### D7. Tests are offline and layered

- Backend tests: path precedence, valid/invalid TOML, atomic write and mode,
  import, export round-trip, reset backup, failed write leaving the old file,
  and a generic-field round-trip.
- UI tests: the Settings page with a fake `ConfigStore` (save, invalid error,
  import, export, reset confirmation, load example) under the existing NiceGUI
  user simulation; skip when the `ui` extra is absent.
- The core suite keeps passing without NiceGUI; the page tests skip.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A malformed edit breaks the CLI configuration. | Validate with the CLI loader before any write; write atomically; keep the old file on failure. |
| A user expects a key field. | The screen explains that keys are environment variables and shows only `api_key_env`. |
| A saved file is world-readable. | `0600` file and `0700` parent; backup also `0600`. |
| A future field disappears on save. | Canonical writer iterates the model dump for root scalars and provider fields; round-trip test. |
| The UI imports the service layer. | `ConfigStore` protocol in `ui/state.py`; the CLI injects the real store; import-boundary test. |
| Reset destroys a hand-edited file. | Confirmation dialog plus timestamped backup; "Load example" preview is non-destructive. |
| A running server keeps the old config. | The factory reloads per run; the screen says the next run uses the saved values. |
| The TOML editor is not friendly enough. | The structured preview and validation messages make the effective values visible; a form can be added later without changing the contract. |

## Migration Plan

Additive. No database or schema migration. The configuration file format is
unchanged. Rollback removes the Settings page, the backend module, and the
`config_store` argument; the read-only settings text and the CLI remain.

## Open Questions

None. The reset target (shipped example, with a default fallback) and the
editor shape (TOML text plus preview) are fixed by this design.
