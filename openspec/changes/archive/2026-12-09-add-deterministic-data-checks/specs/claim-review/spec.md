# Spec Delta

## REMOVED Requirements

### Requirement: Data and code checks are explicitly not run

**Reason**: Deterministic checks now run on visible data; the absolute “not run” rule is superseded.

**Migration**: Use the new requirement “Data and code checks run when a template applies” and the `data-code-checks` capability.

## ADDED Requirements

### Requirement: Data and code checks run when a template applies

The review SHALL include a data and code plan for claims that depend on data or code. Deterministic checks SHALL run on visible data after the review and before synthesis. Code execution SHALL remain disabled in this capability, so a claim that depends on running a script MUST record `execution_disabled`. Every check MUST record its status and MUST NOT be presented as evidence unless it ran and carries a resolvable locator.

#### Scenario: A paper ships a CSV

- **WHEN** a data-dependent claim is reviewed
- **THEN** the applicable deterministic check runs and its result is recorded in the data and code section

#### Scenario: A claim needs code execution

- **WHEN** a claim can only be checked by running a script
- **THEN** the claim is `Cannot be assessed` with `execution_disabled` and no run is claimed

#### Scenario: No template applies

- **WHEN** no deterministic template can answer a data claim
- **THEN** the check records `no_template` and the claim is not upgraded

#### Scenario: Checks are disabled

- **WHEN** the user passes `--no-checks`
- **THEN** every check is `not_run` with the user's reason and no verdict is upgraded
