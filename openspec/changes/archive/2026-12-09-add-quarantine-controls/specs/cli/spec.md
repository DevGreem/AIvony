# Spec Delta

## ADDED Requirements

### Requirement: Release-held command

`aivony release-held --run <id> --held <id>|--span <id>` SHALL release one held record, re-review the affected paper, and print the paper, decision, old and new manifest hashes, and dossier path. It MUST support `--json` and MUST use the existing exit codes: 0 success, 2 configuration or run error, 3 the re-review failed, 4 validation failed.

#### Scenario: Successful release

- **WHEN** a held record is released and the paper re-reviews cleanly
- **THEN** the command exits 0 and prints the new manifest and dossier paths

#### Scenario: Refused release

- **WHEN** the record is prohibited or unknown
- **THEN** the command exits 2 and makes no change

#### Scenario: JSON output

- **WHEN** `--json` is passed
- **THEN** stdout contains one JSON document with the decision and hashes
