# Spec Delta

## ADDED Requirements

### Requirement: Review records the vision toggle

`aivony review` SHALL accept `--vision` and `--no-vision`. It MUST default to no vision, record the effective choice in the run manifest and dossier metadata, and report it in the text and `--json` output.

#### Scenario: Default off

- **WHEN** neither flag is passed
- **THEN** the run records `vision_enabled=false` and no image is sent

#### Scenario: Explicit on

- **WHEN** `--vision` is passed
- **THEN** the run records `vision_enabled=true` and may send requested regions

#### Scenario: Explicit off

- **WHEN** `--no-vision` is passed
- **THEN** the run records `vision_enabled=false` and no image is sent

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** the result includes the vision toggle
