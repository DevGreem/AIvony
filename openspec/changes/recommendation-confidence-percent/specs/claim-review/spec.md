# Spec Delta

## MODIFIED Requirements

### Requirement: The review response has a closed schema

The review response SHALL contain a summary draft, claims with their types, evidence
candidates, provisional verdicts with basis codes and evidence confidence, a data and
code plan, vision needs, derived values, reporting gaps, questions, and a recommendation
that carries a confidence percentage. The recommendation confidence level MUST be derived
from the percentage by the policy; the model MUST NOT choose the level. A response with
unknown fields or a fourth verdict MUST be rejected.

#### Scenario: Unknown field

- **WHEN** the response contains a field outside the schema
- **THEN** the response is rejected

#### Scenario: Valid response

- **WHEN** every required field is present and valid
- **THEN** the review record is stored

#### Scenario: Recommendation percentage

- **WHEN** the reviewer returns a recommendation with `confidence_percent` of 72
- **THEN** the dossier records `confidence_percent` 72 and derives `confidence` `high`

#### Scenario: Model returns a level

- **WHEN** the reviewer response includes a recommendation level instead of a percentage
- **THEN** the response is rejected by the closed schema
