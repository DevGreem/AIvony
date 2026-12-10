# Tasks

## 1. Validate a document without writing

- [x] 1.1 Add `validate_document(document)` to `ConfigStore` and
  `DefaultConfigStore`; implement it in `service/config_io.py` by rendering the
  mapping with `document_to_toml` and running the shared temporary-file loader
  plus `validate_app_config`. Invalid documents return messages; only unexpected
  I/O raises.
- [x] 1.2 Covered by
  `tests/test_config_io.py::test_validate_document_returns_no_problems_and_does_not_write`,
  `::test_validate_document_reports_an_unknown_role_provider`,
  `::test_validate_document_reports_a_non_positive_cap`,
  `::test_validate_document_reports_a_bad_section_shape`, and the
  `DefaultConfigStore` delegation assertion in `::test_default_config_store_delegates`.

## 2. Required and optional roles

- [x] 2.1 Split the Roles card into **Required roles** (`classifier`,
  `extractor`, `reviewer`) and **Optional roles** (`summarizer`, `inspector`,
  `vision`) with a fallback sentence per optional role, in
  `src/aivony/ui/screens.py`.
- [x] 2.2 Covered by
  `tests/test_ui_config.py::test_roles_are_split_into_required_and_optional_sections`.

## 3. Live role options and stale-provider warnings

- [x] 3.1 Refresh every role combobox and the default-provider combobox when a
  provider id changes, a provider is added, or a provider is removed. Keep the
  role's intended provider id in `role_values` when NiceGUI drops it from the
  options; show `provider 'X' no longer exists; choose another` in the row and
  report the unknown provider in the live panel.
- [x] 3.2 Covered by
  `tests/test_ui_config.py::test_removing_a_provider_updates_role_options_and_warns`
  (options lose the removed id, the value survives, the warning and live problem
  appear, nothing is saved) and
  `::test_adding_a_provider_updates_the_role_options`.

## 4. Live validation panel

- [x] 4.1 Validate on provider/role/cap/budget/root changes with one persistent
  recurring timer (`ui.timer(0.3, ..., active=False)`) in a stable hidden
  holder. `schedule` marks a pending flag and activates it; the tick validates,
  updates the panel, and deactivates itself. No handler creates or deletes a
  timer element.
- [x] 4.2 Covered by
  `tests/test_ui_config.py::test_live_validation_reports_a_non_positive_cap_without_saving`,
  the live-problem assertion in
  `::test_removing_a_provider_updates_role_options_and_warns`,
  `::test_repeated_provider_and_role_edits_keep_the_live_timer_healthy`
  (several provider/role/cap edits with a completed debounce window in between;
  the NiceGUI exception handler collects nothing and the panel updates), and
  `::test_provider_field_edits_trigger_live_validation` (adding a provider and
  typing id → base_url → api_key_env clears the stale missing-field warning;
  later tier, api_key_env, max_context, and supports_tools edits each run the
  validator again).

## 5. Honest caps and execution policy

- [x] 5.1 Keep all seven caps editable and label the card
  `These are maximums; the pipeline may use fewer.`
- [x] 5.2 Remove `execution_policy` from the Form; state that it stays in
  Advanced TOML, only feeds plan display, and that the New run switch is the
  real consent. Preserve the saved value in `collect_document()`.
- [x] 5.3 Covered by
  `tests/test_ui_config.py::test_all_caps_stay_editable_and_execution_policy_leaves_the_form`
  and the no-Form-marker assertion in
  `::test_settings_page_renders_the_structured_form`.

## 6. New run vision warning

- [x] 6.1 Add `state.vision_configuration_problem(document)` mirroring
  `preflight.vision_available` (role, provider, model, `supports_vision`,
  `supports_json`, `max_context >= 4096`). The New run switch reads
  `config_store.load_document()` only when enabled, shows the canonical warning
  plus the reason, and says it cannot verify the configuration without a store.
  The switch is not blocked.
- [x] 6.2 Covered by
  `tests/test_ui_config.py::test_new_run_warns_when_vision_has_no_configured_role`,
  `::test_new_run_stays_quiet_when_vision_is_ready`,
  `::test_new_run_warns_when_vision_provider_is_too_small`,
  `::test_new_run_says_vision_cannot_be_verified_without_a_store`, and the pure
  predicate tests in `tests/test_ui_state.py`.

## 7. UI too-long policy

- [x] 7.1 Add `too_long_policy: str = "stop"` to `RunOptions` and
  `ServiceFactory`; add the New run select with only `stop` and `summarize`
  (`_ui_too_long_policy` maps unknown values to `stop`, never `ask`). Forward it
  from the form and from the `aivony ui` factory to `ReviewService`.
- [x] 7.2 Covered by
  `tests/test_ui_pages.py::test_new_run_too_long_policy_defaults_to_stop_and_forwards_both_choices`,
  `tests/test_ui_cli.py::test_factory_forwards_execution_vision_and_resolution`,
  and the `RunOptions` default in `tests/test_ui_state.py`.

## 8. Too-long run rendering

- [x] 8.1 Add an orange `too_long` badge and read
  `sections_not_assessed` from the published dossier into
  `PaperView.sections_not_assessed`; render `Sections not assessed: ...` in the
  paper card. The run keeps its real exit code 3.
- [x] 8.2 Covered by
  `tests/test_ui_pages.py::test_too_long_paper_is_rendered_with_its_unassessed_sections`.

## 9. Header home link

- [x] 9.1 Render the **AIvony** header title as `ui.link("AIvony", "/")` with
  `text-xl font-bold text-white no-underline` and marker `ui-home-link`.
- [x] 9.2 Covered by
  `tests/test_ui_config.py::test_header_title_links_back_to_runs` (element text,
  `href == "/"`, and navigation back to Runs).

## 10. Documentation

- [x] 10.1 Update `README.md` with required/optional roles, live validation, the
  preserved stale role, the caps maximum note, `execution_policy`, the vision
  warning, the UI too-long select, the too-long paper rendering, and the header
  home link.
- [x] 10.2 Record the decisions in
  `openspec/changes/harden-ui-config-form/{proposal,design,tasks}.md` with
  `skip_specs: true`.

## 11. Verification

- [x] 11.1 `uv sync --extra dev && uv run pytest -q` passes without the UI extra
  (925 passed, 63 skipped: the NiceGUI and desktop suites skip by design).
- [x] 11.2 `uv sync --extra dev --extra ui && uv run pytest -q` passes (985
  passed, 3 skipped at the time of writing; only the desktop smoke/native-window
  tests skip).
- [x] 11.3 `uv run ruff check .` passes.
- [x] 11.4 `uv run pyright` reports 0 errors.
- [x] 11.5 `uv run openspec validate harden-ui-config-form --strict` and
  `uv run openspec validate --all --strict` pass.
- [x] 11.6 `uv run aivony review examples/mini_paper --mock --out "$OUT"` still
  publishes a `dossier.json` and `dossier.md` byte-identical to
  `examples/expected_out/`.
