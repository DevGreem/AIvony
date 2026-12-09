# Spec Delta

## ADDED Requirements

### Requirement: Review records execution consent

`aivony review` SHALL accept `--allow-exec` and `--no-exec`. It MUST default to no execution, record the effective consent in the run manifest, report it in the text and `--json` output, and include the isolation tier used for any execution.

#### Scenario: Default refusal

- **WHEN** neither flag is passed
- **THEN** the run records `disabled` and no subprocess runs

#### Scenario: Explicit consent

- **WHEN** `--allow-exec` is passed
- **THEN** the run records `allowed` and may execute inside the sandbox

#### Scenario: Explicit refusal

- **WHEN** `--no-exec` is passed
- **THEN** the run records `refused` and no subprocess runs

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** the result includes the consent value and the isolation tier
