# Design

## Context

`ReviewResponse.recommendation` is optional in the reviewer schema. The current
`review_paper` raises `ReviewError("missing_recommendation")` when it is absent,
which the service turns into a failed paper. The Review Policy already exposes
`recommendation_for` and `recommendation_confidence`; `synthesize` and the
linter use them to check the final record.

## Goals / Non-Goals

**Goals:**

- Publish a valid dossier when the reviewer omits the recommendation.
- Keep the final recommendation consistent with the policy and the linter.
- Make the fallback auditable in the dossier metadata.
- Keep the normal path and the committed mock dossier unchanged.

**Non-Goals:**

- Changing the reviewer prompt or making the recommendation required in the
  schema; a required field would fail validation before the fallback runs.
- Inventing a decision when there are no main claims.
- Retrying the reviewer automatically; a retry costs tokens and may omit the
  field again.

## Decisions

### D1. Policy fallback, not a retry

The policy is deterministic and already part of the contract. Recomputing from
the recorded claims, verdicts, gaps, and checks yields an honest recommendation
without another model call. A retry is reserved for provider failures, not for a
structurally valid response that omits one optional field.

### D2. Compute in the reviewer, finalize in synthesis

`reviewer.review_paper` can compute an initial fallback from the verdicts and
gaps so the dossier is valid before the data/code stage. `synthesize` runs after
`apply_checks`; when `metadata.recommendation_source == "policy_fallback"`, it
recomputes the decision and confidence with the final checks and gaps. This
keeps the final record aligned with the linter even when a non-ok check does not
change a claim verdict.

### D3. The fallback is explicit and traceable

The fallback uses:
- `decision = policy.recommendation_for(claims, verdicts, checks, gaps)`;
- `confidence = policy.recommendation_confidence(claims, verdicts, parse_quality)`;
- `basis_refs` = the main claim IDs (all claim IDs only when no main claim
  exists, which is the no-main-claims failure case);
- a deterministic rationale that states the reviewer omitted the recommendation
  and the policy computed it.

The dossier metadata records `recommendation_source: "policy_fallback"`. The
normal path records `"reviewer"` only if it does not change the committed mock
artifact; otherwise the metadata change is limited to the fallback.

### D4. No main claims still fails

If the policy returns `None` because there is no main claim, the existing
`no_main_claims` failure remains. The fallback never invents a decision for an
empty review.

### D5. The normal path is byte-identical

The fallback code runs only when `review.recommendation is None`. The existing
reviewer recommendation, the weak-contradiction recalculation, the mock
response, and the expected dossier stay unchanged.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| The fallback hides a model regression. | The metadata flag and the deterministic rationale make it visible in the dossier and the debug log. |
| The fallback disagrees with the linter after checks. | Synthesis recomputes policy-fallback recommendations with the final checks and gaps. |
| A paper with no main claims gets a fabricated recommendation. | The no-main-claims path still fails with `no_main_claims`. |
| The normal path changes. | The fallback is guarded by a missing recommendation; the mock artifact is compared byte for byte. |

## Migration Plan

Additive. No schema, prompt, policy-matrix, or exit-code change. Rollback
removes the fallback and restores the `missing_recommendation` failure.

## Open Questions

None.
