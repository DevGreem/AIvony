# Design

## Context

`add-core-review-slice` promotes the review record to the dossier and lets the linter reject it. Real OpenCode/DeepSeek runs produce valid `ReviewResponse` JSON but overclaim: predictive claims on `paper_table`, `evidence_confidence=high` on `paper_table`, and `Accept` while a main claim cannot be assessed. The model changes its claim set and confidence between runs, so prompt-only fixes are not reliable.

The full design has a `synthesize` stage after the review and checks. This change implements the policy-only version: no inspector, no code execution, no new evidence. It applies the existing matrix, confidence mapping, and recommendation function to the structured record.

## Goals / Non-Goals

**Goals:**

- A `Verified` verdict that violates the matrix becomes `Cannot be assessed` deterministically.
- Per-claim confidence follows the cited tier mapping.
- The recommendation and summary no longer contradict the final verdicts.
- The linter accepts the resulting dossier when the remaining rules pass.
- The transformation is auditable and idempotent.

**Non-Goals:**

- Adding evidence, changing claim types, resolving placeholders, or inventing checks.
- Running data/code checks or the inspector.
- A model call to rewrite the summary.
- Changing the policy matrix, dossier schema, or linter rules.

## Decisions

### D1. Strongest tier for the matrix, weakest for confidence

The matrix check uses the strongest cited evidence tier, matching the linter's `check_matrix`. The per-claim confidence uses the lowest level implied by any cited tier, matching the linter's `check_confidence`. A claim whose strongest tier is `paper_table` cannot be `Verified` for a predictive/causal/prevalence/comparative/mechanistic claim, even if it also cites a weaker transcription.

### D2. Downgrade, do not contradict

A matrix-invalid `Verified` becomes `Cannot be assessed` with `inference_standard_not_met` and basis `none`. Evidence references are kept because they still resolve and explain what was considered; the linter accepts a `Cannot` with non-conflict refs and a non-`evidence_supports` reason. A no-evidence `Verified` becomes `no_evidence`; a vision-only `Verified` becomes `vision_transcription_only`.

### D3. Deterministic confidence and rationale

Synthesis sets `evidence_confidence` to the policy mapping of the lowest cited tier (or `low` when there are no refs). When it changes, the rationale becomes a short policy sentence, e.g. “Synthesized: the cited paper_table evidence maps to medium confidence.” The model's rationale is preserved when the value already matches, so the expected mock dossier is unchanged.

### D4. Recommendation and summary follow the final verdicts

If any main verdict or confidence changes, the recommendation is recomputed with `policy.recommendation_for` and `policy.recommendation_confidence`; `basis_refs` name the changed claims/gaps. The model summary is replaced with a deterministic policy summary that states that some main claims could not be assessed, without numbers or placeholders. If no main value changes, the model recommendation and summary are kept.

### D5. Gaps are added, not inferred

Each downgraded claim gets a `ReportingGap` of type `missing_information`, `inference=false`, with the claim and its evidence spans in `basis_refs`. IDs are prefixed `GS` and checked against existing gap IDs. This gives the recommendation a resolvable basis and tells the reader why the claim was downgraded.

### D6. Audit metadata and idempotence

`DossierRecord.metadata["synthesis"]` records the policy version, changed claims with prior/new verdict and confidence, summary regeneration, and recommendation recomputation. Synthesis is a pure function over a frozen record; a second pass sees no invalid `Verified` values and no confidence mismatches, so it returns the same record and does not add duplicate gaps.

### D7. Service integration and debug

`ReviewService` calls `synthesize` after `review_paper` and after attaching excluded files/warnings, before `lint` and `repair`. With `--debug`, it logs `dossier_review` (pre-synthesis), `synthesis` (changes), and `dossier_pre_lint` (post-synthesis). The raw `review_response` remains the first diagnostic artifact.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A model summary is replaced and loses nuance. | Only when a main verdict changes; the structured evidence, gaps, and questions remain. The summary is short and honest. |
| Synthesis hides a model overclaim rather than improving the model. | It applies the published matrix; the `metadata.synthesis` audit records every downgrade. It does not invent evidence or change claim types. |
| The matrix uses the strongest tier while confidence uses the weakest. | This mirrors the linter exactly: the strongest tier decides whether the row exists; the weakest tier caps confidence. |
| Gap inflation. | One gap per downgraded claim, deterministic ID, idempotent second pass. |
| Degrading a `Contradicted` verdict. | Synthesis only downgrades `Verified`; contradictions are left to the review/linter rules. |

## Migration Plan

Additive. The expected mock dossier is unchanged because its claims already satisfy the matrix and confidence mapping. Real overclaiming reviews now synthesize to a lint-clean `Cannot be assessed`/`Major revision` dossier instead of failing. No DB migration; the existing `DossierRecord.metadata` carries the audit. Rollback is removing the service call and the module.

## Open Questions

None for the policy-only stage. Summary rewriting by a model call, data/code checks, and cross-claim synthesis remain in the later checks/synthesis change.
