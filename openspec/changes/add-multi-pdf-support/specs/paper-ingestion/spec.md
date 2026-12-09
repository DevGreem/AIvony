# Spec Delta

## ADDED Requirements

### Requirement: PDF supplements are part of the paper

The system SHALL parse and classify every visible PDF in a paper folder, including a supplement named by the manifest or by a filename/header rule. Each PDF MUST retain its own page numbering and file path in every locator and parse-quality record. A PDF supplement MUST NOT replace or merge with the article PDF.

#### Scenario: Article and supplement

- **WHEN** a folder contains `paper.pdf` and `supplements/supplementary_information.pdf`
- **THEN** both are visible, parsed, and classified as separate files

#### Scenario: Supplement quarantine

- **WHEN** a supplement page carries a prohibited header
- **THEN** only that page is quarantined and the article remains visible

#### Scenario: Supplement citation

- **WHEN** a claim cites a table in the supplement
- **THEN** the locator names the supplement file, page, and table
