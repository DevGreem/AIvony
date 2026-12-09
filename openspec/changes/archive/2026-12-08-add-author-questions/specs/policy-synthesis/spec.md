# Spec Delta

## ADDED Requirements

### Requirement: Missing-information gaps produce author questions

For every `ReportingGap` of type `missing_information`, synthesis SHALL ensure at least one `Question` whose `basis_refs` include the gap id and the gap's own basis references, with `inference=false`. An existing question that already references the gap MUST be reused. The pass MUST be idempotent and MUST record the added gap ids under `metadata.synthesis.questions_added`.

#### Scenario: Gap without a question

- **WHEN** a `missing_information` gap G1 has no question referencing G1
- **THEN** synthesis adds a question with G1, the claim, and the gap's evidence spans in `basis_refs`

#### Scenario: Existing question

- **WHEN** a question already references gap G1
- **THEN** synthesis does not add another question for G1

#### Scenario: Second pass

- **WHEN** synthesis runs again on a record that already has the derived question
- **THEN** the record is unchanged and no duplicate question is added

#### Scenario: Gap without a claim change

- **WHEN** a record already satisfies the matrix and confidence mapping but has a missing-information gap
- **THEN** synthesis still adds the author question and records it in `metadata.synthesis.questions_added`
