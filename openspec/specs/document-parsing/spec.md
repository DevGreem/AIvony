# document-parsing Specification

## Purpose
Provides page-anchored, hashable text, tables, figures, sections, and data previews so every finding can resolve to an exact source location.

## Requirements

### Requirement: PDF text is page-anchored

Each PDF text span SHALL record the file, PDF page, character start and end, bounding box when available, and a text hash. The PDF page SHALL be the citation page, and the printed page label MUST be stored when the parser can infer it.

#### Scenario: A sentence on page four

- **WHEN** the parser extracts a sentence from PDF page four
- **THEN** the span cites page four with its character range, bounding box, and text hash

#### Scenario: Printed page differs from PDF page

- **WHEN** the parser can infer the printed page label
- **THEN** the locator stores both the PDF page and the printed label

### Requirement: Unparsable pages are reported

A page with no text layer SHALL be marked unparsable with a reason, not silently skipped. Parse quality MUST record the page and the reason.

#### Scenario: Scanned page

- **WHEN** a PDF page has no extractable text
- **THEN** the page is marked unparsable and listed in parse quality

### Requirement: Tables and captions produce cell locators

Table extraction SHALL record the table ID, page, caption, row, and column for each cell. A failed or partial extraction MUST be reported as a parse-quality limitation and MUST NOT be replaced by a fallback that changes the cited content.

#### Scenario: A table cell is cited

- **WHEN** a claim cites Table 2, row 3, column 2
- **THEN** the locator resolves to that table cell and its stored text

#### Scenario: Table extraction fails

- **WHEN** a table cannot be parsed
- **THEN** the limitation is reported in parse quality and no fabricated table locator is produced

### Requirement: Figure captions are locatable

Figure captions SHALL be recorded with the file, page, figure ID, and caption character range. A figure without a caption MUST be counted in parse quality rather than given an invented caption.

#### Scenario: Figure with a caption

- **WHEN** a figure caption is extracted
- **THEN** a figure-caption locator resolves to the caption text

#### Scenario: Figure without a caption

- **WHEN** a figure has no caption
- **THEN** parse quality records the uncaptioned figure and no caption locator is created

### Requirement: Section headings produce section locators

The parser SHALL build a heading map from the paper and SHALL produce section-span locators from it. A heading that cannot be identified MUST NOT produce a section locator.

#### Scenario: A claim cites the Methods section

- **WHEN** a claim cites the Methods section
- **THEN** the section-span locator resolves to the correct character range

#### Scenario: No heading is found

- **WHEN** the parser cannot identify a section heading
- **THEN** no section-span locator is created for that text

### Requirement: CSV and workbook files are readable

The parser SHALL read `.csv`, `.xlsx`, and `.xls` files and return sheet names, headers, row counts, data types, missingness, and a bounded sample. A CSV MUST be treated as a single implicit sheet. Unsupported files MUST return a reason instead of raising.

#### Scenario: A CSV is read

- **WHEN** a paper folder contains a CSV
- **THEN** the parser returns one implicit sheet with headers, row count, and a bounded sample

#### Scenario: An Excel workbook is read

- **WHEN** a paper folder contains an `.xlsx` or `.xls` workbook
- **THEN** each sheet is described with headers, row count, and a bounded sample

#### Scenario: An unsupported file is encountered

- **WHEN** the parser meets a file type it cannot read
- **THEN** it returns an unsupported result with a reason and the run continues

### Requirement: R data and documentation are readable

The parser SHALL read `.rda` data files and text documentation such as `.Rd`, `DESCRIPTION`, and `LICENSE`. An unsupported encoding or structure MUST return a reason.

#### Scenario: R data file

- **WHEN** a paper folder contains an `.rda` file
- **THEN** the parser describes its objects, dimensions, and a bounded sample

#### Scenario: R documentation

- **WHEN** a paper folder contains `.Rd` files
- **THEN** the parser reads them as text with file-line locators

### Requirement: Every locator kind round-trips

The locator model SHALL support page spans, section spans, table cells, sheet cells, figure captions, file lines, and image transcriptions. Every locator MUST encode to JSON and decode back without loss, and MUST provide a stable string form and a human-readable citation form.

#### Scenario: JSON round-trip

- **WHEN** any locator is encoded and decoded
- **THEN** all fields are preserved and the same human-readable citation is produced

#### Scenario: Missing required fields

- **WHEN** a locator is missing a required field for its kind
- **THEN** validation rejects it

### Requirement: Parse quality is recorded per page

Parse quality SHALL record per-page character counts, table counts, figure counts with and without captions, and skipped-page reasons. A degraded parse MUST be visible to the linter and MUST lower recommendation confidence.

#### Scenario: One page is skipped

- **WHEN** a paper has at least one skipped page
- **THEN** parse quality reports it and the recommendation confidence is capped at `low`

#### Scenario: Clean parse

- **WHEN** every page is parsed and no page is skipped
- **THEN** parse quality reports a clean parse

### Requirement: Data previews are bounded

The parser's data preview SHALL be limited to a small number of rows and characters per sheet and MUST NOT load a full sheet when a bounded sample is sufficient.

#### Scenario: A large workbook

- **WHEN** a workbook sheet has thousands of rows
- **THEN** the preview stays within the configured row and character cap

### Requirement: Figure regions can be rendered

The parser SHALL render a requested figure region to an image with a bounding box, an image hash, and a stable relative path under the run directory. It MUST NOT render a whole page when a figure region is requested, and MUST return a reason when the region cannot be rendered.

#### Scenario: Figure region requested

- **WHEN** a figure locator is rendered
- **THEN** the image has a bounding box, a hash, and a run-local path

#### Scenario: Region cannot be rendered

- **WHEN** the page or figure is missing
- **THEN** the renderer returns a reason and the claim is not upgraded

#### Scenario: Whole page is not sent

- **WHEN** a figure region is requested
- **THEN** only that region is rendered, not the rest of the page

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
