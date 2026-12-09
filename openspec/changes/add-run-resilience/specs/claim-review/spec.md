# Spec Delta

## ADDED Requirements

### Requirement: Missing sections are not sent to the reviewer

For a `too_long` paper, the review call MUST receive only the deterministic extract (abstract, headings, tables/captions) and MUST NOT receive the sections recorded as not assessed. The resulting dossier MUST state what was not reviewed and MUST NOT claim a verdict for those sections.

#### Scenario: Stop policy

- **WHEN** a paper is stopped for length
- **THEN** the review call is not made for the missing sections and the dossier lists them

#### Scenario: Summarize policy

- **WHEN** a paper is summarized for length
- **THEN** only the deterministic extract is sent and the confidence is capped

#### Scenario: No fabricated coverage

- **WHEN** the too-long dossier is read
- **THEN** no verdict claims to have assessed a missing section
