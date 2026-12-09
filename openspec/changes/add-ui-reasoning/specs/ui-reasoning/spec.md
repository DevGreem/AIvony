# Spec Delta

## Purpose

Lets the local browser UI show the reasoning text a provider returns for each
model call, as a bounded read-only artifact that is explicitly not evidence,
while degrading honestly when a model returns no reasoning.

## ADDED Requirements

### Requirement: Reasoning artifacts are published per scope

The service SHALL publish reasoning artifacts under the run directory when a
provider returns non-empty reasoning: `<run>/.reasoning/papers/<paper_id>.json`
for calls attributed to a paper, and `<run>/.reasoning/collection.json` for
run-level calls. A run with no reasoning MUST NOT produce an empty or fabricated
artifact.

#### Scenario: A paper call returns reasoning

- **WHEN** a model call attributed to a paper returns non-empty reasoning
- **THEN** `.reasoning/papers/<paper_id>.json` contains that call

#### Scenario: A run-level call returns reasoning

- **WHEN** the collection summarizer returns non-empty reasoning
- **THEN** `.reasoning/collection.json` contains that call and its `paper_id` is
  null

#### Scenario: No reasoning

- **WHEN** no model call returns reasoning
- **THEN** no reasoning artifact is written and the UI shows not available

#### Scenario: Resume

- **WHEN** a run is resumed in the same output directory and a new call returns
  reasoning
- **THEN** the existing artifact is loaded and the new call is appended, keyed by
  its `call_id`

#### Scenario: A paper named reasoning

- **WHEN** a collection contains a paper whose directory is named `reasoning`
- **THEN** its artifact lives under `.reasoning/papers/` and the paper's dossier
  still publishes

#### Scenario: A paper named collection

- **WHEN** a collection contains a paper whose directory is named `collection`
- **THEN** its artifact lives under `.reasoning/papers/` and the collection
  summary artifact is not overwritten

### Requirement: The reasoning artifact schema is fixed

Each artifact SHALL contain `schema_version`, `run_id`, `paper_id` (null for the
collection artifact), a top-level `truncated` flag, and an ordered `calls` list.
Each call SHALL contain `call_id`, `role`, `provider_id`, `model`, `created_at`,
`reasoning`, `reasoning_tokens`, and a per-call `truncated` flag.

#### Scenario: Schema

- **WHEN** an artifact is read
- **THEN** it has the documented fields and the calls keep their order

#### Scenario: Call metadata

- **WHEN** a call is recorded
- **THEN** its role, provider, model, token count, and text are present

### Requirement: Reasoning artifacts carry no prompt or secret

A reasoning artifact MUST NOT contain prompt messages, provider payloads, key
material, or the `LLMCall` record. It SHALL contain only the reasoning text and
the metadata named above. A run with no reasoning MUST NOT produce an empty or
fabricated artifact.

#### Scenario: Artifact contents

- **WHEN** an artifact is written
- **THEN** it contains the reasoning text and metadata only

#### Scenario: No fabricated artifact

- **WHEN** every call returns no reasoning
- **THEN** no artifact is written for that scope

### Requirement: Reasoning artifacts are bounded, atomic, and best-effort

The service SHALL cap each call at 64,000 characters and each artifact at
1,000,000 total reasoning characters, mark truncation explicitly, and write the
artifact atomically through a temporary sibling and `os.replace`. A malformed
existing artifact MUST be replaced instead of failing the run. A write failure
MUST NOT change the run outcome, the exit code, the dossier, or the errors.

#### Scenario: Per-call cap

- **WHEN** a call returns more than 64,000 characters
- **THEN** the record stores the bounded text and `truncated: true`

#### Scenario: Injected or mock client

- **WHEN** a client other than the real gateway returns more than 64,000
  characters
- **THEN** the service applies the same cap and `truncated: true`

#### Scenario: Artifact cap

- **WHEN** appending a call would exceed 1,000,000 total reasoning characters
- **THEN** the call is not appended and the artifact sets `truncated: true`

#### Scenario: Write failure

- **WHEN** the reasoning directory or file cannot be written
- **THEN** the run continues with the same result and the UI shows not available

#### Scenario: Malformed existing artifact

- **WHEN** an existing reasoning artifact cannot be parsed
- **THEN** it is replaced by a fresh artifact and the run continues

### Requirement: The service emits progress after each reasoning call

`ReviewService.start` SHALL accept an optional progress sink and invoke it with a
`ReasoningProgress` event after each reasoning call is recorded. A sink failure
MUST NOT affect the model call, the artifact, the dossier, or the exit code.

#### Scenario: A call returns reasoning while the run is in progress

- **WHEN** a paper call returns reasoning and the run has not finished
- **THEN** the sink receives an event with the run, paper, and completed call

#### Scenario: Sink failure

- **WHEN** the progress sink raises
- **THEN** the call, the artifact, and the run continue unchanged

### Requirement: The UI shows live reasoning while the run is in progress

The browser UI SHALL pass a sink, drain it without blocking the event loop, and
render a live **Live model reasoning (not evidence)** panel while the run has no
final result. The panel MUST show the paper (or collection), role, model,
reasoning token count, and escaped text for the latest events, MUST bound both
the number of events and the displayed text, and MUST be replaced by the final
per-paper and collection panels when the run finishes.

#### Scenario: Live event

- **WHEN** the UI receives a reasoning event before `start()` returns
- **THEN** the run page shows it with the paper, role, model, tokens, and text

#### Scenario: Final view

- **WHEN** the run finishes
- **THEN** the live panel is replaced by the final dossier and collection
  reasoning panels

#### Scenario: No event yet

- **WHEN** the run has not recorded any reasoning
- **THEN** the page keeps the running state and says it is waiting for the first
  model call

### Requirement: The dossier page shows per-paper reasoning

The dossier page SHALL show a collapsed **Model reasoning (not evidence)**
panel for the paper. When the artifact exists, the panel MUST list each call's
role, model, reasoning token count, truncation state, and reasoning text. The
text MUST be escaped and rendered as plain text, never as Markdown or HTML, and
MUST remain selectable and copyable. When the artifact is missing, malformed, or
empty, the panel MUST show an explicit not-available note and MUST NOT invent a
text.

#### Scenario: Reasoning available

- **WHEN** the paper has a valid reasoning artifact
- **THEN** opening the panel shows every recorded call and its text

#### Scenario: Reasoning unavailable

- **WHEN** the paper has no reasoning artifact
- **THEN** the panel says reasoning is not available and the rest of the dossier
  remains readable

#### Scenario: Malicious text

- **WHEN** the reasoning contains HTML, a script tag, or backticks
- **THEN** it is displayed as literal text and is not executed or interpreted

#### Scenario: Truncated reasoning

- **WHEN** the artifact or a call is truncated
- **THEN** the panel shows the truncation state next to the affected text

### Requirement: The UI rejects an artifact from another run or paper

The UI SHALL check the artifact's `run_id` and `paper_id` against the run and
paper being rendered. An artifact that names a different run or paper MUST be
shown as not available, not as the current paper's reasoning. A collection
artifact MUST have a null `paper_id`.

#### Scenario: Foreign artifact

- **WHEN** a reasoning file has a `run_id` or `paper_id` that does not match the
  view
- **THEN** the panel shows not available and the dossier stays readable

#### Scenario: Collection artifact

- **WHEN** the collection artifact has a non-null `paper_id`
- **THEN** it is not rendered as collection reasoning

### Requirement: The run page shows collection reasoning

The run page SHALL show a collapsed collection-reasoning panel when
`.reasoning/collection.json` exists, with the same escaping, labels, and
not-available behavior as the per-paper panel. It MUST NOT show the collection
panel as a substitute for a missing per-paper panel.

#### Scenario: Collection reasoning available

- **WHEN** the run has a valid collection reasoning artifact
- **THEN** the run page shows the collection call's role, model, token count, and
  text

#### Scenario: Collection reasoning absent

- **WHEN** the run has no collection reasoning artifact
- **THEN** the run page shows an explicit not-available state and the papers stay
  readable

### Requirement: Reasoning is not evidence and the UI remains service-only

Reasoning MUST NOT appear in the dossier, the JSON, the validation report, the
run log, the evidence references, the verdicts, the confidence, or the
recommendation. The UI SHALL read the published `.reasoning/*.json` files only and
MUST NOT import the store, the parser, the reviewer, the validator, or the
service module. The panel MUST label the text as the model's own narration, not
evidence.

#### Scenario: Dossier unchanged

- **WHEN** a run produces reasoning
- **THEN** the dossier Markdown and JSON, the verdicts, and the recommendation are
  unchanged by the reasoning text

#### Scenario: Import boundary

- **WHEN** the UI package is imported
- **THEN** no store, service, parser, reviewer, or validator module is imported

#### Scenario: Historical run

- **WHEN** a previous run with a reasoning artifact is opened from history
- **THEN** the dossier page reads the artifact from the run directory without
  opening SQLite
