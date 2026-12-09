# Spec Delta

## Purpose

Keeps published runs visible and openable after the UI restarts, reconstructs
their read-only view from artifacts without reading SQLite, and makes dossier
text selectable and copyable.

## ADDED Requirements

### Requirement: Previous runs are listed after a restart

The Runs page SHALL list the runs published under the resolved output root in
addition to the runs started in the current process. The list MUST survive a
server restart. A run MUST be included only when it has a `run_log.json` or at
least one per-paper dossier; hidden and staging directories MUST be ignored.

#### Scenario: Restart

- **WHEN** the UI is restarted and the output root has a published run
- **THEN** the Runs page lists that run and can open its run page

#### Scenario: Old run without a run log

- **WHEN** a published run has dossiers but no `run_log.json`
- **THEN** it is listed and its papers are reconstructed from the dossiers

#### Scenario: Incomplete directory

- **WHEN** a directory under the output root has no dossier and no run log
- **THEN** it is not listed as a run

### Requirement: A historical run is reconstructed from artifacts

Opening a historical run SHALL reconstruct a read-only view from the published
`run_log.json`, the per-paper dossiers, and the validation files. It MUST NOT
read the run SQLite database. A missing artifact MUST be shown as not available;
the screen MUST NOT invent a paper, a status, or a cost.

#### Scenario: Run log present

- **WHEN** the run has `run_log.json` and dossiers
- **THEN** the run and dossier pages show the recorded papers and artifacts

#### Scenario: Dossiers only

- **WHEN** the run has dossiers but no run log
- **THEN** the papers and their validation state are derived from the dossiers,
  and the run log is shown as not available

#### Scenario: Malformed artifacts

- **WHEN** a run log or dossier cannot be parsed
- **THEN** the affected value is unavailable and the other papers remain usable

### Requirement: The output root is a hard boundary

The history backend SHALL list only immediate children of the resolved output
root and SHALL refuse to load a directory outside it. The UI MUST NOT accept a
browser-supplied filesystem path for history.

#### Scenario: Outside the root

- **WHEN** a session points outside the output root
- **THEN** loading is refused and the UI reports it as unavailable

#### Scenario: Registered session

- **WHEN** the user opens a history entry
- **THEN** the route uses the registered session ID and the validated output
  directory, not a raw path from the browser

### Requirement: The UI remains service-only

The history backend SHALL be injected into the UI. The UI package MUST NOT
import the store, the parser, the reviewer, the validator, or the service
module. When no history backend is provided, the Runs page MUST show only the
live sessions and a clear note.

#### Scenario: No backend

- **WHEN** the UI starts without a history backend
- **THEN** the live runs still work and the history section says it is
  unavailable

#### Scenario: Import boundary

- **WHEN** the UI package is imported
- **THEN** no service or store module is imported

### Requirement: Dossier text is selectable and copyable

The dossier, the collection index, and the collection summary SHALL render their
text with `user-select: text` and `-webkit-user-select: text`. The dossier page
SHALL provide a **Copy dossier** action that copies the exact published
Markdown and reports success or failure.

#### Scenario: Select text

- **WHEN** the user drags over a dossier paragraph
- **THEN** the text is selected and can be copied by the browser

#### Scenario: Copy dossier

- **WHEN** the user clicks Copy dossier
- **THEN** the published Markdown is written to the clipboard and a confirmation
  is shown

#### Scenario: Missing dossier

- **WHEN** the dossier artifact is unavailable
- **THEN** the copy action is disabled and the unavailable note remains visible
