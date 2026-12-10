# Tasks

## 1. Native text selection

- [x] 1.1 Pass `text_select=True` to `pywebview.create_window` in
  `src/aivony/ui/native.py` and keep `.aivony-selectable` as defense in depth.
- [x] 1.2 Assert the kwarg reaches `create_window` in
  `tests/test_desktop.py::test_fake_window_receives_the_local_url`.

## 2. Wide table scrolling

- [x] 2.1 Add `.aivony-scroll` (`overflow-x: auto; max-width: 100%`) and the
  `max-content` table width to `src/aivony/ui/screens.py`.
- [x] 2.2 Apply the class to the dossier, index, and collection-summary
  Markdown and assert `aivony-scroll` in
  `tests/test_ui_pages.py::test_opening_a_history_run_loads_the_view_and_the_dossier`
  and the dossier Markdown.

## 3. Open Dossier button

- [x] 3.1 Replace the run-page dossier link with
  `ui.button("Open Dossier", ...)`, `color=primary`, and the
  `ui-dossier-button` marker.
- [x] 3.2 Update the page tests to click `ui-dossier-button` and see
  `Open Dossier` instead of `ui-dossier-link`/`Open dossier`.

## 4. Compact collection summary

- [x] 4.1 In `src/aivony/render/summary.py`, render the compact form when the
  status is not `ok` and the three sections are empty: status lines, one
  "Cross-paper findings cannot be assessed." sentence, and `## Synthesis`.
- [x] 4.2 Remove the raw `Metadata: {...}` JSON line and keep the summarizer as
  readable text; keep the existing section format when assertions exist.
- [x] 4.3 Update `examples/expected_out/collection_summary.md`,
  `tests/test_render.py::test_collection_summary_marks_a_single_paper_run_as_not_assessed`,
  and the end-to-end summary assertions.

## 5. Safe New run defaults

- [x] 5.1 Default **Mock** and **Use response cache** to off in
  `src/aivony/ui/screens.py` and `RunOptions` (`mock=False`,
  `use_cache=False`).
- [x] 5.2 Invert the cache-switch page test to expect
  `no_cache=True` by default and `False` after enabling the cache; update the
  state default test and the new-run flow assertion.

## 6. Execution, vision, and resolver switches

- [x] 6.1 Add the three off-by-default switches with visible warning text:
  code execution (`execution_consent="allowed"`/`"disabled"`), vision, and
  resource resolution.
- [x] 6.2 Add the fields to `RunOptions` and `ServiceFactory`, and forward them
  from the `aivony ui` factory to `ReviewService`.
- [x] 6.3 Cover the visible switches and the forwarded values in
  `tests/test_ui_pages.py::test_new_run_execution_vision_and_resolution_switches_forward`
  and the factory in `tests/test_ui_cli.py::test_factory_forwards_execution_vision_and_resolution`.

## 7. Legacy history label

- [x] 7.1 Show **published (legacy, no run log)** for a history run whose
  status is `published` or whose entry has `has_run_log=False`, without changing
  the stored status.
- [x] 7.2 Cover the label in
  `tests/test_ui_pages.py::test_legacy_history_run_is_labelled_without_a_run_log`.

## 8. Documentation

- [x] 8.1 Document the Open Dossier button, table scrolling, native selection,
  New run switches, and safe defaults in `README.md`.
- [x] 8.2 Record the seven fixes in
  `openspec/changes/polish-ui-ux/{proposal,design,tasks}.md` and declare
  `skip_specs: true`.

## 9. Verification

- [x] 9.1 `uv run pytest -q` passes: 965 passed, 1 skipped.
- [x] 9.2 `uv run ruff check .` and `uv run pyright` pass (0 errors).
- [x] 9.3 `uv run openspec validate polish-ui-ux --strict` and
  `uv run openspec validate --all --strict` pass (30 items).
- [x] 9.4 A mock review still publishes byte-identical `dossier.json` and
  `dossier.md`; only `collection_summary.md` changes to the justified compact
  form (same run ID produces the same file as
  `examples/expected_out/collection_summary.md`).
