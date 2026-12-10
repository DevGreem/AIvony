# collection-artifacts Specification

## Purpose
Produces the run-level artifacts the competition asks for beyond the per-paper dossier: a collection summary, a paper index, and an auditable run log, all derived from the same structured records as the dossiers.

## Requirements

### Requirement: The collection summary comes from structured records

After all papers finish, the system SHALL build a `CollectionSummaryRecord` with three sections: conflicting findings, shared data, and further evidence needed. Conflicts and shared-data assertions MUST come from the structured run records, not from free model prose, and each assertion MUST carry paper and claim references plus at least one locator per referenced paper, or an explicit `inference=true` flag with a reason.

#### Scenario: Two papers contradict each other

- **WHEN** two dossiers report incompatible verdicts on comparable claims
- **THEN** the collection summary lists the conflict with both paper IDs, claim IDs, and locators

#### Scenario: Two papers share an input

- **WHEN** the run input hashes or the manifest show the same data file in two papers
- **THEN** the shared-data section names both papers and the shared file

#### Scenario: An assertion cannot be located

- **WHEN** a cross-paper assertion has no locator
- **THEN** it is marked as inference with a reason or rejected by validation

#### Scenario: Only one paper succeeded

- **WHEN** fewer than two papers produced a dossier
- **THEN** the summary states that cross-paper findings cannot be assessed instead of inventing them

### Requirement: The summary call is bounded and has a deterministic fallback

The system SHALL make at most one `summarizer` call per run and MUST delimit all paper-derived text as data. If the role is unavailable or the call fails, the run MUST publish a deterministic summary built from the structured records and MUST record `deterministic_fallback` with the failure class in the summary metadata. The fallback MUST NOT invent findings, numbers, or locators.

#### Scenario: Summarizer fails

- **WHEN** the summarizer call fails after retries
- **THEN** the deterministic summary is published and the index and run log still exist

#### Scenario: Summarizer is not configured

- **WHEN** no summarizer role resolves to a provider
- **THEN** the run uses the deterministic fallback and continues

#### Scenario: Quarantined text is absent

- **WHEN** the summary request is assembled
- **THEN** no quarantine body text is present

### Requirement: The index lists every paper in the run

The system SHALL render `<run-dir>/index.md` with one row per input paper, including failed and unreviewed papers. Each row MUST show the paper ID, title when known, status, recommendation, recommendation confidence, verdict counts, execution status, excluded-file count, validation status, elapsed time, and cost when available.

#### Scenario: A paper failed

- **WHEN** one paper failed the pipeline or the linter
- **THEN** the index shows it as failed with its reason and does not omit it

#### Scenario: Cost is unavailable

- **WHEN** pricing is not available for a provider
- **THEN** the index marks cost unavailable instead of showing zero as a measured cost

### Requirement: The run log is generated from the store

The system SHALL write `<run-dir>/run_log.json` from the run database. It MUST contain schema, pipeline, policy, and prompt versions; the providers and role assignments; one record per model attempt with role, provider, configured and returned model, prompt hash, token categories, finish reason, failure class, latency, retry count, and free and paid cost; one record per paper with status, validation status, time, and cost; and run totals.

#### Scenario: Per-call record

- **WHEN** the run finishes
- **THEN** every model attempt appears in the run log with its token and latency fields

#### Scenario: No secrets or prompts

- **WHEN** the run log is inspected
- **THEN** it contains no API key and no full prompt text

#### Scenario: Partial run

- **WHEN** some papers failed
- **THEN** the run log still contains their records and the run totals

### Requirement: Collection artifacts are published atomically

The system SHALL publish `index.md`, `collection_summary.md`, and `run_log.json` only after the per-paper publication pass, and MUST publish the index and run log even when no dossier passed. A collection summary that cannot be produced MUST be replaced by a failed summary record with a reason; the run MUST NOT publish a fabricated summary.

#### Scenario: All papers fail

- **WHEN** every paper fails
- **THEN** the index and run log are published and the summary is a failed or not-assessed record

#### Scenario: Publication is interrupted

- **WHEN** the run is interrupted before the artifacts are complete
- **THEN** no partially written artifact replaces a complete one

### Requirement: Collection artifacts are validated

The linter SHALL validate the collection summary before publication: every cross-paper assertion MUST have paper references, a resolvable locator per referenced paper, or an inference flag with a reason; no assertion may cite a quarantined span. The committed run-log schema MUST match the generated record, and a drift test MUST fail when it does not.

#### Scenario: Summary cites a quarantined span

- **WHEN** a summary assertion cites a page in the quarantine manifest
- **THEN** validation fails and the summary is not published as a scientific finding

#### Scenario: Run-log schema drift

- **WHEN** the run-log record changes without regenerating the schema
- **THEN** the drift test fails

#### Scenario: Valid artifacts

- **WHEN** the summary and run log satisfy every rule
- **THEN** both are published alongside the index
