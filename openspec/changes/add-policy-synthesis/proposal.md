# Proposal

## Why

Real runs with OpenCode/DeepSeek return a structurally valid `ReviewResponse` but often overclaim: a `predictive` claim is marked `Verified` on `paper_table`, `evidence_confidence` is `high` when the tier maps to `medium`, and the recommendation says `Accept` while a main claim cannot be assessed. The linter correctly rejects those dossiers with exit 4, but the slice has no deterministic stage that applies the Review Policy after the model call. The result is a pipeline that can only succeed when the model follows every policy row exactly.

The full design already defines this stage: after the review, `synthesize` recomputes verdict consistency, confidence, and recommendation from the structured records. This change implements the policy-only version for the slice, without the inspector or checks.

## What Changes

- Add `review/synthesize.py` with a deterministic `synthesize(record, policy)` pass.
- A `Verified` verdict whose claim type, evidence tier, or basis does not match the matrix becomes `Cannot be assessed` with `inference_standard_not_met` (or `no_evidence` / `vision_transcription_only` where applicable). Evidence references are retained when they resolve.
- `evidence_confidence` is recomputed from the cited tiers using the policy mapping; a deterministic rationale is written when the value changes.
- The recommendation decision and confidence are recomputed with `policy.recommendation_for` and `policy.recommendation_confidence` when a main verdict or confidence changes.
- When a main verdict changes, the model summary is replaced with a short deterministic policy summary, and a `ReportingGap` is added for each downgraded claim. The recommendation gets `basis_refs` to the changed claims and gaps.
- The synthesis changes are recorded in `DossierRecord.metadata["synthesis"]`, including prior and new values.
- `ReviewService` calls synthesis after `review_paper`, before lint and repair. The debug log records the reviewed dossier, the synthesis changes, and the post-synthesis pre-lint dossier.
- The mock expected dossier is unchanged because its claims already satisfy the matrix.

## Capabilities

### New Capabilities

- `policy-synthesis`: deterministic application of the Review Policy matrix, confidence mapping, and recommendation function to a review record before validation.

### Modified Capabilities

None.

## Impact

- New `src/aivony/review/synthesize.py`, `src/aivony/service/review_service.py`, `src/aivony/review/__init__.py`, `tests/test_synthesize.py`, `tests/test_service.py`, `README.md`.
- No change to the dossier schema, linter rules, policy matrix, or exit codes.
- The expected mock dossier remains the same; real-model overclaims that violate the matrix are downgraded instead of failing validation.
