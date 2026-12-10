# Spec Delta

## ADDED Requirements

### Requirement: Code files are readable as line spans

The parser SHALL read visible `.py` and `.R` files as text with `file_line` spans, preserving line numbers and hashes. It MUST NOT execute them, MUST NOT treat them as scientific prose, and MUST return a reason for an unsupported or unreadable code file.

#### Scenario: Python script

- **WHEN** a paper folder contains a visible `.py` file
- **THEN** the parser produces `file_line` spans with line numbers and a hash

#### Scenario: R script

- **WHEN** a paper folder contains a visible `.R` file
- **THEN** the parser produces `file_line` spans with line numbers and a hash

#### Scenario: Unsupported code file

- **WHEN** a code file cannot be decoded
- **THEN** the parser records a reason and the run continues
