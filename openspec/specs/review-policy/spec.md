# review-policy Specification

## Purpose
Defines the normative vocabulary and decision rules that make every verdict consistent across the prompt, the linter, and the rendered dossier. It is the written oracle for the review, not a description of a specific model.

## Requirements

### Requirement: Claims carry an explicit type and source

Each claim SHALL carry exactly one of the seven claim types and a source of `trigger`, `classifier`, `reviewer_dispute`, or `author`. The review call can raise a claim's standard, but a lower type MUST be accompanied by a structured type dispute recording the original type, proposed type, and reason.

#### Scenario: Review lowers a type without a dispute

- **WHEN** the review call changes a `causal` claim to `descriptive` and returns no type dispute
- **THEN** the linter rejects the dossier with a missing-dispute finding

#### Scenario: Review raises the evidence standard

- **WHEN** the review call changes a `descriptive` claim to `causal` with a rationale
- **THEN** the raised type is accepted and the change is recorded with its source

### Requirement: Verified requires a matrix row

`Verified` SHALL be allowed only when the claim type, evidence tier, and `basis_code` form a row of the total evidence matrix. Any other combination SHALL be `Contradicted` when a conflicting span exists, and `Cannot be assessed` otherwise.

#### Scenario: Causal claim supported only by a paper table

- **WHEN** a `causal` claim is marked `Verified` on a `paper_table` tier
- **THEN** the linter rejects the verdict because the matrix has no such row

#### Scenario: Descriptive claim supported by a paper table

- **WHEN** a `descriptive` claim is marked `Verified` on a `paper_table` tier with `internal_consistency`
- **THEN** the verdict is accepted

#### Scenario: Prevalence claim supported only by a transcription

- **WHEN** a `prevalence` claim is marked `Verified` on a `transcription` tier
- **THEN** the verdict is rejected

#### Scenario: Novelty claim

- **WHEN** any `novelty` claim is marked `Verified`
- **THEN** the verdict is rejected and the claim cannot be assessed

### Requirement: Evidence tiers and source kinds are separate

Evidence SHALL be ordered `independent_data` > `author_data` > `processed_data` > `paper_table` > `transcription` > `none`. A vision transcription SHALL be recorded as `transcription` with source kind `vision_transcription`, and it MUST NOT be the sole support for a `Verified` verdict.

#### Scenario: Vision transcription is the only support

- **WHEN** a `Verified` claim has only an evidence reference with source kind `vision_transcription`
- **THEN** the linter rejects it with reason code `vision_transcription_only`

#### Scenario: Descriptive claim on a transcription

- **WHEN** a `descriptive` claim is marked `Verified` on a `transcription` tier
- **THEN** the verdict is accepted and the prose states that the paper reports the value

### Requirement: The verdict vocabulary is closed

The dossier SHALL use exactly three verdicts: `Verified`, `Contradicted`, and `Cannot be assessed`. Reason codes SHALL come from the policy vocabulary. `pipeline_error`, `model_unavailable`, `too_long`, and `failed` SHALL be claim statuses, never verdicts.

#### Scenario: A fourth verdict appears

- **WHEN** a review response contains a verdict outside the three allowed values
- **THEN** the response is rejected and the claim is not published with that verdict

#### Scenario: A pipeline error affects a claim

- **WHEN** a claim has status `pipeline_error`
- **THEN** it is excluded from verdict counts and shown as a system failure, not as a scientific conclusion

### Requirement: Contradicted requires a conflicting span

A `Contradicted` verdict SHALL require at least one evidence reference whose value or statement conflicts with the claim at a resolvable span. A `paper_table` or `transcription` mismatch SHALL be recorded as a data-integrity finding, not a scientific `Contradicted`; an inferential `Contradicted` MUST use `author_data`, `processed_data`, or `independent_data`.

#### Scenario: Reported value conflicts with the paper's own table

- **WHEN** a claim's value differs from the cited paper table
- **THEN** the finding is a `data_integrity_finding` and the claim is not marked as a scientific `Contradicted`

#### Scenario: Inferential contradiction on a transcription

- **WHEN** a `causal` claim is marked `Contradicted` using only a `transcription` tier
- **THEN** the verdict is rejected

#### Scenario: Contradiction with author data

- **WHEN** an inferential claim is marked `Contradicted` with a conflicting `author_data` span and a resolvable locator
- **THEN** the verdict is accepted

### Requirement: The two confidence scales are distinct and enforced

`Recommendation.confidence` SHALL use `high`, `medium`, or `low` under the recommendation rubric. `Verdict.evidence_confidence` SHALL use `high`, `medium`, or `low` under the evidence-tier mapping. The lowest matching level SHALL win, and both values MUST carry a one-sentence rationale.

#### Scenario: A main claim is contradicted

- **WHEN** any main claim is `Contradicted`
- **THEN** the recommendation confidence is `low` and cannot be `high`

#### Scenario: All main claims verified with author data

- **WHEN** every main claim is `Verified` and at least one uses `author_data`
- **THEN** the recommendation confidence can be `high`

#### Scenario: The parse is degraded

- **WHEN** the parse quality reports any skipped page or zero spans
- **THEN** the recommendation confidence is `low`

#### Scenario: A claim rests on a transcription

- **WHEN** a claim's only evidence is a `transcription`
- **THEN** its `evidence_confidence` is `low`

### Requirement: The recommendation function is deterministic

The recommendation SHALL apply the first matching rule and MUST NOT combine rules: `Reject` if the central claim is `Contradicted`; `Major revision` if any main claim is `Contradicted`, any key analysis is `Cannot be assessed`, or any main claim is `Cannot be assessed`; `Minor revision` if the only gaps are reporting gaps; `Accept` if every main claim is `Verified`; and `failed` if no main claim was extracted.

#### Scenario: Central claim is contradicted

- **WHEN** the central claim is `Contradicted` and every other main claim is `Verified`
- **THEN** the recommendation is `Reject`

#### Scenario: A non-central main claim is contradicted

- **WHEN** a main claim other than the central one is `Contradicted`
- **THEN** the recommendation is `Major revision`

#### Scenario: Only reporting gaps remain

- **WHEN** every main claim is `Verified` or `Cannot be assessed` and the only gaps are reporting gaps
- **THEN** the recommendation is `Minor revision`

#### Scenario: All main claims are verified

- **WHEN** every main claim is `Verified`
- **THEN** the recommendation is `Accept`

#### Scenario: No main claim was extracted

- **WHEN** extraction returns no main claim
- **THEN** the paper is marked `failed` with reason `no_main_claims`

### Requirement: Main, central, and key are stored fields

A main claim SHALL be a claim the abstract or results conclusion presents, or one of the extractor's marked main claims. A central claim SHALL be the single title or abstract finding, at most one per paper. A key analysis SHALL be a data or code check attached to a main claim. These values MUST be read from the record, not inferred from prose.

#### Scenario: Several claims qualify as central

- **WHEN** the record marks two claims as central
- **THEN** the linter rejects the dossier

#### Scenario: Central claim selection

- **WHEN** several claims qualify as the paper's main finding
- **THEN** the first one in the abstract is stored as central

### Requirement: The policy is a single versioned source

The matrix, basis codes, confidence rules, and recommendation rules SHALL live in one versioned policy. The prompt and the linter MUST derive their compatibility rules from it, and the policy version MUST be recorded with every dossier.

#### Scenario: Every claim type has a total mapping

- **WHEN** the policy is loaded
- **THEN** each of the seven claim types has a defined outcome for every evidence tier and basis combination

#### Scenario: Policy version drift

- **WHEN** a dossier records a policy version different from the run's policy version
- **THEN** the linter rejects the dossier
