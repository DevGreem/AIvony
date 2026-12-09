# cli Specification

## Purpose
Gives judges and the author a preflight-and-run path that proves configuration and budget fit before spending tokens, and a clear exit status for complete, partial, and invalid runs.

## Requirements

### Requirement: The CLI is reachable in two ways

The command SHALL be available as `aivony` after installation and as `python -m aivony`. Both MUST expose the same commands.

#### Scenario: Module invocation

- **WHEN** the user runs `python -m aivony --help`
- **THEN** the command list is printed

#### Scenario: Console script

- **WHEN** the user runs `aivony --help`
- **THEN** the same command list is printed

### Requirement: Plan reports the run without spending tokens

`aivony plan <folder> [--manifest <path>] [--json]` SHALL inventory papers, missing files, quarantined files, detected code, execution availability, and estimated calls and tokens. It MUST make no model call. Cost SHALL be marked unavailable in this slice because pricing is deferred. `--json` MUST write machine-readable output to stdout.

#### Scenario: Clean folder

- **WHEN** the user plans a folder with one paper
- **THEN** the report lists the paper, its files, exclusions, and the estimate

#### Scenario: Manifest is supplied

- **WHEN** `--manifest` points to a readable manifest
- **THEN** the plan uses it for the inventory and quarantine report

#### Scenario: Cost is unavailable

- **WHEN** `aivony plan` reports the estimate
- **THEN** it marks cost unavailable and states that pricing is deferred

#### Scenario: Plan makes no call

- **WHEN** `aivony plan` runs
- **THEN** no model call is recorded

### Requirement: Doctor checks the environment before spend

`aivony doctor` SHALL check the Python version, required packages, provider key presence, JSON capability, and output writability. It MUST make at most one cheap capability probe unless `--no-probe` or `--mock` is passed.

#### Scenario: Everything is ready

- **WHEN** the environment is complete and a key is present
- **THEN** doctor reports ready and exits 0

#### Scenario: Missing key

- **WHEN** a required key is absent
- **THEN** doctor reports the variable name and exits 2

#### Scenario: No probe

- **WHEN** `--no-probe` is passed
- **THEN** doctor performs no model call

#### Scenario: Mock mode

- **WHEN** `--mock` is passed
- **THEN** doctor checks the recorded responses and requires no provider key

### Requirement: Review produces one dossier per paper

`aivony review <folder> --out <run-dir>` SHALL run the slice pipeline for each paper and write `<run-dir>/<paper_id>/dossier.md` and `dossier.json`. It MUST accept `--manifest`, `--allow-in-repo`, `--mock`, and `--json`.

#### Scenario: One paper

- **WHEN** the folder has one paper
- **THEN** one dossier pair is written under the run directory

#### Scenario: Several papers

- **WHEN** the folder has several papers
- **THEN** each paper gets its own dossier pair and a failure in one does not block the others

#### Scenario: Single paper folder

- **WHEN** the folder has `paper.pdf` at its root
- **THEN** it is treated as a one-paper collection and the dossier uses the folder name as the paper ID

#### Scenario: Real paper folder

- **WHEN** a folder contains a PDF, a CSV, and a correction file
- **THEN** the review writes a dossier that passes the linter

#### Scenario: Mock review

- **WHEN** `--mock` is passed and the fixture prompts have recorded responses
- **THEN** the review writes the committed expected dossier without network access

### Requirement: Exit codes distinguish complete, partial, and invalid runs

The CLI SHALL exit 0 when every paper produced a lint-clean dossier, 2 for configuration or key errors, 3 when any paper is failed or missing a dossier, and 4 when validation fails.

#### Scenario: Complete run

- **WHEN** every paper passes lint
- **THEN** the command exits 0

#### Scenario: One paper fails

- **WHEN** one paper fails while another is published
- **THEN** the command exits 3

#### Scenario: Validation failure

- **WHEN** a dossier fails lint
- **THEN** the command exits 4

### Requirement: Output channels are separated and redacted

Progress SHALL go to stderr and machine-readable output to stdout. Error messages MUST include the problem, cause, and fix, MUST NOT print a traceback unless `--debug` is passed, and MUST NOT print keys or full paper text.

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** stdout contains only the JSON document and progress appears on stderr

#### Scenario: Configuration error

- **WHEN** a provider is misconfigured
- **THEN** the message states the problem, cause, and fix without a traceback

### Requirement: Spend is blocked until preflight passes

`aivony review` SHALL verify the required role keys and capabilities before the first model call. A missing key or unsupported JSON output MUST stop the run with exit code 2 before any token is spent.

#### Scenario: Unsupported JSON output

- **WHEN** the reviewer provider does not support JSON output
- **THEN** review stops before the first call and exits 2

#### Scenario: Valid preflight

- **WHEN** every required role has a key and the needed capabilities
- **THEN** review proceeds to the first paper
