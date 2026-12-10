# Spec Delta

## Purpose

Presents confidence in rendered artifacts as the percentage band of the policy rubric while the canonical dossier keeps the discrete enum.

## ADDED Requirements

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
