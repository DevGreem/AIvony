# Design

## Context

`apply_checks` runs after the review call and before `synthesize`. The reviewer
materializes `EvidenceRef`s from visible spans and assigns each verdict a tier
and a basis code. The deterministic stage then runs at most two checks and can
change a verdict.

The current downgrade rule is unconditional: any non-ok check for a claim turns
that claim into `Cannot be assessed / no_evidence` unless it is already
`Contradicted`. That is correct when the claim depended on the check. It is
wrong when the check was only supplementary and the reviewer already cited
paper evidence that the matrix accepts. Paper 01 hit the second case: six
descriptive claims cited the paper's own table, five checks found no template,
and the dossier lost five valid verdicts.

The matrix (`policy.CLAIM_MATRIX`) already defines which tier and basis
combinations allow `Verified`. `descriptive` accepts `paper_table`,
`transcription`, and the data tiers with `internal_consistency` or `none`.
`predictive`, `causal`, `prevalence`, `comparative`, and `mechanistic` accept
only data tiers with design-specific bases; there is no single safe basis to
infer for them.

## Goals / Non-Goals

**Goals:**

- Keep a `Verified` verdict whose cited evidence already satisfies the matrix
  when a supplementary check does not run.
- Record the skipped check in the data/code section and in metadata so the
  dossier explains why the check did not change the verdict.
- Audit the inferred basis for a descriptive claim whose basis was omitted.
- Keep the normal `ok` support/contradiction behavior and the mock dossier
  byte-identical.

**Non-Goals:**

- Replacing the review policy, the claim matrix, or the prompt.
- Treating a check that did not run as evidence.
- Inferring a design basis for predictive, causal, prevalence, comparative, or
  mechanistic claims.
- Adding a new evidence tier, check template, or schema field.

## Decisions

### D1. A non-ok check only downgrades unsupported claims

`apply_checks` now evaluates support before the downgrade. Support means:

- the current verdict is `Verified`;
- at least one `EvidenceRef` has `matches_claim is True` and is not a vision
  transcription;
- that reference's tier and the verdict's basis satisfy
  `policy.verified_allowed`.

If support exists, the verdict and its confidence are left untouched, no
reporting gap is added, and the check is recorded under
`metadata.checks.not_applied_due_to_existing_evidence` as claim and check IDs.
If support does not exist, the historical downgrade applies with the check
status as the reason.

This keeps the `add-deterministic-data-checks` rule honest: a check that does
not run still downgrades a claim that depended on it, because that claim has no
matrix-valid citation.

Alternative considered: skip the downgrade whenever the verdict has any
evidence reference. Rejected: a `Verified` verdict with only a vision
transcription or a `none` tier would survive a check failure it actually needs.

### D2. The descriptive omission has one safe fallback

`review/synthesize.py` runs after the checks. When a `Verified` verdict has
`basis_code is none`, no vision-only support, and a strongest non-vision tier of
`paper_table` or `transcription`, synthesis records `internal_consistency` if
`policy.verified_allowed` accepts the combination. The change is recorded in
`metadata.basis_fallback` with the claim IDs, prior basis, and new basis.
`evidence_confidence` and the rationale are recomputed from the same tiers, so
the dossier stays internally consistent.

The fallback is deliberately restricted to `descriptive` and to the paper's own
table or a transcription: that is the combination where "the paper's own
reported numbers agree" is the only defensible basis. The design explicitly
does not infer `out_of_sample`, `randomized`, `denominator_and_frame`,
`comparator_and_test`, or `perturbation_or_assay`; a wrong basis would be worse
than an honest `Cannot be assessed`.

### D3. The check stays supplementary

An `ok` match still adds its evidence and can upgrade a claim when the matrix
allows the check tier and basis. An `ok` strong-tier mismatch still becomes
`Contradicted`. An `ok` weak-tier mismatch still becomes a documented finding
and keeps the verdict. The new rule only changes the non-ok path, and it never
upgrades a claim.

### D4. Ordering

Synthesis runs after `apply_checks` in the service. For a descriptive claim the
matrix already accepts `basis: none`, so `apply_checks` can recognize the
support without mutating the basis; synthesis then records the more specific
`internal_consistency` fallback. `apply_checks` applies the same conservative
fallback when it evaluates support, so the two stages agree if the matrix later
requires the explicit basis. No new ordering, model call, or stage is added.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A stale `Verified` verdict survives a failed check it needed. | Support requires a matching non-vision reference whose tier and basis pass the matrix; the check can still contradict on `ok`. |
| A `no_template` check hides a dependency. | The check remains in `data_code_check.checks` with its status and is listed in metadata; the summary counts it under `no template`. |
| The inferred basis overstates the evidence. | Only `descriptive` + paper table/transcription maps to `internal_consistency`; every other combination keeps the downgrade. |
| The mock dossier changes. | The mock already records `internal_consistency`; a byte comparison is part of verification. |
| A future matrix change breaks the fallback silently. | The fallback calls `policy.verified_allowed` before applying; a rejected combination is not inferred. |

## Migration Plan

No schema, store, or dossier-format change. Existing dossiers remain readable.
A re-review applies the new rule and records the skipped checks in metadata.

## Open Questions

None. Whether a later change should infer design bases for other claim types is
out of scope and would need its own matrix review.
