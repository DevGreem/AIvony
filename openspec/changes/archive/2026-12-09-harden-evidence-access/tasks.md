# Tasks

## 1. Apply checks

- [x] 1.1 In `inspect/apply.py`, skip the downgrade for a `Verified` claim whose
  matching, non-vision evidence satisfies the matrix; record the check under
  `metadata.checks.not_applied_due_to_existing_evidence` and add no
  `no_evidence` gap (`_has_matrix_support`; commit `a8ab756`).
- [x] 1.2 Keep the historical downgrade for a `Verified` claim without valid
  support and for every non-`Verified` verdict; keep `ok` match and mismatch
  behavior unchanged (`test_apply_non_ok_checks_downgrade_only_unsupported_claims`,
  `test_apply_failed_check_downgrades_a_verified_claim_without_evidence`,
  `test_apply_ok_match_adds_evidence_to_an_already_verified_claim`).
- [x] 1.3 Apply the same conservative descriptive fallback when evaluating
  support so `apply_checks` and `synthesize` agree (`_support_basis`).

## 2. Synthesis

- [x] 2.1 In `review/synthesize.py`, infer `internal_consistency` for a
  `Verified` descriptive claim with `basis_code none` whose strongest
  non-vision tier is `paper_table` or `transcription`, after
  `policy.verified_allowed` accepts it (`_inferred_basis`;
  `test_descriptive_basis_fallback_is_recorded_without_a_gap`).
- [x] 2.2 Do not infer a basis for predictive, causal, prevalence, comparative,
  or mechanistic claims; they keep the downgrade path
  (`test_paper_01_like_evidence_survives_supplementary_no_template_checks`,
  `test_descriptive_basis_is_not_inferred_from_author_data`).
- [x] 2.3 Record the fallback in `metadata.basis_fallback` without changing the
  prompt version, schema, or mock response (asserted in both synthesis tests;
  commit `a8ab756`).

## 3. Tests

- [x] 3.1 Add the paper-01-like case: six descriptive `Verified` claims with
  paper-table evidence, five `no_template` checks, one predictive claim without
  a matrix row; `apply_checks` + `synthesize` + lint yields six `Verified` with
  `internal_consistency` and one `Cannot be assessed`
  (`test_paper_01_like_evidence_survives_supplementary_no_template_checks`).
- [x] 3.2 Add a `Verified` claim without evidence next to a failed check that
  still downgrades, and a `Verified` claim with valid evidence next to a failed
  check that does not
  (`test_apply_failed_check_downgrades_a_verified_claim_without_evidence`,
  `test_apply_failed_check_keeps_a_verified_claim_with_valid_evidence`).
- [x] 3.3 Keep an `ok` match adding evidence and an `ok` strong mismatch
  contradicting; assert the skip metadata and the absence of a `no_evidence`
  gap (`test_apply_ok_match_adds_evidence_to_an_already_verified_claim`,
  `test_apply_strong_mismatch_contradicts_and_records_a_gap`,
  `test_apply_weak_mismatch_stays_a_finding`).
- [x] 3.4 Verify the default mock run and
  `examples/expected_out/mini_paper/dossier.*` stay byte-identical
  (`cmp` on both files exits 0).

## 4. Verification

- [x] 4.1 `uv run pytest -q` passes with 939 passed and 1 skipped with the
  `ui`/`desktop` extras (the baseline plus the six new tests), and 904 passed
  and 36 skipped with `dev` only. `uv run ruff check .`, `uv run pyright`,
  `uv run openspec validate harden-evidence-access --strict`, and
  `uv run openspec validate --all --strict` (29 passed, 0 failed) pass.
- [x] 4.2 `uv run aivony review examples/mini_paper --mock --out <tmp>` produces
  a dossier byte-identical to the expected output (`diff -r` exits 0, `cmp`
  confirms `dossier.json` and `dossier.md`).
- [x] 4.3 No prompt, schema, policy-matrix, competition data, or secret was
  added.

## 5. Follow-up

- [x] 5.1 Document the limits in the change design: checks remain
  supplementary, a contradictory check still wins, and no design basis is
  inferred for other claim types (`design.md` D2 and D3).
