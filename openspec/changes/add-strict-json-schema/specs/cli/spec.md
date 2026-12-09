# Spec Delta

## ADDED Requirements

### Requirement: Doctor reports the structured-output mode

`aivony doctor` SHALL report, for each required role, whether structured output is strict (`supports_json_schema`) or JSON-object only. The report MUST keep a missing `supports_json` as a failure and MUST treat missing strict support as informational.

#### Scenario: Strict provider

- **WHEN** a required role resolves to a provider with `supports_json_schema = true`
- **THEN** the doctor detail says the mode is strict

#### Scenario: JSON-object provider

- **WHEN** a required role resolves to a provider without strict support
- **THEN** the doctor detail says JSON-object mode and the check remains ok

#### Scenario: No JSON support

- **WHEN** a required role resolves to a provider with `supports_json = false`
- **THEN** the doctor check fails with the existing capability message
