# Spec Delta

## ADDED Requirements

### Requirement: The data and code section is structured

The dossier's data and code section SHALL be validated from structured `CheckResult` records, not from prose. Every result MUST carry a claim reference, a template ID, a status, a tier, a source kind, and a locator or an explicit not-run reason. The linter MUST reject a check result whose locator does not resolve or whose status is inconsistent with its evidence.

#### Scenario: Check result resolves

- **WHEN** a check result cites a stored cell or file line
- **THEN** the section validates and renders the result with its locator

#### Scenario: Invented check result

- **WHEN** a result has no stored span or a status that claims a run without evidence
- **THEN** validation fails and the dossier is not published as a scientific review

#### Scenario: Not-run result

- **WHEN** a check did not run
- **THEN** the section records the status and reason and does not present it as evidence
