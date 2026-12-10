# Design

## Context

The browser UI (`aivony ui`) and the native shell (`aivony desktop`) share one
NiceGUI server. The Settings page renders a structured document and calls the
injected `ConfigStore`; the New run page collects `RunOptions` and calls the
injected `ServiceFactory`; the service factory in `aivony/cli/main.py` builds
`ReviewService` from the configuration on disk. The UI never imports the
pipeline or the store, and the core install must keep working without NiceGUI.

`ReviewService` already accepts `too_long_policy` ("ask", "stop", "summarize")
and defaults to "stop" when no value is passed. The CLI sets "ask" from
`--on-too-long`; with a TTY it resolves ask through a stdin prompt. That is the
right CLI behaviour and the wrong browser behaviour.

## Goals / Non-Goals

**Goals:**

- Make required and optional roles obvious and keep the optional fallbacks
  honest.
- Keep role comboboxes in sync with provider edits without silently dropping a
  role assignment.
- Show configuration problems before Save, without blocking editing.
- Tell the truth about caps (upper bounds) and `execution_policy` (plan display
  only; the New run switch grants consent).
- Warn when vision is enabled without a usable saved configuration.
- Never let a UI run enter the interactive too-long prompt; offer stop and
  deterministic summary only.
- Render a too-long paper with its real status and unassessed sections.
- Make the header title a reliable way back to Runs.

**Non-Goals:**

- Changing the review pipeline, the dossier schema, the store, the CLI review
  flags, the preflight checks, or the exit-code contract.
- Adding a progress stream, a new screen, or a new capability.
- Making the live validation authoritative: Save and the real preflight still
  decide.
- Removing `ask` from the CLI; it remains available where a terminal exists.

## Decisions

### D1. Live validation reuses the CLI loader without writing

`config_io.validate_document(document)` renders the mapping with
`document_to_toml`, loads it through the existing private temporary-file helper
(`load_app_config`), and returns `validate_app_config(config)`. `parse_config_text`
uses the same helper, so the browser and the CLI accept exactly the same
documents. A shape error (for example `caps = "nope"`) becomes one readable
problem; a TOML serialization failure becomes a problem too. The function does
not write the resolved configuration path. `DefaultConfigStore` forwards the
call and the `ConfigStore` protocol gains it.

### D2. Two role sections with explicit fallbacks

The form renders **Required roles** first (`classifier`, `extractor`,
`reviewer`) and **Optional roles** second (`summarizer`, `inspector`, `vision`).
Each optional row carries one sentence: deterministic prose without
`summarizer`, `supports_tools` + `--allow-exec` for `inspector`, and
`supports_vision` + `--vision` for `vision`. The rows and widgets stay identical
between the two sections; only the headings and notes differ.

### D3. Live role options with a preserved stale value

NiceGUI clears a select value that is no longer in its option list. A provider
removal must not clear a role assignment silently, so the screen keeps the
intended provider id in a `role_values` shadow mapping:

- `refresh_provider_choices()` replaces every role select's options with the
  current provider ids (and the default select keeps its current value as an
  extra option via the existing `_provider_options`).
- When a role's select value is dropped because the provider is gone,
  `role_values[role]` still holds the old id, the row shows
  `provider 'X' no longer exists; choose another`, and `collect_document()` and
  `validate_document()` still see the assignment. Save therefore rejects the
  unknown provider instead of saving a silently erased role.
- A genuine user change to a role select updates `role_values[role]`;
  `refresh_state` suppresses that update while the option refresh coerces the
  widget to `None`.

### D4. Debounced live validation with one persistent timer

Every widget except the role selects is wired to `schedule_live_validation`,
which marks a `pending` flag and activates the single debounce timer; role
selects refresh their warnings immediately and then do the same. Every provider
field that contributes to the document (`base_url`, `api_key_env`, `tier`,
`max_context`, `max_output_tokens`, the `supports_*` switches, and the optional
rate limits) schedules the same check; only the provider `id` uses
`on_provider_change`, which refreshes the role comboboxes and then schedules.
Root fields, toggles, role models, caps, and budget fields are all wired through
the widget loop. The page creates exactly one recurring
`ui.timer(0.3, on_live_tick, active=False)` in a hidden, stable holder outside
`form_holder`, because handlers run in the sender's slot and a provider card can
be deleted. The tick validates only when the flag is set, updates the panel, and
deactivates itself; `schedule` and `cancel` never create or delete timer
elements. A one-shot timer was the first implementation, but NiceGUI removes it
from its parent after the run, so a later `delete()` on the stored reference
raised `ValueError: list.remove(x): x not in list` on the next edit. The panel
shows either `The current form is valid.` or `Fix these before saving:` plus the
problem list. `collect_document()` errors (`_ConfigFormError`) are shown as
problems too. Rendering a fresh form runs one immediate validation. Warnings
never disable widgets; Save keeps its existing store validation.

### D5. Caps are maximums; execution policy is not consent

All seven caps stay editable numeric fields. The card says
`These are maximums; the pipeline may use fewer.` This stays true even after the
other branch wires the remaining caps, so no cap is hidden or marked
"not applied". `execution_policy` leaves the form entirely: it remains in
Advanced TOML, the form explains that it only feeds the plan display, and the
real consent is the New run switch (`execution_consent="allowed"` /
`"disabled"`). `collect_document()` preserves the saved `execution_policy` value
when it builds the edited mapping so a form save never resets it.

### D6. Vision warning reads the saved document

`state.vision_configuration_problem(document)` mirrors
`preflight.vision_available`: the `vision` role needs a non-empty `provider_id`
and `model`, and the named provider needs `supports_vision`, JSON output
(documented default true), and `max_context >= 4096`. The New run switch calls
`config_store.load_document()` only when it is turned on and renders the
canonical warning plus the specific reason. The switch is never blocked and the
real preflight still decides. Without a store the page says it cannot verify the
configuration instead of guessing. The check uses the saved document; unsaved
Settings edits do not affect it, which the note under the switch states.

### D7. The browser never uses the interactive too-long policy

`RunOptions` and `ServiceFactory` gain `too_long_policy: str = "stop"`. The New
run select offers only `Stop (default)` and `Deterministic summary` and
`_ui_too_long_policy()` maps anything else to `"stop"`; `"ask"` is never offered
or forwarded. The `aivony ui` factory accepts the keyword and passes it to
`ReviewService`, so a browser run cannot inherit the CLI's TTY prompt. The CLI
review command keeps `--on-too-long ask`; only the UI path is constrained.

`ReviewService` already records `too_long` in `PaperResult.status` and returns
exit code 3. The UI adds the orange `too_long` badge and reads
`sections_not_assessed` from the published `dossier.json` into
`PaperView.sections_not_assessed`; the paper card renders
`Sections not assessed: ...` when the dossier records any. The run summary
keeps the real exit code and status; no timer can leave the page stuck once
`start()` returns.

### D8. The header title is a home link

The shared header renders `ui.link("AIvony", "/")` with
`text-xl font-bold text-white no-underline` and marker `ui-home-link`. The
visual style matches the previous label; the only change is that it navigates.

### D9. Documentation and tests are part of the change

The README documents required/optional roles, live validation, the preserved
stale role, the caps note, `execution_policy`, the vision warning, the too-long
select, and the too-long rendering. The offline tests cover the pure validator,
the fake `FakeConfigStore` live checks, the NiceGUI page behaviour (including
the header link), the CLI factory, and the `RunOptions` defaults.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| Live validation writes a temporary file for every check | 300 ms debounce; the temp file is private, short-lived, and never the resolved config path |
| A stale role value could be lost when options are refreshed | `role_values` keeps it and Save/live validation report the unknown provider; a test asserts the value survives a removal |
| The timer could be created in a deleted card slot | One recurring timer lives in a hidden holder outside the form; `schedule`/`cancel` only toggle its flag and active state, and provider removal calls the handler before deleting its card |
| A UI run could still block on `ask` through another path | The select has no ask option, `_ui_too_long_policy` maps unknown values to stop, and the factory test asserts the forwarded values |
| The vision warning could drift from preflight | The predicate mirrors `vision_available` and the constant is documented as a copy; preflight remains authoritative |
| `PaperView` gains a field | It has a default empty tuple, so any direct construction keeps working |

## Migration

No migration. The configuration format and the CLI do not change. A saved
document keeps `execution_policy` and every cap; the form only stops editing
`execution_policy` in place.
