# Spec Delta

## ADDED Requirements

### Requirement: A missing reviewer recommendation is recomputed from the policy

If the reviewer response omits the recommendation, the system SHALL compute the
decision and confidence deterministically with the Review Policy from the final
claims, verdicts, reporting gaps, and data/code checks, and SHALL publish the
dossier instead of failing the paper. The dossier metadata MUST record that the
recommendation came from the policy fallback. A review with no main claim MUST
remain a failed system record; the fallback MUST NOT invent a decision for an
empty review.

#### Scenario: Omitted recommendation

- **WHEN** the reviewer returns a valid response without a recommendation
- **THEN** the dossier is published with the policy decision and confidence, and
  its metadata names the policy fallback

#### Scenario: Omitted recommendation with a failed check

- **WHEN** the reviewer omits the recommendation and a data/code check is not
  `ok`
- **THEN** the final recommendation is the policy's major revision and the
  dossier passes the linter

#### Scenario: Normal recommendation

- **WHEN** the reviewer returns a recommendation
- **THEN** the existing path is unchanged and the committed mock dossier is
  byte-identical

#### Scenario: No main claim

- **WHEN** the review has no main claim
- **THEN** the paper remains a failed system record with `no_main_claims` and no
  fabricated recommendation
