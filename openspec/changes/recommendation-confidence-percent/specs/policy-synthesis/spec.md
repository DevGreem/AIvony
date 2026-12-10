# Spec Delta

## MODIFIED Requirements

### Requirement: Confidence is recomputed from the cited tiers

Synthesis SHALL set each verdict's `evidence_confidence` to the lowest policy level
implied by its evidence references, or `low` when there are none. If the value changes, a
deterministic rationale SHALL replace the model's rationale and state the tier-to-confidence
mapping without numbers or placeholders. This rule applies only to
`Verdict.evidence_confidence`; it MUST NOT change `Recommendation.confidence_percent`,
which remains the reviewer's value. A confidence-only change MUST be recorded in
`metadata.synthesis.changed_claims` with reason `confidence_recomputed` and MUST NOT
trigger a recommendation recomputation or a summary regeneration.

#### Scenario: High confidence on a paper table

- **WHEN** the model returns `evidence_confidence=high` with `paper_table` evidence
- **THEN** synthesis sets it to `medium` and writes a deterministic rationale

#### Scenario: Confidence already matches

- **WHEN** the model's confidence equals the policy mapping
- **THEN** the rationale is preserved

#### Scenario: Recommendation percentage is not a tier value

- **WHEN** synthesis normalizes a verdict's evidence confidence
- **THEN** `Recommendation.confidence_percent` is unchanged

#### Scenario: Confidence-only change

- **WHEN** the only change in a synthesis pass is a verdict's `evidence_confidence`
- **THEN** the change is recorded with reason `confidence_recomputed`, and the
  recommendation and the summary are unchanged

### Requirement: Recommendation is recomputed when a main verdict changes

If any main claim's verdict value changes, or a new missing-information gap is added,
synthesis SHALL recompute the recommendation decision with `policy.recommendation_for`
using the record's reporting gaps. It SHALL preserve the reviewer's
`confidence_percent` and clamp it to the maximum of the level implied by
`policy.recommendation_confidence` for the recomputed record. The clamp MUST be recorded
under `metadata.synthesis.recommendation_confidence` with the prior percent, the new
percent, and the cap. A confidence-only change MUST NOT recompute the recommendation. The
recomputed recommendation MUST carry `basis_refs` to the changed claims or gaps.

#### Scenario: Main claim downgraded

- **WHEN** a main claim changes from `Verified` to `Cannot be assessed`
- **THEN** the recommendation decision is recomputed and a previous `Accept` cannot remain

#### Scenario: Reviewer percentage is capped

- **WHEN** the reviewer returned `confidence_percent=90` and a recomputed record implies
  `medium`
- **THEN** the recommendation keeps `confidence_percent=69`, the derived level `medium`,
  and the metadata records the 90 → 69 clamp

#### Scenario: Reviewer percentage is below the cap

- **WHEN** the reviewer returned `confidence_percent=55` and the recomputed record implies
  `high`
- **THEN** the recommendation keeps `confidence_percent=55` and the derived level `medium`

#### Scenario: No main change

- **WHEN** no main verdict value changes, no new gap is added, and the record carries a
  reviewer recommendation
- **THEN** the model recommendation and its percentage are preserved

#### Scenario: Confidence-only change

- **WHEN** only a per-claim `evidence_confidence` changes
- **THEN** the recommendation is not recomputed

### Requirement: Overtaken summary is replaced

If a main claim's verdict value changes, synthesis SHALL replace the model summary with a
short deterministic policy summary that describes the outcome without unsupported claims,
numbers, or placeholders. The replacement MUST be 150 words or fewer after expansion. If
only a confidence changes, the model summary MUST be preserved byte-identical.
`metadata.synthesis.summary_regenerated` MUST reflect a main value change only.

#### Scenario: Summary claims everything is supported

- **WHEN** a main claim is downgraded to `Cannot be assessed`
- **THEN** the summary no longer states that every main claim is supported

#### Scenario: Confidence-only change

- **WHEN** the only change is a per-claim `evidence_confidence`
- **THEN** the model summary is preserved byte-identical and
  `summary_regenerated` is false

#### Scenario: No downgrade

- **WHEN** every main verdict is unchanged
- **THEN** the model summary is preserved

### Requirement: Synthesis is auditable and idempotent

The dossier metadata SHALL record, under `synthesis`, the policy version, each changed
claim with prior and new verdict/confidence, whether the summary was regenerated, whether
the recommendation was recomputed, and, when the recomputation changes the percentage, the
prior and new confidence percentages and the cap. Running synthesis twice on the same
record MUST make no further changes.

#### Scenario: First pass

- **WHEN** synthesis downgrades C1 and C6
- **THEN** `metadata.synthesis.changed_claims` lists both with prior and new values

#### Scenario: Second pass

- **WHEN** synthesis runs again
- **THEN** the record is unchanged and no duplicate gaps are added

#### Scenario: Recommendation confidence cap

- **WHEN** a recomputation clamps the recommendation percentage
- **THEN** `metadata.synthesis.recommendation_confidence` records the prior percent, the
  new percent, and the cap

#### Scenario: Policy fallback second pass

- **WHEN** a record already carries a policy-fallback recommendation and synthesis runs
  again, recomputing the same recommendation
- **THEN** the record is unchanged and the prior synthesis audit is preserved
