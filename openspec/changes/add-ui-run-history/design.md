# Design

## Context

`UiState` holds `RunSession` objects created by this process; it has no disk
state. `RunView` is built from `RunResult` and the published files. The runs
page says "No runs in this browser session yet" after a restart. The browser UI
is service-only by contract and must not read the run SQLite database.

The output root is resolved by the configuration (`out_root`), then
`AIVONY_OUT`, then `~/.aivony/out`. A run directory contains a per-paper
subdirectory with `dossier.md`/`dossier.json`, and current runs also publish
`index.md`, `collection_summary.md`, and `run_log.json` at the run root.

## Goals / Non-Goals

**Goals:**

- Survive a UI restart: the published runs remain visible and openable.
- Reconstruct enough of a run from artifacts to render the existing run and
  dossier pages without the store.
- Keep old runs without a run log usable, with honest "not available" states.
- Make dossier text selectable and provide a copy action.

**Non-Goals:**

- Reading `run.sqlite`, joining store tables, or exposing unpublished runs.
- Editing or deleting runs.
- Reconstructing a run that has no published dossier artifacts.
- Changing the run pipeline, the run-log schema, or the exit codes.

## Decisions

### D1. Published artifacts are the source of history

`service/history.py` scans the resolved output root for immediate child
directories that contain a `run_log.json` or a paper directory with a dossier.
It builds `RunHistoryEntry` values from the directory name, the run log when
present, the paper dossiers, and the modification time. It never opens SQLite.
This preserves the UI's service-only boundary and works for runs produced by
the CLI, the UI, or a resumed run.

### D2. A historical run is reconstructed, not remembered

`load_run(out_dir)` returns a `RunResult` synthesized from:
- `run_log.json` when present (paper IDs, statuses, validation statuses, and
  costs), or
- the per-paper `dossier.json` files when the log is absent (status and failure
  reason), with `validation_failed` when `validation.json` exists.

The dossier paths are recorded only when the files exist. The exit code is
derived from the paper statuses: 4 for a validation failure, 0 when every paper
is `ok`, 3 otherwise. Missing artifacts become "not available", never a
fabricated success.

### D3. The UI registers history sessions and loads lazily

The Runs page lists the live sessions and the history entries, deduplicated by
`out_dir`. A history entry is registered as a `RunSession` with `history=true`
and a status hint; the run page loads the `RunResult` on demand in a worker
thread and then uses the existing `build_run_view`. The dossier page uses the
same lazy load. This keeps the list fast even with many runs.

### D4. The out root is a hard boundary

`load_run` resolves the requested directory and the out root and refuses any
path that is not a descendant. The list only includes immediate children. The
UI never passes an arbitrary browser-supplied filesystem path; the route uses a
registered session ID, and the session maps to a validated `out_dir`.

### D5. Selection and copy are explicit

A small CSS rule makes `.aivony-selectable` and its descendants selectable
(`user-select: text`, `-webkit-user-select: text`). The dossier Markdown, the
index, and the collection summary carry the class. The dossier page adds a
**Copy dossier** button that copies the exact published Markdown and shows a
success or error message; it never copies a synthesized or edited text.

### D6. Missing history is a supported state

When the UI is started without a history backend (core tests, an embedder), the
Runs page shows only the live sessions and a note. A missing or unreadable run
log falls back to the dossier reconstruction; a directory with no dossier is
not listed as a run.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A historical run is presented as fresher than it is. | Show the run directory, modification time, and a "history" label; never infer a new run ID. |
| An old run has no run log. | Synthesize from dossiers and show "run log not available"; never invent papers. |
| The history reader becomes a file oracle. | Only immediate children of the resolved out root; `is_relative_to`; no arbitrary route path. |
| Loading many runs is slow. | List only metadata; load the full view when the user opens a run. |
| A run directory is partially written. | A missing dossier is unavailable; a malformed run log falls back to dossiers; no partial run is presented as complete. |
| The UI imports the service layer. | The history backend is injected through a protocol; the UI imports no service module. |
| Selection CSS is overridden. | `!important` on the selectable class and a copy button as a fallback. |

## Migration Plan

Additive. No database or schema migration; the history reads existing published
artifacts. Rollback removes the history backend, the history sessions, the CSS,
and the copy button; the live-run UI remains.

## Open Questions

None. The history is artifact-based and the out root is the only boundary.
