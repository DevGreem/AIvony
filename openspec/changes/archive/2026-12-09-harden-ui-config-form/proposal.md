# Proposal

## Why

The Settings form and the New run form are the two places where a local user
can break a run before it starts, and both are currently easy to misread:

- The form lists every role in one flat block, so the three roles every run
  needs are indistinguishable from the optional stages that degrade gracefully.
- Provider ids can be edited or removed while the role comboboxes keep their
  original options. A role can silently keep a provider that no longer exists,
  and the only feedback arrives after pressing **Save**.
- There is no live check: a user discovers an unknown provider or a non-positive
  cap only when saving, one round trip at a time.
- The form shows `execution_policy` as if it controlled code execution, while
  the real consent is the New run switch (`--allow-exec` / `--no-exec`).
- **Enable vision** can be turned on with no configured `vision` role; the
  service refuses the run later, after the form accepted it.
- A run started from the UI inherits the CLI's `--on-too-long ask` policy when
  the process has a TTY. The service then blocks on the interactive
  `[s]top or use the deterministic [u]summary?` prompt, which the browser
  cannot answer, and the run page appears stuck in **running**.
- The header title is plain text; clicking it does nothing, which reads as a
  broken application.

## What Changes

- Add `ConfigStore.validate_document(document)` and
  `config_io.validate_document(document)`: serialize the form document with the
  existing TOML renderer, run the same loader and invariant validator as the
  CLI, and return readable problems without writing the file. Invalid documents
  return messages instead of raising; only unexpected I/O failures raise.
- Split the Roles card into **Required roles** (`classifier`, `extractor`,
  `reviewer`) and **Optional roles** (`summarizer`, `inspector`, `vision`), with
  one sentence per optional role explaining its flag and fallback.
- Refresh every role combobox (and the default-provider combobox) whenever a
  provider id changes, a provider is added, or a provider is removed. A role
  that still references an unknown provider keeps its assignment, shows
  `provider 'X' no longer exists; choose another` in its row, and is reported in
  the live panel; Save rejects it.
- Validate the current form live on every relevant change (providers, roles,
  caps, budget, roots), debounced by roughly 300 ms, and render the problems in
  a panel above the form. Warnings never block editing; Save still validates
  and writes.
- Keep every cap editable as an upper bound and add the note
  `These are maximums; the pipeline may use fewer.` Remove `execution_policy`
  from the form; it stays in Advanced TOML and the form states that it only
  feeds the plan display and that the New run switch is the real consent.
- Warn next to the New run vision switch when it is enabled and the saved
  document has no usable vision role/provider (role with provider and model,
  provider with `supports_vision`, `supports_json`, and `max_context >= 4096`).
  The switch is not blocked; without a settings backend the page says it cannot
  verify the configuration.
- Add `too_long_policy` to `RunOptions` and `ServiceFactory` and a New run
  select with only **Stop (default)** and **Deterministic summary**. The UI
  never forwards `ask`; the CLI keeps it. The `aivony ui` factory accepts and
  forwards the value to `ReviewService`.
- Render a `too_long` paper with an orange badge and, when the dossier records
  them, its `sections_not_assessed` list; the run keeps its real exit code 3.
- Turn the header **AIvony** title into a link to `/` (Runs) with the same
  visual style, marker `ui-home-link`.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. This is a UX, validation, and form-wiring hardening pass over the
existing browser UI. The change declares `skip_specs: true`.

## Impact

- `src/aivony/service/config_io.py` (`validate_document`, shared loader helper).
- `src/aivony/ui/state.py` (`ConfigStore.validate_document`, `RunOptions`,
  `ServiceFactory`, vision predicate, `PaperView.sections_not_assessed`).
- `src/aivony/ui/screens.py` (Settings form, live panel, New run select and
  vision warning, too-long paper rendering, header home link).
- `src/aivony/cli/main.py` (only the `ui` service factory: one new keyword).
- `tests/test_config_io.py`, `tests/test_ui_config.py`, `tests/test_ui_pages.py`,
  `tests/test_ui_cli.py`, `tests/test_ui_state.py`.
- `README.md`, `openspec/changes/harden-ui-config-form/`.
- No change to the pipeline, dossier schema, store, CLI flags, or exit codes.
  The mock dossier stays byte-identical.

## Sequencing

- Depends on the wave-2 integration branch: browser UI, run history, structured
  configuration form, vision, sandbox, and resolver.
- Blocks: none. It hardens the existing form instead of adding a capability.
