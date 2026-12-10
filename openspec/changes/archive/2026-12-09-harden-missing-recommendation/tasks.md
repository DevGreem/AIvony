# Tasks

## 1. Fallback

- [x] 1.1 In `review/reviewer.py`, replace the `missing_recommendation` failure
  with a policy fallback: decision, confidence, main-claim basis refs, a
  deterministic rationale, and `metadata.recommendation_source =
  "policy_fallback"` (commit `dc4c6c6`).
- [x] 1.2 Keep the failure only when the policy returns no decision because no
  main claim exists (`no_main_claims`).
- [x] 1.3 In `review/synthesize.py`, recompute a policy-fallback recommendation
  with the final verdicts, checks, and gaps so it matches the linter.
- [x] 1.4 Keep the normal reviewer recommendation path and the committed mock
  dossier byte-identical.

## 2. Tests

- [x] 2.1 A reviewer payload without `recommendation` publishes a dossier with
  the policy decision, the fallback metadata, and a clean lint
  (`test_review_paper_derives_a_missing_recommendation_from_policy`).
- [x] 2.2 The same case with a non-ok data/code check yields the policy's major
  revision and a clean lint (`test_policy_fallback_recomputes_after_a_non_ok_check`).
- [x] 2.3 A payload with a recommendation follows the existing path unchanged.
- [x] 2.4 A payload with no main claim still fails with `no_main_claims`, without
  a fabricated recommendation.

## 3. Verification

- [x] 3.1 `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and
  `uv run openspec validate harden-missing-recommendation --strict` pass
  (`872 passed, 27 skipped` on the integrated branch).
- [x] 3.2 `uv run aivony review examples/mini_paper --mock` produces a dossier
  byte-identical to `examples/expected_out/mini_paper/`.
- [x] 3.3 The fallback source and the policy recommendation are recorded without
  a prompt or a key.

## Workflow follow-up

- Sync the `claim-review` delta into the main spec when the change is archived.
  Do not archive before the user approves.
