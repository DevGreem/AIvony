# Design

## Context

The UI renders a completed run from `RunResult`/`PaperResult` and the files
published under the run directory. It never opens the SQLite store. Run history
reconstructs a `RunResult` from `run_log.json` and per-paper dossiers, so any
new per-paper surface must exist as a published file to work after a restart.

Sandboxed execution is already implemented in `feat/wave2-integration`:
`run_code` returns an `ExecutionRecord` (deterministic ID, command, isolation
tier, exit code, duration, hashes, failure class, redacted output summary) and
the service inserts it into the `executions` table. The inspector loop also
keeps an audit list with the `run_code` arguments, including the paper-relative
`file`.

See `proposal.md` for motivation and the existing `add-sandboxed-code-execution`,
`add-browser-ui`, and `add-ui-run-history` changes for the surrounding contract.

## Goals / Non-Goals

**Goals:**

- Publish one optional, bounded execution artifact per paper.
- Keep the UI service-only and artifact-based; history works with no database.
- Show the exact visible source that ran and a short output excerpt.
- Make a failure, an absent artifact, and an old run visibly distinct.
- Keep the artifact additive and incapable of changing a verdict.

**Non-Goals:**

- Executing or re-executing code from the UI.
- Storing full stdout/stderr, prompts, keys, or quarantine bodies.
- Changing the `executions` table, the dossier schema, the inspector loop, the
  policy, the cost ledger, the CLI, or the exit codes.
- A live progress stream or streaming output.
- Deciding whether a claim is verified; the existing check path still does.

## Decisions

### D1. A published artifact, not a store read

The UI cannot read SQLite and history cannot read the run database. The service
therefore writes `<run>/<paper_id>/executions.json` next to the dossier. The
artifact is self-contained enough for the UI: metadata, bounded output, and the
executed source. `PaperResult.dossier_paths["executions"]` and
`DefaultRunHistory._dossier_paths` expose it. A missing file is the honest
"no execution results were published" state.

Alternative considered: expose executions through `PaperResult` only for live
runs. Rejected because a restarted UI or a historical run would lose the view,
and the UI would need a second code path.

### D2. The artifact carries a bounded copy of the executed source

The user must see the code that actually ran, not the current file on disk and
not a reconstructed guess. The builder maps each `ExecutionRecord` to its
`run_code` audit entry, resolves the paper-relative `file`, reads it through the
same containment rule as the inspector, and stores the decoded source capped at
20,000 characters. A missing or unsafe file yields `code: null`; the entry is
still listed with its command and result.

The artifact also stores `output_summary` clipped to 20 lines and 4,000
characters. The sandbox already redacts key-like strings and caps the summary;
the artifact never stores raw stdout/stderr. `output_truncated` and
`code_truncated` make the clipping visible.

Alternative considered: store only the file path and let the UI read the paper
folder. Rejected: the UI would need an arbitrary local path boundary, history
would break when the input folder moves, and a quarantined file could leak.

### D3. Publication is atomic with the dossier and optional

`_publish` accepts an optional `ExecutionArtifact`; when present, the builder
adds `executions.json` to the same `publish_dossier` staging directory. The
rename that publishes `dossier.json`/`dossier.md` publishes the artifact too.
No artifact is created when the paper recorded no executions, so an empty file
can never be mistaken for a successful run or a failed one.

On resume, a paper that is not re-reviewed keeps its published file. A paper
that is re-reviewed publishes only the executions of that review; a review with
no executions leaves no artifact behind, so stale results from an earlier
attempt are never shown. A malformed or absent artifact degrades to not available
in the UI rather than failing a run.

### D4. One dialog, collapsed name/result, expanded code/output

Each paper card on the run page and the **Data and code check** card on the
dossier page carry a **Ver resultados de ejecución** button. It opens a modal
`ui.dialog`:

- title `Resultados de ejecución — <paper_id>`;
- one `ui.expansion` per execution, labelled `<name> — <result>`;
- collapsed, only the name and result are visible;
- expanded, the executed code is shown first in `ui.code` with a language hint,
  followed by `Output (up to 20 lines)` when output exists;
- truncation notes next to the affected block;
- `Close`.

A dialog satisfies both requested layouts (popup or right-side panel) with the
smallest NiceGUI surface and a single focusable region. It is read-only.

### D5. Escaped, plain-text rendering

Code and output go through `ui.code`, which escapes HTML. Names and metadata go
through `ui.label`. The dialog never uses `ui.markdown`, `innerHTML`, or an
execution of paper content. The artifact is JSON parsed with the standard
library; an unknown schema, a malformed object, an oversized file, or an
out-of-tree path becomes an unavailable view with a note.

### D6. The UI stays a thin, service-only shell

`ui/state.py` builds `ExecutionsView`/`ExecutionEntryView` from the published
artifact, not from the service or the store. It imports only the standard
library and `aivony.types`. The existing import-boundary test is extended to
cover the new path implicitly (the forbidden modules stay forbidden). No new
CLI flag, configuration key, or service method is needed.

### D7. Tests are offline and deterministic

- Builder tests use synthetic `ExecutionRecord`s, an audit list, and a temporary
  paper folder. They cover the 20-line output clip, the 20,000-character code
  cap, an unsafe/missing file, an empty execution list, and the exact JSON
  schema.
- History tests add a paper with `executions.json` and a legacy paper without
  it; the legacy paper still loads with the same paths minus the optional key.
- Service tests cover publication through `_publish`/the paper flow; if the
  inspector is faked, it must be a deterministic stub with no provider call.
- UI state tests cover valid, empty, missing, malformed, and unsupported
  artifacts, name fallback, language selection, and output clipping.
- UI page tests use the existing fake service and synthetic run directory.
  They assert the button, collapsed labels, expanded code/output, HTML escaping,
  and the unavailable state.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| The artifact leaks paper code or output. | It is local, bounded, redacted, and written only for visible executed files; quarantined files are refused by `run_code`; docs state the run directory contains paper-derived text. |
| A malicious code/output string drives the UI. | `ui.code` escaping; no Markdown, HTML, or execution. |
| The artifact changes a verdict. | It is published after the checks and is never read by the policy, linter, or renderer. |
| A resume loses or duplicates history. | Optional artifact; re-review republishes; untouched papers keep the existing file. |
| History breaks on old runs. | The key is optional and absent for legacy papers; tests cover both. |
| Two agents touch `review_service.py`. | One backend owner; the UI uses the frozen JSON contract and touches no service file. |

## Migration Plan

Additive. No store migration, no dossier migration, no CLI change. Old runs have
no `executions.json` and show not available. Rollback removes the artifact
publication and the UI panel; the dossier and pipeline keep working.

## Open Questions

None. The 20-line output bound and 20,000-character code bound are fixed in the
contract and can be tuned later without a schema change.
