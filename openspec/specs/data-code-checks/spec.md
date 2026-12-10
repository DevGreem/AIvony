# data-code-checks Specification

## Purpose
Checks a paper's supplied data and code with deterministic, bounded templates and attaches every outcome to a claim and an exact locator, without executing untrusted code or inventing a result.

## Requirements

### Requirement: Visible data and code files are inspectable

The system SHALL read visible CSV, workbook, R data, and documentation files as bounded slices and SHALL read visible `.py` and `.R` files as `file_line` spans. It MUST NOT execute a code file in this capability. A file it cannot read MUST produce a `no_template` or `failed` status with a reason, never a fabricated value.

#### Scenario: A CSV is readable

- **WHEN** a paper ships a CSV and a claim reports a table value
- **THEN** the check reads a bounded slice with headers and row count

#### Scenario: A code file is present

- **WHEN** a paper ships a Python or R script
- **THEN** the script is readable as `file_line` spans and is not executed

#### Scenario: A file cannot be parsed

- **WHEN** a workbook or R data file cannot be read
- **THEN** the check result is `failed` or `no_template` with a reason and no verdict changes

### Requirement: Check templates are a closed set

The system SHALL provide only vetted templates: row count, column sum, rate `n/N`, group comparison, and reported-versus-recomputed delta. Each result MUST record the template ID, inputs, output, the reported value compared, the data tier, and the source kind. Free-form generated code and arbitrary shell commands MUST NOT be used.

#### Scenario: Reported value matches

- **WHEN** a template recomputes a reported value within the configured tolerance
- **THEN** the check result is `ok` and records the matching output

#### Scenario: Reported value differs

- **WHEN** a template recomputes a value outside the tolerance
- **THEN** the check result is `ok` with a mismatch and records both values

#### Scenario: No template applies

- **WHEN** no template can answer the claim
- **THEN** the result is `no_template` with a reason

### Requirement: Every check result has a locator

A `CheckResult` SHALL carry the claim ID, template ID, inputs, output, reported value when present, status, `basis_code`, evidence tier, source kind, and a resolvable locator (`sheet_cell`, `table_cell`, or `file_line`). A result without a resolvable locator MUST NOT change a verdict or be rendered as evidence.

#### Scenario: A cell is cited

- **WHEN** a check compares a value in a CSV cell
- **THEN** the locator names the sheet, row, and column and resolves to the stored text

#### Scenario: A file line is cited

- **WHEN** a check cites a code line
- **THEN** the locator names the file and line range and resolves to the stored text

#### Scenario: Missing locator

- **WHEN** a check result has no locator
- **THEN** `apply_checks` keeps it in the data/code section as `not_run` or `failed` and does not use it as evidence

### Requirement: Checks can support or contradict a claim

A matching `ok` check MAY support a claim only when its tier and basis satisfy the Review Policy matrix. A conflicting `ok` check SHALL be recorded as a data-integrity finding; it MAY become a scientific `Contradicted` only when the tier is `author_data`, `processed_data`, or `independent_data` and the policy allows the combination. A check MUST NOT bypass the matrix or the `Contradicted` conflicting-span rule.

#### Scenario: Author data supports a predictive claim

- **WHEN** an author-data check reproduces an out-of-sample result
- **THEN** the claim may remain `Verified` with the check as evidence

#### Scenario: Transcription mismatch

- **WHEN** a claim's number differs from a CSV that only transcribes the paper's table
- **THEN** the result is a data-integrity finding, not a scientific `Contradicted`

#### Scenario: Check conflicts with a stronger tier

- **WHEN** an author-data or processed-data check conflicts with a main claim
- **THEN** the claim is `Contradicted` with the check's locator and basis

### Requirement: Unrun checks are honest

A claim that depends on a check that did not run MUST be `Cannot be assessed` with the check status (`not_run`, `execution_disabled`, `failed`, or `no_template`) as the reason. The recommendation confidence MUST be capped at `medium` when such a check affects a main claim. An unrun check MUST NOT be presented as evidence.

#### Scenario: Code execution is disabled

- **WHEN** a claim depends on running a script and execution is disabled
- **THEN** the claim is `Cannot be assessed` with `execution_disabled` and the result is not used as evidence

#### Scenario: Deterministic check fails

- **WHEN** a data check fails after a bounded read
- **THEN** the dependent claim is `Cannot be assessed` with `failed` and confidence is capped

#### Scenario: Checks disabled by the user

- **WHEN** `--no-checks` is passed
- **THEN** every check is `not_run` with the user's reason and no verdict is upgraded

### Requirement: Checks are bounded and recorded

The system SHALL run at most two checks per paper, within the configured row and character preview bounds, and SHALL store every check result and its event in the run database. Running the same check twice on the same inputs MUST produce the same result and MUST NOT duplicate the stored record.

#### Scenario: Check cap

- **WHEN** a paper has more than two candidate checks
- **THEN** only the first two by claim order run and the rest are `not_run` with `cap_reached`

#### Scenario: Same inputs

- **WHEN** the same check runs again on the same paper
- **THEN** the result is identical and the stored record is idempotent

### Requirement: The data and code section is rendered from records

The dossier's data and code section SHALL show the files, tiers, execution status, isolation tier, and every check result with its status and locator. The renderer MUST NOT invent a result, a number, or a passing status from prose.

#### Scenario: One check passed

- **WHEN** a check result is `ok` with a matching value
- **THEN** the section names the template, the values, and the locator

#### Scenario: No check ran

- **WHEN** no check applies
- **THEN** the section says so and does not show a fabricated outcome
