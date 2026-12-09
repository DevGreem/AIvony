# Spec Delta

## ADDED Requirements

### Requirement: Parse quality is validated per file

The linter SHALL validate parse quality as a set of `(file, page)` records: the pair MUST be unique, the page MUST be 1-based, a skipped reason MUST be non-empty, and the record MUST match the stored quality. A duplicate page in a different file MUST NOT be rejected; a duplicate `(file, page)` MUST be rejected.

#### Scenario: Duplicate page across files

- **WHEN** the article and supplement both report page 1
- **THEN** validation accepts both

#### Scenario: Duplicate page in one file

- **WHEN** one file reports page 3 twice
- **THEN** validation rejects the record

#### Scenario: Stored mismatch

- **WHEN** the dossier parse quality differs from the stored run data
- **THEN** validation fails
