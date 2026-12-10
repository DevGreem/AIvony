# Tasks

All tasks are complete on `feat/ui-refresh-final`. Evidence is the branch's test
suite, ruff, pyright, the OpenSpec validation, and the screenshot/review passes.

## 1. Behavior-preserving split (foundation)

- [x] 1.1 Create `src/aivony/ui/pages/__init__.py` and move each route from
  `screens.py` into `pages/runs.py`, `pages/new_run.py`, `pages/run.py`,
  `pages/dossier.py`, and `pages/settings.py`; export one `register_*` function
  per page.
- [x] 1.2 Leave `screens.py` with only `build_pages`, which installs the theme and
  calls the five registrars; keep the routes and `ui-*` markers unchanged.
- [x] 1.3 Move shared helpers that are not replaced yet into `pages/common.py`;
  the integration removes the unused ones.
- [x] 1.4 Split `tests/test_ui_pages.py` into `tests/ui_fakes.py` plus one
  `tests/test_ui_page_*.py` per page, keeping the current assertions.
- [x] 1.5 Verify the split: `pytest`, `ruff`, `pyright`, and
  `openspec validate improve-ui-experience --strict` pass.

## 2. Design system and view model (foundation)

- [x] 2.1 Add `format.py` with `humanize_token`, `status_label`, `verdict_label`,
  `format_timestamp`, `relative_time`, `date_group`, `pluralize`, and
  `shorten_path`; add `tests/test_ui_format.py`.
- [x] 2.2 Add `theme.py` with the light/dark palette, Quasar colors, CSS
  variables, article/table/focus/print rules, `install`, `status_color`, and
  `verdict_color`.
- [x] 2.3 Add `components.py` with the header, page heading, section card,
  status/verdict badge, metric, empty state, alert, copy button, and
  `article_markdown`; add `tests/test_ui_components.py`.
- [x] 2.4 Add `paper_widgets.py` with the shared paper identity, actions, checks,
  execution dialog, reasoning panel, raw JSON, and validation widgets.
- [x] 2.5 Add `DossierSummaryView`, `build_dossier_summary`, and
  `PaperView.summary`; cover normal, empty, extra verdict, degraded parse, and
  missing/malformed JSON.
- [x] 2.6 Verify no UI module imports the store, parser, reviewer, validator, or
  pipeline, and `format.py` imports no NiceGUI.

## 3. Runs page

- [x] 3.1 Add summary metrics (runs, papers, complete, needs attention).
- [x] 3.2 Add search, status filter, sort, and date groups; keep the session and
  history distinction.
- [x] 3.3 Add compact run cards with a humanized status, formatted time, paper
  count, shortened path, and a primary Open run action.
- [x] 3.4 Add contextual empty states for no runs and no filter matches.
- [x] 3.5 Cover metrics, filtering, sorting, grouping, human labels, the empty
  states, and the run-name/duration display in `tests/test_ui_page_runs.py`.

## 4. New run page

- [x] 4.1 Group the form into Source, Mode, Capabilities, and Output; add the
  `Use examples/mini_paper` action and helper copy.
- [x] 4.2 Add the output-path preview from the configured out root and the
  output field without creating a directory or calling `resolve_out`.
- [x] 4.3 Move execution, vision, and resolution into the Capabilities
  expansion and keep their warnings.
- [x] 4.4 Add the primary Start run button with a busy state and form errors as
  problem/cause/fix alerts.
- [x] 4.5 Preserve the optional run name and its validation/payload.
- [x] 4.6 Cover the sections, preview, busy state, form errors, run name, and
  unchanged service payload in `tests/test_ui_page_new_run.py`.

## 5. Run page

- [x] 5.1 Build the run header with humanized status, formatted start time,
  copyable output path, exit code, paper count, cache-hit state, and run elapsed
  time.
- [x] 5.2 Show the stopped-by-user state and the partial result without an error
  card.
- [x] 5.3 Add the per-paper at-a-glance card (recommendation, confidence, claim
  count, verdict counts) and degrade honestly when unavailable.
- [x] 5.4 Make Open dossier primary, use the English Execution results dialog,
  humanize paper errors, and keep the raw JSON collapsed.
- [x] 5.5 Render Index, Collection summary, Run log, and Debug as tabs with
  explicit not-available states.
- [x] 5.6 Keep the live reasoning append-only panel, the Stop run button, and the
  stable scroll behavior.
- [x] 5.7 Show the legacy badge and `Exit code: not recorded` for history runs
  without a run log; never label a `not_assessed` summary as a failure.
- [x] 5.8 Cover the header, at-a-glance, artifacts, execution label, stopped
  state, live controls, legacy labels, and failure semantics in
  `tests/test_ui_page_run.py`.

## 6. Dossier page

- [x] 6.1 Add the sticky toolbar with back, paper id, status pills, Copy
  dossier, and Print.
- [x] 6.2 Hide Copy and Print when the Markdown is missing; show a short
  unavailable note.
- [x] 6.3 Add the at-a-glance card from `PaperView.summary`.
- [x] 6.4 Render the Markdown with `.aivony-article` typography and
  `.aivony-scroll` tables; keep escaped/sanitized rendering.
- [x] 6.5 Add print CSS that hides the chrome and expands the article.
- [x] 6.6 Keep raw JSON, validation, checks, executions, and reasoning read-only
  and collapsed.
- [x] 6.7 Cover the toolbar, glance, article classes, print/copy actions, the
  missing-Markdown state, and the script-tag safety test in
  `tests/test_ui_page_dossier.py`.

## 7. Settings page

- [x] 7.1 Add the configuration-path card with a copy action and the compact
  live-validation alert.
- [x] 7.2 Group roots and roles in responsive grids; move each provider's rate
  limits into a `Rate limits` expansion.
- [x] 7.3 Add the provider API-format select and its Anthropic note.
- [x] 7.4 Put caps and budget in a collapsible `Limits & budget` card.
- [x] 7.5 Add the sticky action bar, the dirty-state indicator, and the action
  hierarchy without changing save/import/export/reset or the no-secrets rule.
- [x] 7.6 Guard the Form/Advanced transition so the inactive view's edits are
  not silently discarded; an invalid form does not close the Advanced tab.
- [x] 7.7 Cover the sections, dirty state, provider limits, API format, and the
  cross-view guards in `tests/test_ui_config.py` and
  `tests/test_ui_page_settings.py`.

## 8. Integration and documentation

- [x] 8.1 Merge the foundation branches into `feat/ui-refresh-base`; the full
  suite passes before page work.
- [x] 8.2 Merge the five page branches into `feat/ui-refresh`.
- [x] 8.3 Remove the unused `pages/common.py` helpers and leave `screens.py` as
  the thin registrar with `theme.install`.
- [x] 8.4 Update `README.md` and `docs/design/aivony.md` for the refreshed
  screens, human labels, dark mode, print/copy, output preview, and Settings.
- [x] 8.5 Integrate with `features` (`cd2fe3f`) preserving run names, elapsed
  times, provider API format, table scrolling, and dossier rendering.
- [x] 8.6 Run `pytest -q`, `ruff check .`, `pyright`, and
  `openspec validate improve-ui-experience --strict`.

## 9. Verification and review

- [x] 9.1 Capture Runs, New run, Settings, Run, and Dossier in light and dark
  mode against the real published runs.
- [x] 9.2 Verify filters, sort, preview, copy, print, dark-mode persistence, the
  run status, table width, and the Settings guards in the running app.
- [x] 9.3 Reviewer audit: no boundary violations and no blockers; the remaining
  minors are recorded below.
- [x] 9.4 Web tester re-check: the three original grave defects are closed.

## Known limitations

- The collection `index.md`, `dossier.md`, and `collection_summary.md` are
  published artifacts and are rendered verbatim; a renderer pass, not the UI,
  would be needed to humanize machine tokens inside those Markdown tables.
- The Advanced TOML → Form direction is guarded against data loss but does not
  re-render the form from arbitrary TOML; the user saves from the active view.
- A browser without CSS `:has()` may still show the uploader's `0.0B / 0.00%`
  subtitle; the palette is styled and the empty state is preferred.
- The live-run `papers == []` edge with exit code 0 still derives `complete` in
  `_run_status`; history runs use the recorded `status_hint`. No live run with
  that shape was observed.
