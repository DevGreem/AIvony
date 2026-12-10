# dossier-output Specification

## Purpose
Guarantees that a published dossier is structurally complete, internally consistent, fully traceable, and rendered from a canonical record without hand edits.

## Requirements

### Requirement: The linter validates the record before rendering

The system SHALL validate the final dossier record, not rendered prose, before any artifact is published. A dossier that fails validation MUST NOT be published as a scientific review.

#### Scenario: Invalid verdict

- **WHEN** a dossier contains a verdict outside the three allowed values
- **THEN** validation fails and the dossier is not published

#### Scenario: Valid dossier

- **WHEN** every rule passes
- **THEN** the dossier is published in Markdown and JSON

### Requirement: All required sections are present

A dossier SHALL contain a summary, numbered main claims, an evidence check, a data and code check, reporting gaps, questions for the authors, and a recommendation with confidence. The summary MUST be 150 words or fewer after placeholder expansion.

#### Scenario: Missing section

- **WHEN** the data and code check section is absent
- **THEN** validation fails

#### Scenario: Summary too long

- **WHEN** the summary has 151 words after expansion
- **THEN** validation fails

### Requirement: Every locator resolves to a visible span

Every citation SHALL resolve to a stored visible span and its text hash MUST match. A section locator MUST resolve through the parser's heading map. An unresolvable or invented locator MUST fail validation.

#### Scenario: Invented page number

- **WHEN** a citation points to a page with no stored span
- **THEN** validation fails

#### Scenario: Hash mismatch

- **WHEN** a span's stored text no longer matches its recorded hash
- **THEN** validation fails

### Requirement: Every placeholder resolves

Every `{{span:ID}}` and `{{derived:ID}}` placeholder SHALL resolve, and a derived value MUST be recomputed from its operation and input spans and match the record. Unknown or quarantined IDs MUST fail validation.

#### Scenario: Unknown span placeholder

- **WHEN** prose contains `{{span:S999}}` with no such span
- **THEN** validation fails

#### Scenario: Derived arithmetic mismatch

- **WHEN** a derived value's recomputed output differs from the record
- **THEN** validation fails

### Requirement: No reported result appears as a raw literal

A reported quantitative result MUST NOT appear in model-authored prose outside a placeholder. Years, table and figure numbers, section numbers, citation numbers, and non-result counts SHALL be allowed by a policy allowlist.

#### Scenario: Raw result number

- **WHEN** the evidence prose contains `2.4` as a reported result without a placeholder
- **THEN** validation fails

#### Scenario: Allowed number

- **WHEN** the prose contains a year or a table number
- **THEN** validation accepts it

### Requirement: Verdicts and reason codes are compatible

`Verified` and `Contradicted` SHALL have at least one evidence reference and a `basis_code`; `Cannot be assessed` MUST have a reason code. A `Verified` with `no_evidence`, or a `Cannot be assessed` with `evidence_supports`, MUST fail. A `Contradicted` without a conflicting span MUST fail.

#### Scenario: Verified without evidence

- **WHEN** a `Verified` verdict has no evidence reference
- **THEN** validation fails

#### Scenario: Contradicted without a conflict

- **WHEN** a `Contradicted` verdict has no conflicting span
- **THEN** validation fails

### Requirement: The matrix, confidence, and recommendation are enforced

Every `Verified` SHALL match the claim-type, evidence-tier, and basis matrix. Recommendation confidence MUST follow the ordered rubric, and per-claim `evidence_confidence` MUST match the tier mapping. The recommendation MUST match the deterministic function.

#### Scenario: Contradicted main claim with high confidence

- **WHEN** a main claim is `Contradicted` and the recommendation confidence is `high`
- **THEN** validation fails

#### Scenario: Wrong recommendation

- **WHEN** the central claim is `Contradicted` and the recommendation is `Minor revision`
- **THEN** validation fails

### Requirement: Gaps, questions, and recommendation carry references

Each reporting gap, question, and recommendation SHALL carry a resolvable `basis_refs` or be marked as inference with a reason. A documented problem MUST NOT be marked as inference.

#### Scenario: Gap without a reference

- **WHEN** a factual reporting gap has no locator and no inference reason
- **THEN** validation fails

#### Scenario: Inference question

- **WHEN** a question is marked inference with a reason
- **THEN** validation accepts it

### Requirement: No citation touches quarantine

No citation, claim, or evidence reference SHALL resolve to a file, page, or span in the quarantine manifest. A quarantine intersection MUST fail validation.

#### Scenario: Citation to a quarantined page

- **WHEN** a claim cites a span from an embedded correction page
- **THEN** validation fails

### Requirement: Repair is deterministic and limited

The only automatic repair SHALL be placeholder re-materialization and whitespace normalization. A missing section, invalid verdict, matrix failure, or missing basis MUST NOT be repaired.

#### Scenario: Missing section cannot be repaired

- **WHEN** a required section is absent
- **THEN** validation fails instead of generating the section

#### Scenario: Whitespace normalization

- **WHEN** prose contains repeated whitespace
- **THEN** it is normalized before validation

### Requirement: Publications are per dossier and atomic

A lint-clean dossier SHALL be published independently of other papers. A paper that fails lint or the pipeline MUST be written as a failed system record without verdicts, and the other dossiers MUST still be published. A lockfile MUST prevent concurrent writers.

#### Scenario: One paper fails lint

- **WHEN** one dossier fails validation and another passes
- **THEN** the passing dossier is published and the failing paper is a failed system record

#### Scenario: Concurrent writer

- **WHEN** a second process tries to write the same run
- **THEN** the lockfile blocks it

### Requirement: Markdown and JSON render from the record

JSON SHALL be the canonical artifact and Markdown MUST be rendered from it. Markdown MUST use human-readable citations and keep bounding boxes in JSON only. The JSON MUST record the schema and policy versions and use stable field order.

#### Scenario: Human-readable citation

- **WHEN** a page span is rendered
- **THEN** Markdown shows `paper.pdf p. 4` without bounding-box coordinates

#### Scenario: JSON is canonical

- **WHEN** the Markdown is generated
- **THEN** it is derived from the JSON record and contains no prose-only fields

### Requirement: Rendered quotes are short and output stays out of the repository

A rendered quote SHALL be at most 25 words. The output root SHALL default to `~/.aivony/out` and MUST be refused inside the git root unless `--allow-in-repo` is passed and the exception is logged.

#### Scenario: Long quote

- **WHEN** a quote placeholder would render more than 25 words
- **THEN** the renderer truncates or rejects the quote according to the policy

#### Scenario: Output inside the repository

- **WHEN** `--out` points inside the git root without `--allow-in-repo`
- **THEN** the run refuses to write and explains the fix

### Requirement: Rendered confidence shows the rubric band

The Markdown dossier and the run index SHALL render every confidence level with its policy rubric band: `low (0–40%)`, `medium (40–70%)`, or `high (70–100%)`. The rendered explanation MUST state that the band is a policy rubric range, not a calibrated probability. The canonical `dossier.json` MUST keep the discrete `low`/`medium`/`high` value.

#### Scenario: Per-claim evidence confidence

- **WHEN** a verdict has `evidence_confidence` of `medium`
- **THEN** the Markdown evidence check shows `medium (40–70%)`

#### Scenario: Recommendation confidence in the index

- **WHEN** an index row has recommendation confidence of `high`
- **THEN** its Confidence cell shows `high (70–100%)`

#### Scenario: JSON keeps the enum

- **WHEN** a dossier with recommendation confidence `medium` is published as JSON
- **THEN** the serialized value is `medium` with no percentage

### Requirement: Execution status is visible in the dossier

The dossier's data and code section SHALL record the execution status, the isolation tier, and the reason when execution was disabled or failed. A rendered dossier MUST NOT imply that code ran when it did not, and MUST NOT hide a failed execution behind a neutral check.

#### Scenario: Execution disabled

- **WHEN** execution is off
- **THEN** the section records `execution_disabled` and the isolation tier `none`

#### Scenario: Execution failed

- **WHEN** an execution fails
- **THEN** the section records the failure class and the isolation tier used

#### Scenario: Execution succeeded

- **WHEN** an execution succeeds and produces a cited check
- **THEN** the section records the isolation tier and the check locator

### Requirement: The data and code section is structured

The dossier's data and code section SHALL be validated from structured `CheckResult` records, not from prose. Every result MUST carry a claim reference, a template ID, a status, a tier, a source kind, and a locator or an explicit not-run reason. The linter MUST reject a check result whose locator does not resolve or whose status is inconsistent with its evidence.

#### Scenario: Check result resolves

- **WHEN** a check result cites a stored cell or file line
- **THEN** the section validates and renders the result with its locator

#### Scenario: Invented check result

- **WHEN** a result has no stored span or a status that claims a run without evidence
- **THEN** validation fails and the dossier is not published as a scientific review

#### Scenario: Not-run result

- **WHEN** a check did not run
- **THEN** the section records the status and reason and does not present it as evidence
