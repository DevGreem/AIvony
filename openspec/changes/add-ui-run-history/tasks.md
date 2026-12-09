# Tasks

## 1. History backend

- [ ] 1.1 Add `RunHistoryEntry` to `src/aivony/types/run.py` with the run ID,
  output directory, status, paper count, creation time, and artifact flags.
- [ ] 1.2 Add `src/aivony/service/history.py` with the resolved output root
  (`out_root`, then `AIVONY_OUT`, then `~/.aivony/out`), immediate-child
  listing, hidden/staging exclusion, mtime ordering, and a 200-entry cap.
- [ ] 1.3 Implement `load_run(out_dir)` from `run_log.json` when present and
  from per-paper dossiers otherwise; derive the exit code and validation state;
  record only artifact paths that exist; never open SQLite.
- [ ] 1.4 Reject a path outside the resolved output root and treat malformed
  JSON as unavailable rather than an exception.
- [ ] 1.5 Export `DefaultRunHistory` and `RunHistoryEntry`; add
  `tests/test_history.py` for the log, dossier-only, malformed, outside-root,
  and ordering cases.

## 2. UI history

- [ ] 2.1 Add the `RunHistory` protocol and the history fields to
  `RunSession`/`UiState` in `src/aivony/ui/state.py`; register history entries
  with a stable session ID and deduplicate by output directory.
- [ ] 2.2 Extend `run_ui`/`build_pages`/`UiRunner` with the optional history
  backend; a missing backend keeps the live-run UI working with a clear note.
- [ ] 2.3 Update the Runs page to show live and previous runs with status,
  paper count, time, and an Open action; update the run and dossier pages to
  lazily load a historical view in a worker thread.
- [ ] 2.4 Construct `DefaultRunHistory` lazily in `cli/main.py` for
  `aivony ui`; the desktop shell inherits it.
- [ ] 2.5 Add the selectable CSS and the Copy dossier action; apply the class
  to the dossier, index, and collection summary; show success/error feedback.
- [ ] 2.6 Add UI tests with a fake history: list, open, old run, missing
  backend, selectable class, and copy action; skip without NiceGUI.

## 3. Documentation

- [ ] 3.1 Update `README.md`: previous-run history, output-root boundary,
  selectable text, and Copy dossier.
- [ ] 3.2 Verify the documented `aivony ui`/`aivony desktop` commands still
  work without the history backend.

## 4. Verification

- [ ] 4.1 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and
  `uv run openspec validate add-ui-run-history --strict`.
- [ ] 4.2 Run the core suite without NiceGUI and the page/UI suite with
  `--extra ui`; only the optional skips may differ.
- [ ] 4.3 Manual smoke: start the UI with a temporary output root containing a
  published run, restart it, open the historical run and its dossier, select
  text, and copy the dossier.
- [ ] 4.4 Verify no SQLite is opened by the history path and no key, paper
  body, or competition data is written by the tests.

## Workflow follow-up

- Sync the `ui-run-history` capability into the main specs when the change is
  archived, after `add-browser-ui`. Do not archive before the user approves.
