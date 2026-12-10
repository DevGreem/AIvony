# Spec Delta

## ADDED Requirements

### Requirement: Record-derived text renders literally in Markdown

Markdown rendering SHALL preserve every record-derived value as literal text.
Model prose, paper quotes, titles, identifiers, file paths, warnings, and enum
values MUST NOT be interpreted as emphasis, strong text, Markdown links or
images, headings, or lists, and MUST NOT alter table columns; only the
renderer's own headings, lists, tables, labels, and inert code spans SHALL be
active Markdown.

#### Scenario: Underscored identifier

- **WHEN** a reason code such as `inference_standard_not_met` appears in a
  bullet or a table cell
- **THEN** the rendered output shows that identifier literally with no emphasis
  element, in both CommonMark/GFM and Python-Markdown2

#### Scenario: Emphasis and link characters in a quote

- **WHEN** a paper quote or model prose contains `*`, `_`, `[`, or `]`
- **THEN** those characters render literally and produce no emphasis or links

#### Scenario: Block marker in free text

- **WHEN** a summary or another free-text block expands to `# heading`,
  `- item`, or `1. item`
- **THEN** it remains paragraph text and does not create a heading or list

#### Scenario: Pipe inside a table cell

- **WHEN** a file path, locator, or quote contains `|`
- **THEN** the table keeps the same number of columns and the pipe appears
  inside a single cell

#### Scenario: Structural Markdown is preserved

- **WHEN** a dossier is rendered
- **THEN** the renderer's own headings, bold labels, bullets, and tables still
  render as structure

#### Scenario: Same visible text across renderers

- **WHEN** a dossier contains underscores, asterisks, brackets, backticks, or
  pipes
- **THEN** CommonMark/GFM and Python-Markdown2 produce the same visible text
