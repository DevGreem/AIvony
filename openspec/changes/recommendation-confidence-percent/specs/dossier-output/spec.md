# Spec Delta

## MODIFIED Requirements

### Requirement: The matrix, confidence, and recommendation are enforced

Every `Verified` SHALL match the claim-type, evidence-tier, and basis matrix. Per-claim
`evidence_confidence` MUST match the tier mapping. `Recommendation.confidence_percent`
MUST be an integer from 0 to 100, `Recommendation.confidence` MUST equal the level derived
from it (`low` 0–39, `medium` 40–69, `high` 70–100), and the recommendation rationale
MUST be non-empty. The recommendation percentage MUST NOT be rejected for being higher
than the deterministic rubric suggests; the recommendation decision MUST match the
deterministic function.

#### Scenario: Contradicted main claim with high confidence

- **WHEN** a main claim is `Contradicted` and the recommendation percentage is 85
- **THEN** validation does not fail on the percentage alone, and it fails only if the
  recommendation decision does not match the policy function

#### Scenario: Percentage and level disagree

- **WHEN** a dossier records `confidence_percent` 72 with `confidence` `medium`
- **THEN** validation fails

#### Scenario: Missing percentage in a v2 dossier

- **WHEN** a dossier with `schema_version` 2 has no `recommendation.confidence_percent`
- **THEN** validation fails

#### Scenario: Wrong recommendation

- **WHEN** the central claim is `Contradicted` and the recommendation is `Minor revision`
- **THEN** validation fails

## REMOVED Requirements

### Requirement: Rendered confidence shows the rubric band

**Reason**: The exact recommendation percentage replaces the rubric band; the band is no longer rendered, and per-claim evidence confidence is not rendered at all.

**Migration**: Render `recommendation.confidence_percent` with the derived level (for example `55% (medium)`). Keep each verdict's `evidence_confidence` in `dossier.json` as the tier-mapped audit value.

## ADDED Requirements

### Requirement: Rendered recommendation confidence shows the exact percentage

The Markdown dossier and the run index SHALL render the recommendation confidence as the
reviewer's integer percentage followed by the derived level in parentheses, for example
`72% (high)`. The rendered explanation MUST state that the percentage is the reviewer's
confidence score, not a calibrated probability. A legacy record without a percentage MAY
render the level alone.

#### Scenario: Recommendation percentage

- **WHEN** a dossier has `confidence_percent` 72 and `confidence` `high`
- **THEN** `dossier.md` shows `- **Confidence:** 72% (high)` and `index.md` shows
  `72% (high)` in the Confidence cell

#### Scenario: Legacy record

- **WHEN** a rendered record has a level but no percentage
- **THEN** the renderer shows the level alone instead of failing

#### Scenario: Not a probability

- **WHEN** the index or the README explains the percentage
- **THEN** it states that the value is the reviewer's confidence score, not a calibrated
  probability

### Requirement: Per-claim confidence is JSON-only

Per-claim evidence confidence SHALL NOT be rendered in Markdown. It SHALL remain in
`dossier.json` as the tier-mapped audit value. The canonical JSON MUST include
`recommendation.confidence_percent` and the derived `recommendation.confidence`, and MUST
keep each verdict's `evidence_confidence`.

#### Scenario: Per-claim confidence is not rendered

- **WHEN** a verdict has `evidence_confidence` `medium`
- **THEN** the Markdown main-claims table and evidence check show no confidence value

#### Scenario: JSON keeps the audit value

- **WHEN** a dossier is published as JSON
- **THEN** the recommendation carries `confidence_percent` and `confidence`, and every
  verdict keeps `evidence_confidence`
