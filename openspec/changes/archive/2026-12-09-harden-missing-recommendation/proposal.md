# Proposal

## Why

A real paper-01 run failed at the review phase with
`missing_recommendation`: the reviewer returned a valid JSON response with
`recommendation: null`, and the pipeline turned that into a failed paper. The
reviewer response schema makes the recommendation optional, and the policy
already knows how to derive a decision from the claims, verdicts, gaps, and
data/code checks. Failing the whole paper over one omitted optional field is
avoidable and loses every verdict the model did produce.

## What Changes

- When the reviewer response omits the recommendation, compute the decision and
  confidence deterministically with the Review Policy from the final claims,
  verdicts, reporting gaps, and data/code checks.
- Record the fallback in the dossier metadata (`recommendation_source =
  "policy_fallback"`) and use a deterministic rationale and claim basis refs.
- Recompute the fallback after the data/code checks and synthesis so the final
  recommendation agrees with the policy the linter evaluates.
- Keep the existing failure only when there are no main claims; then the paper
  remains a failed `no_main_claims` system record.
- Leave the normal reviewer recommendation path unchanged; the committed mock
  dossier stays byte-identical.
- Add tests for the omitted recommendation, the omitted recommendation plus a
  non-ok check, and the unchanged normal path.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `claim-review`: a missing reviewer recommendation is recomputed from the
  policy instead of failing the paper.

## Impact

- `src/aivony/review/reviewer.py`: the missing-recommendation fallback and the
  metadata source flag.
- `src/aivony/review/synthesize.py`: recompute a policy-fallback recommendation
  with the final checks and gaps.
- `tests/test_review.py`, `tests/test_synthesize.py`, `tests/test_service.py`
  (only where the service-level behavior is covered).
- No change to the dossier schema, the policy matrix, the reviewer prompt, the
  expected mock dossier, or the exit-code contract. A paper with no main claims
  still fails.

## Sequencing

- Priority: P0; robustness for the hidden set and the final run.
- Depends on: none; it uses the existing policy API.
- Blocks: none. It can land independently of the resolver and UI changes.
