# Spec Delta

## MODIFIED Requirements

### Requirement: Parse quality is recorded per page

Parse quality SHALL record the relative file, page, character count, table count, figure count with and without captions, and skipped-page reason for every parsed PDF page. A degraded parse MUST be visible to the linter and MUST lower recommendation confidence. Two files with the same page number MUST remain distinct.

#### Scenario: One page is skipped

- **WHEN** a paper has at least one skipped page
- **THEN** parse quality reports it per file and page and the recommendation confidence is capped at `low`

#### Scenario: Clean parse

- **WHEN** every page is parsed and no page is skipped
- **THEN** parse quality reports a clean parse for every file

#### Scenario: Duplicate page numbers

- **WHEN** the article and its supplement both have a page 1
- **THEN** both entries are stored and validated separately

#### Scenario: Per-file skip

- **WHEN** only the supplement has an unparsable page
- **THEN** the record names the supplement file and page, not the article
