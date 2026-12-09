# policy-synthesis Specification

## Purpose
Applies the Review Policy matrix, confidence mapping, and recommendation function deterministically after the model review, so a structurally valid but overclaiming review becomes an honest dossier instead of a validation failure.

## Requirements

### Requirement: Invalid Verified verdicts are downgraded

After review, every `Verified` verdict SHALL be checked against `policy.verified_allowed` using the strongest cited evidence tier and the verdict's `basis_code`. A combination without a matrix row MUST become `Cannot be assessed` with reason `inference_standard_not_met` and basis `none`.

#### Scenario: Predictive claim on a paper table

- **WHEN** a `predictive` claim is `Verified` with tier `paper_table` and basis `out_of_sample`
- **THEN** synthesis changes it to `Cannot be assessed` / `inference_standard_not_met` and keeps the resolvable evidence references

#### Scenario: Legitimate descriptive claim

- **WHEN** a `descriptive` claim is `Verified` with tier `paper_table` and basis `internal_consistency`
- **THEN** synthesis leaves the verdict unchanged

### Requirement: Verified requires eligible evidence

A `Verified` verdict SHALL have at least one evidence reference, and at least one reference that is not a vision transcription. Otherwise synthesis MUST downgrade it to `Cannot be assessed` with `no_evidence` or `vision_transcription_only`.

#### Scenario: Verified without evidence

- **WHEN** a `Verified` verdict has no evidence reference
- **THEN** synthesis changes it to `Cannot be assessed` / `no_evidence`

#### Scenario: Vision-only support

- **WHEN** every evidence reference is a vision transcription
- **THEN** synthesis changes a `Verified` verdict to `Cannot be assessed` / `vision_transcription_only`

### Requirement: Confidence is recomputed from the cited tiers

Synthesis SHALL set each verdict's `evidence_confidence` to the lowest policy level implied by its evidence references, or `low` when there are none. If the value changes, a deterministic rationale SHALL replace the model's rationale and state the tier-to-confidence mapping without numbers or placeholders.

#### Scenario: High confidence on a paper table

- **WHEN** the model returns `evidence_confidence=high` with `paper_table` evidence
- **THEN** synthesis sets it to `medium` and writes a deterministic rationale

#### Scenario: Confidence already matches

- **WHEN** the model's confidence equals the policy mapping
- **THEN** the rationale is preserved

### Requirement: Recommendation is recomputed when a main verdict changes

If any main claim's verdict or confidence changes, synthesis SHALL recompute the recommendation decision with `policy.recommendation_for` and its confidence with `policy.recommendation_confidence`, using the record's reporting gaps. The recomputed recommendation MUST carry `basis_refs` to the changed claims or gaps.

#### Scenario: Main claim downgraded

- **WHEN** a main claim changes from `Verified` to `Cannot be assessed`
- **THEN** the recommendation is recomputed and a previous `Accept` cannot remain

#### Scenario: No main change

- **WHEN** no main verdict or confidence changes
- **THEN** the model recommendation is preserved

### Requirement: Overtaken summary is replaced

If a main verdict changes, synthesis SHALL replace the model summary with a short deterministic policy summary that describes the outcome without unsupported claims, numbers, or placeholders. The replacement MUST be 150 words or fewer after expansion. If no main verdict changes, the model summary is preserved.

#### Scenario: Summary claims everything is supported

- **WHEN** a main claim is downgraded to `Cannot be assessed`
- **THEN** the summary no longer states that every main claim is supported

#### Scenario: No downgrade

- **WHEN** every main verdict is unchanged
- **THEN** the model summary is preserved

### Requirement: Downgraded claims produce documented gaps

For each claim downgraded by synthesis, a `ReportingGap` of type `missing_information`, `inference=false`, SHALL be added with `basis_refs` to the claim and the evidence spans it relied on. Gap IDs MUST be unique and MUST NOT collide with the model's gaps.

#### Scenario: Predictive claim downgraded

- **WHEN** a predictive claim is downgraded
- **THEN** a reporting gap names the claim and its evidence and is not marked as inference

### Requirement: Synthesis is auditable and idempotent

The dossier metadata SHALL record, under `synthesis`, the policy version, each changed claim with prior and new verdict/confidence, whether the summary was regenerated, and whether the recommendation was recomputed. Running synthesis twice on the same record MUST make no further changes.

#### Scenario: First pass

- **WHEN** synthesis downgrades C1 and C6
- **THEN** `metadata.synthesis.changed_claims` lists both with prior and new values

#### Scenario: Second pass

- **WHEN** synthesis runs again
- **THEN** the record is unchanged and no duplicate gaps are added

### Requirement: The synthesized dossier is lint-clean

After synthesis, the linter SHALL validate the resulting record. A matrix or confidence failure caused by the model MUST NOT remain; synthesis MUST NOT hide a `Contradicted` verdict, change a claim type, add evidence, or bypass the quarantine rule.

#### Scenario: Overclaiming review

- **WHEN** the model returns predictive `Verified` on `paper_table` and `high` confidence
- **THEN** the synthesized dossier passes matrix and confidence rules

#### Scenario: Non-policy failure

- **WHEN** a placeholder is unknown or a locator does not resolve
- **THEN** synthesis leaves the failure for the linter; it does not repair it

### Requirement: The service records synthesis in debug

When `--debug` is active, the service SHALL log the reviewed dossier, the synthesis changes, and the post-synthesis pre-lint dossier. The raw `review_response` SHALL remain available.

#### Scenario: Debug synthesis

- **WHEN** a review run with `--debug` needs synthesis
- **THEN** `debug.json` contains `dossier_review`, `synthesis`, and `dossier_pre_lint` events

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
