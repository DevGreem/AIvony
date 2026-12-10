# review-diagnostics Specification

## Purpose
Makes a review run diagnosable when the linter rejects a dossier and gives `review` a safe default output directory instead of requiring `--out`.

## Requirements

### Requirement: Debug mode writes a JSONL log

`aivony review --debug` SHALL write `<run-dir>/debug.jsonl` with one JSON object per line. Each line SHALL contain a timestamp, an event name, an optional paper ID, and the event payload. Without `--debug`, no debug log SHALL be written.

#### Scenario: Debug run

- **WHEN** the user runs `aivony review <folder> --debug`
- **THEN** the run directory contains `debug.jsonl`

#### Scenario: Default run

- **WHEN** the user runs `aivony review <folder>` without `--debug`
- **THEN** no `debug.jsonl` is created

### Requirement: Debug events cover the failure path

The debug log SHALL include the raw reviewer response, the normalized dossier before lint, and the validation findings. It SHALL also record ingestion, parsing, classification, extracted and typed claims, model-call metadata, and per-paper errors.

#### Scenario: Linter rejection

- **WHEN** a paper's dossier fails validation with `--debug`
- **THEN** `debug.jsonl` contains `review_response`, `dossier_pre_lint`, and `validation` events for that paper

#### Scenario: Pipeline error

- **WHEN** a paper fails before validation with `--debug`
- **THEN** `debug.jsonl` contains an `error` event with the phase and failure class

### Requirement: Debug logs exclude secrets and full prompts

The debug log MUST NOT contain API keys or the complete reviewer prompt. It MAY contain the reviewer response, claim text, evidence text, and dossier fields needed to diagnose a failure. The log SHALL remain under the local run directory.

#### Scenario: Key redaction

- **WHEN** a debug log is written
- **THEN** it contains no API key value and no full prompt

#### Scenario: Local artifact

- **WHEN** a debug run publishes its output
- **THEN** `debug.jsonl` is under `<run-dir>` and is not part of the committed repository

### Requirement: The CLI announces diagnostic paths

The CLI SHALL print the debug log path when `--debug` is active and SHALL print the `validation.json` path for a paper with `validation_status=validation_failed`. `--json` output MUST remain a single JSON document on stdout.

#### Scenario: Debug path on stderr

- **WHEN** `--debug` is passed
- **THEN** stderr names `<run-dir>/debug.jsonl`

#### Scenario: Validation path

- **WHEN** a paper fails validation
- **THEN** the text output names its `validation.json` path

#### Scenario: JSON stdout

- **WHEN** `--json --debug` is passed
- **THEN** stdout contains only the JSON result and the debug path appears on stderr

### Requirement: Review output is optional

`aivony review` SHALL work without `--out`. When `--out` is omitted, the run directory SHALL be `<out_root>/<folder>-<timestamp>-<hex>`, where `out_root` resolves from `config.out_root`, then `AIVONY_OUT`, then `~/.aivony/out`. The default MUST be unique per run.

#### Scenario: Omitted output

- **WHEN** the user runs `aivony review <folder>` without `--out`
- **THEN** the run is published under the resolved out root with a unique suffix

#### Scenario: Empty shell variable

- **WHEN** `--out` is empty or `.` because a shell variable was unset
- **THEN** it is treated as omitted and the default is used

#### Scenario: Explicit output

- **WHEN** the user passes `--out ./run`
- **THEN** that directory is used and the default is not applied

#### Scenario: Progress shows the resolved output

- **WHEN** the user runs `review` with or without `--out`
- **THEN** the progress line names the resolved run directory, not a placeholder

### Requirement: Debug mode also writes a pretty JSON view

`aivony review --debug` SHALL write a second, human-readable `<run-dir>/debug.json` with all events and `indent=4`. The JSONL sidecar SHALL remain for machine consumption. The CLI SHALL print both paths.

#### Scenario: Pretty debug file

- **WHEN** a debug run finishes
- **THEN** `debug.json` is valid JSON, contains the same events as `debug.jsonl`, and is indented by four spaces

### Requirement: Placeholder numbers are not validation findings

When the model writes `{{span:ID}}` or `{{derived:ID}}`, numbers inside the cited span or derived value MUST NOT be reported as raw numeric literals in model-authored prose. The service SHALL lint the record before placeholder re-materialization; placeholder expansion is a rendering step, not a model retyping step.

#### Scenario: Number inside a cited span

- **WHEN** the summary contains `{{span:S16}}` and S16 contains `255`
- **THEN** no `numeric_literals` finding is emitted for `255`

#### Scenario: Number typed outside a placeholder

- **WHEN** the summary contains the literal `255` without a placeholder
- **THEN** `numeric_literals` rejects it

### Requirement: Diagnostics do not repair model overclaims

Debug logging and lint-before-repair SHALL NOT downgrade a `Verified` claim, change confidence, shorten the summary, or alter the recommendation. Those remain model/policy failures that the linter reports.

#### Scenario: Confidence mismatch

- **WHEN** the model reports `evidence_confidence=low` for a `paper_table` tier
- **THEN** `confidence` remains a validation finding and the debug log explains it; it is not auto-repaired

### Requirement: The default output is safe

The default output SHALL be outside the git root unless `--allow-in-repo` is passed. If the resolved out root is inside the git root, the run SHALL refuse it with the existing preflight error rather than writing into the repository.

#### Scenario: Default under the home directory

- **WHEN** no out root is configured
- **THEN** the default path is under `~/.aivony/out`

#### Scenario: Out root inside the repository

- **WHEN** the configured out root is inside the git root and `--allow-in-repo` is absent
- **THEN** the run refuses before writing

### Requirement: Exit codes are unchanged

Diagnostics and the default output MUST NOT change the CLI exit-code contract: 0 complete, 2 preflight, 3 partial, 4 validation failure.

#### Scenario: Validation failure with debug

- **WHEN** a dossier fails validation with `--debug`
- **THEN** the command still exits 4 and the debug log and validation report exist

### Requirement: Confidence rationale may quote cited results

An `evidence_confidence_rationale` numeric literal MUST NOT be reported by
`numeric_literals` when the exact token appears in the associated claim text,
the claim's stored span, or any evidence ref text or cited span of that verdict.

#### Scenario: Confidence rationale quotes the cited result

- **WHEN** a verdict's rationale contains `12%` and `1.12` and the associated
  claim or an `EvidenceRef` of that verdict contains the same tokens
- **THEN** the linter emits no `numeric_literals` finding for them

#### Scenario: Invented confidence number

- **WHEN** a confidence rationale contains `999` but no cited claim, evidence
  ref, span, or derived value contains that token
- **THEN** `numeric_literals` reports `999`

### Requirement: Recommendation rationale may quote its basis refs

A `recommendation.rationale` numeric literal MUST NOT be reported when the exact
token appears in a claim, stored span, or derived output named by
`recommendation.basis_refs`. Gap references are model prose and MUST NOT be
treated as a source.

#### Scenario: Recommendation rationale quotes a referenced claim

- **WHEN** the rationale contains a numeric token that appears in a claim named
  by `recommendation.basis_refs`
- **THEN** the linter emits no `numeric_literals` finding for it

#### Scenario: Invented recommendation number

- **WHEN** a recommendation rationale contains a token absent from all its
  resolvable basis refs
- **THEN** `numeric_literals` reports the token

### Requirement: Uncited rationale numbers remain findings

The summary, reporting gaps, questions, and a rationale without a resolvable
cited source MUST keep the conservative allowlist-only behavior. The rule MUST
NOT alter any record field or rendered artifact.

#### Scenario: Allowlisted reference

- **WHEN** a rationale mentions `Table 2` or a four-digit year
- **THEN** the existing allowlist passes and no finding is emitted

#### Scenario: Rationale without cited sources

- **WHEN** a recommendation rationale has no resolvable `basis_refs` and repeats
  a reported number
- **THEN** `numeric_literals` keeps reporting the uncited literal
