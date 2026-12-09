# Proposal

## Why

The dossier schema requires a “Questions for the authors” section, but the reviewer often returns an empty list and nothing derives questions from the reporting gaps. In the paper-01 run the dossier had `_None recorded_` even though gap G1 explicitly said that held-out validation was missing. That is a real dossier-quality gap: the reader is told what is missing but not asked for it.

The model is not reliable at producing this section. The synthesis stage already builds structured `ReportingGap` records; it can derive one question per missing-information gap deterministically, without a new model call.

## What Changes

- `synthesize` adds one `Question` per `ReportingGap` of type `missing_information` when no existing question references that gap.
- The question carries `basis_refs` to the gap id and the gap's own references, `inference=false`, and a text that names the gap and restates it.
- Existing questions that already reference the gap are reused; a second synthesis pass adds nothing.
- `metadata.synthesis.questions_added` records the gap ids added in the pass.
- Questions are added even when no claim verdict or confidence changes, so a correct review with an existing gap still gets the author question.
- The expected mock dossier is unchanged because it has no gaps.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `policy-synthesis`: missing-information gaps now produce author questions with resolvable basis references.

## Impact

- `src/aivony/review/synthesize.py`, `tests/test_synthesize.py`, `README.md`.
- No schema, policy matrix, linter rule, or exit-code change.
- The main `policy-synthesis` spec gains one requirement when the change is archived.
