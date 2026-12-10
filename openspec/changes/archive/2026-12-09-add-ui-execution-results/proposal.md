# Proposal

## Why

The local UI already reports whether a paper's data/code check ran, but it does
not show what the sandbox actually executed. A user who enabled code execution
can see a check count and a bounded outcome list, but not the individual
executions, the code that ran, or what it printed. That makes a surprising
`Cannot be assessed` verdict hard to explain and weakens the "show your work"
story of the review.

Execution records already exist in the run store (`executions`), but the UI is
deliberately service-only and never opens SQLite. Run history also reconstructs
a run from published files only. The missing piece is a per-paper run-directory
artifact that carries the bounded execution result and the executed source.

## What Changes

- Publish an optional `<run-dir>/<paper_id>/executions.json` for every paper
  that recorded at least one sandbox execution. It is written atomically with
  the dossier, is absent when nothing ran, and carries only the deterministic
  execution ID, paper-relative code file, command, isolation tier, exit code,
  duration, failure class, outcome, a bounded redacted output excerpt (at most
  20 lines), and the executed visible source (bounded copy).
- Expose the artifact through `PaperResult.dossier_paths["executions"]` and
  through the output-tree history reader, without opening SQLite.
- Add a **Ver resultados de ejecución** button to each paper on the run page
  and to the dossier page's **Data and code check** card. It opens a read-only
  dialog: collapsed entries show only the code file name and the result;
  expanding an entry shows the executed code and, when present, at most 20
  lines of output.
- Render code, output, and names as escaped plain text/code. Never execute
  paper content, never edit a dossier, and never render untrusted Markdown.
- Degrade honestly: an old run or a paper with no executions shows an explicit
  not-available note, never an invented execution, a zero exit code, or a
  fabricated success.
- Add offline tests for the artifact, caps, publication, history discovery, UI
  view models, escaping, dialog behavior, and the unavailable state.
- Update `README.md` and the UI/observability sections of
  `docs/design/aivony.md`.

Out of scope: running code from the UI, re-running an execution, streaming
output, showing full stdout/stderr, changing the inspector tool loop, adding
store columns, changing the dossier schema, verdicts, policy, cost, CLI flags,
or exit codes.

## Capabilities

### New Capabilities

- `ui-execution-results`: the per-paper execution artifact schema, bounded
  publication and history discovery, the read-only result dialog, the
  collapsed name/result and expanded code/output views, the unavailable state,
  and the escaped service-only rendering.

### Modified Capabilities

None. The artifact is additive and does not change the dossier, the store, the
CLI, or the review policy.

## Impact

- `src/aivony/types/execution.py` (new), `src/aivony/types/__init__.py`.
- `src/aivony/service/executions.py` (new), `src/aivony/service/review_service.py`,
  `src/aivony/service/history.py`.
- `src/aivony/ui/state.py`, `src/aivony/ui/screens.py`.
- `tests/test_execution_artifact.py` (new), `tests/test_history.py`,
  `tests/test_service.py`, `tests/test_ui_state.py`, `tests/test_ui_pages.py`.
- `README.md`, `docs/design/aivony.md`.
- No store schema, dossier schema, policy, verdict, cost, CLI flag, or exit-code
  change.

## Sequencing

- Priority: P1; it makes the existing opt-in execution path inspectable and
  supports the demo.
- Depends on: `feat/wave2-integration` (browser UI, run history, sandboxed code
  execution, inspector).
- Blocks: none. It is independent of the review policy and the graded dossier
  contract.
