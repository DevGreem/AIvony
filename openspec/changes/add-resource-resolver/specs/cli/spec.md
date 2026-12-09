# Spec Delta

## ADDED Requirements

### Requirement: Review records the resolution toggle

`aivony review` SHALL accept `--resolve` and `--no-resolve`. It MUST default to no resolution, record the effective choice in the run manifest, and report it in the text and `--json` output. `plan` SHALL report whether resolution would be attempted and which identifiers it found.

#### Scenario: Default off

- **WHEN** neither flag is passed
- **THEN** the run records resolution disabled and makes no fetch

#### Scenario: Explicit on

- **WHEN** `--resolve` is passed
- **THEN** the run records resolution enabled and may fetch in-scope resources

#### Scenario: Explicit off

- **WHEN** `--no-resolve` is passed
- **THEN** the run records resolution disabled and makes no fetch

#### Scenario: Plan preview

- **WHEN** `plan` runs with resolution enabled
- **THEN** it lists the in-scope identifiers it would resolve without fetching them
