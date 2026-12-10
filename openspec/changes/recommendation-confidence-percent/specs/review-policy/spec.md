# Spec Delta

## MODIFIED Requirements

### Requirement: The two confidence scales are distinct and enforced

`Verdict.evidence_confidence` SHALL use `high`, `medium`, or `low` under the evidence-tier
mapping, and the linter MUST enforce the lowest implied level. `Recommendation.confidence`
SHALL be derived from `Recommendation.confidence_percent`: `low` 0–39, `medium` 40–69,
`high` 70–100. The recommendation percentage SHALL be the reviewer's integer 0–100 and
MUST NOT be chosen by the model as a level or forced to a rubric level by the linter. Both
values MUST carry a one-sentence rationale.

#### Scenario: A main claim is contradicted

- **WHEN** any main claim is `Contradicted`
- **THEN** the recommendation decision follows the deterministic function, and the
  reviewer's confidence percentage is preserved; the linter does not force it to `low`

#### Scenario: All main claims verified with author data

- **WHEN** every main claim is `Verified` and at least one uses `author_data`
- **THEN** the reviewer may choose a percentage of 70 or more and the derived level is
  `high`

#### Scenario: The parse is degraded

- **WHEN** the parse quality reports any skipped page or zero spans
- **THEN** the reviewer's percentage is preserved, and the rationale must account for it;
  the linter does not force a level

#### Scenario: A claim rests on a transcription

- **WHEN** a claim's only evidence is a `transcription`
- **THEN** its `evidence_confidence` is `low` (unchanged)

#### Scenario: Percentage and level disagree

- **WHEN** a dossier records `confidence_percent` 72 with `confidence` `medium`
- **THEN** the linter rejects the dossier
