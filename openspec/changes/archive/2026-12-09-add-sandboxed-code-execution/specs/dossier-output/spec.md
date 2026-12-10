# Spec Delta

## ADDED Requirements

### Requirement: Execution status is visible in the dossier

The dossier's data and code section SHALL record the execution status, the isolation tier, and the reason when execution was disabled or failed. A rendered dossier MUST NOT imply that code ran when it did not, and MUST NOT hide a failed execution behind a neutral check.

#### Scenario: Execution disabled

- **WHEN** execution is off
- **THEN** the section records `execution_disabled` and the isolation tier `none`

#### Scenario: Execution failed

- **WHEN** an execution fails
- **THEN** the section records the failure class and the isolation tier used

#### Scenario: Execution succeeded

- **WHEN** an execution succeeds and produces a cited check
- **THEN** the section records the isolation tier and the check locator
