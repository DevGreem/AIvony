# ui-execution-results Specification

## Purpose
Lets a user inspect the bounded code executions recorded for each paper from the
local browser UI, using a published per-paper artifact that works for live and
historical runs and never changes a review verdict.

## Requirements

### Requirement: Execution artifacts are published per paper

The service SHALL publish `<run-dir>/<paper_id>/executions.json` when a paper
recorded at least one sandbox execution. A paper that recorded no execution
MUST NOT publish an execution artifact. The artifact MUST be published
atomically with the dossier files.

#### Scenario: A paper executed code

- **WHEN** a paper records one or more sandbox executions
- **THEN** `executions.json` is published next to `dossier.json` and
  `dossier.md`

#### Scenario: A paper did not execute code

- **WHEN** a paper records no sandbox execution
- **THEN** no `executions.json` is published for that paper

#### Scenario: Publication is atomic

- **WHEN** the dossier is published
- **THEN** `executions.json`, `dossier.json`, and `dossier.md` become visible in
  the same publication step, and a failed artifact write does not corrupt an
  existing dossier

#### Scenario: Resume

- **WHEN** a published paper is not re-reviewed on a resume
- **THEN** its existing `executions.json` remains readable

#### Scenario: Re-review without executions

- **WHEN** a paper is re-reviewed and records no sandbox execution
- **THEN** the new paper directory has no `executions.json` and no result from an
  earlier attempt is shown

### Requirement: The execution artifact schema is fixed

The artifact SHALL contain `schema_version` (`"execution-artifact-v1"`),
`run_id`, `paper_id`, a top-level `truncated` flag, and an ordered `executions`
list. Each entry SHALL contain `execution_id`, `file`, `command`,
`isolation_tier`, `exit_code`, `duration_ms`, `failure_class`, `outcome`,
`output`, `output_truncated`, `code`, and `code_truncated`.

#### Scenario: Schema

- **WHEN** an artifact is published
- **THEN** it has the documented fields and keeps the execution order

#### Scenario: Entry metadata

- **WHEN** an entry is read
- **THEN** its execution ID, file, command, isolation tier, exit code, duration,
  failure class, and outcome are present or explicitly null

### Requirement: Execution artifacts are bounded

The artifact MUST contain at most 100 entries. Each output MUST be clipped to at
most 20 lines and 4,000 characters, and each code copy MUST be clipped to at
most 20,000 characters.

#### Scenario: Output bound

- **WHEN** an execution summary has more than 20 lines
- **THEN** the artifact stores at most 20 lines and sets
  `output_truncated: true`

#### Scenario: Code bound

- **WHEN** the executed source is longer than 20,000 characters
- **THEN** the artifact stores the bounded prefix and sets
  `code_truncated: true`

#### Scenario: Entry cap

- **WHEN** more than 100 executions are recorded
- **THEN** the artifact keeps the first 100 and sets `truncated: true`

#### Scenario: Unreadable code file

- **WHEN** the paper-relative code file cannot be resolved safely under the
  paper folder
- **THEN** the entry keeps its metadata and sets `code: null`; no path outside
  the paper folder is read

### Requirement: The artifact contains no secret or raw output

An execution artifact MUST NOT contain prompt messages, provider payloads, API
keys, quarantine bodies, or raw stdout/stderr beyond the recorded redacted
summary. The `file` value MUST be a paper-relative visible code path, and a
quarantined file MUST NOT appear because `run_code` refuses it.

#### Scenario: Redacted output

- **WHEN** an execution prints a key-like string
- **THEN** the artifact carries the sandbox's redacted summary, never the raw
  stream

#### Scenario: No quarantined file

- **WHEN** a paper file is quarantined
- **THEN** it cannot be executed and does not appear in `executions.json`

### Requirement: The UI exposes a read-only execution-results dialog

Every paper on the run page and every **Data and code check** card on the
dossier page SHALL show a **Ver resultados de ejecución** action. The action
MUST open a read-only dialog with the paper ID in its title. A paper without an
artifact or with no executions MUST show an explicit note and MUST NOT invent an
execution, a success, or a failure.

#### Scenario: Action opens the dialog

- **WHEN** the user activates **Ver resultados de ejecución**
- **THEN** a read-only dialog opens for that paper

#### Scenario: No artifact

- **WHEN** the paper has no `executions.json`
- **THEN** the dialog shows an explicit not-available note and no entries

#### Scenario: Empty artifact

- **WHEN** the artifact exists with an empty `executions` list
- **THEN** the dialog says no code executions were recorded and states that this
  is neither a pass nor a failure

### Requirement: Collapsed entries show only the name and result

Each execution entry in the dialog SHALL be collapsed by default. A collapsed
entry MUST show only the code file name and the recorded result. The code and
output MUST stay hidden until the entry is expanded.

#### Scenario: Collapsed entry

- **WHEN** the dialog opens for a paper with executions
- **THEN** each entry shows its name and result and no code or output

#### Scenario: Name fallback

- **WHEN** an entry has no file path
- **THEN** its name is the recorded command, or the execution ID when the
  command is also empty

### Requirement: Expanded entries show code and a bounded output excerpt

Expanding an entry SHALL show the executed code first. When output exists, the
dialog MUST show an `Output (up to 20 lines)` block below the code. The dialog
MUST identify a clipped output or code copy.

#### Scenario: Expanded entry

- **WHEN** the user expands an entry
- **THEN** the dialog shows the executed code and, when present, the bounded
  output excerpt

#### Scenario: Output clipping

- **WHEN** the recorded output has more than 20 lines
- **THEN** the dialog shows at most 20 lines and identifies the excerpt as
  truncated

#### Scenario: Output absent

- **WHEN** the execution printed nothing
- **THEN** the dialog shows no output block and keeps the code visible

### Requirement: The dialog renders untrusted content as escaped text

The dialog MUST render code, output, names, and metadata as escaped plain text
or code. It MUST NOT interpret paper content as Markdown or HTML, MUST NOT
execute it, MUST NOT write a file, and MUST NOT edit a dossier.

#### Scenario: HTML or script in code or output

- **WHEN** the code or output contains HTML, a script tag, or backticks
- **THEN** the text is displayed literally and is not executed or interpreted

#### Scenario: Read-only

- **WHEN** the user opens and closes the dialog
- **THEN** no execution is started, no file is written, and the dossier is
  unchanged

### Requirement: The UI remains service-only and history-compatible

The UI SHALL build the execution view from the published artifact through the
existing run-directory containment rule and MUST NOT import the store, parser,
reviewer, validator, or service package. Run history SHALL discover
`executions.json` for previous runs without opening SQLite. A legacy run without
the artifact MUST remain loadable and show the not-available state.

#### Scenario: Historical run with the artifact

- **WHEN** a previous run with `executions.json` is opened after a restart
- **THEN** the dialog shows its executions without opening SQLite

#### Scenario: Legacy run

- **WHEN** a previous run has no `executions.json`
- **THEN** the run still loads and the dialog says the artifact is not available

#### Scenario: Import boundary

- **WHEN** the UI package is imported
- **THEN** no store, service, parser, reviewer, or validator module is imported

### Requirement: Execution results never change the review record

The artifact and the dialog MUST NOT change the dossier Markdown or JSON, the
verdicts, the evidence confidence, the recommendation, the run log, the store
schema, the CLI flags, or the exit codes. The CLI JSON MAY gain an optional
`papers[].dossier_paths["executions"]` key.

#### Scenario: Dossier unchanged

- **WHEN** a run records executions and publishes the artifact
- **THEN** the dossier, verdicts, confidence, recommendation, run log, and exit
  codes are the same as a run whose artifact is absent

#### Scenario: No fabricated evidence

- **WHEN** the dialog shows an execution result
- **THEN** that result is informational only and is never consumed as evidence
  by the policy or the linter
