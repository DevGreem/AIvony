# Tasks

## 1. Apply checks

- [ ] 1.1 In `inspect/apply.py`, skip the downgrade for a `Verified` claim whose
  matching, non-vision evidence satisfies the matrix; record the check under
  `metadata.checks.not_applied_due_to_existing_evidence` and add no
  `no_evidence` gap.
- [ ] 1.2 Keep the historical downgrade for a `Verified` claim without valid
  support and for every non-`Verified` verdict; keep `ok` match and mismatch
  behavior unchanged.
- [ ] 1.3 Apply the same conservative descriptive fallback when evaluating
  support so `apply_checks` and `synthesize` agree.

## 2. Synthesis

- [ ] 2.1 In `review/synthesize.py`, infer `internal_consistency` for a
  `Verified` descriptive claim with `basis_code none` whose strongest
  non-vision tier is `paper_table` or `transcription`, after
  `policy.verified_allowed` accepts it.
- [ ] 2.2 Do not infer a basis for predictive, causal, prevalence, comparative,
  or mechanistic claims; they keep the downgrade path.
- [ ] 2.3 Record the fallback in `metadata.basis_fallback` without changing the
  prompt version, schema, or mock response.

## 3. Tests

- [ ] 3.1 Add the paper-01-like case: six descriptive `Verified` claims with
  paper-table evidence, five `no_template` checks, one predictive claim without
  a matrix row; `apply_checks` + `synthesize` + lint yields six `Verified` with
  `internal_consistency` and one `Cannot be assessed`.
- [ ] 3.2 Add a `Verified` claim without evidence next to a failed check that
  still downgrades, and a `Verified` claim with valid evidence next to a failed
  check that does not.
- [ ] 3.3 Keep an `ok` match adding evidence and an `ok` strong mismatch
  contradicting; assert the skip metadata and the absence of a `no_evidence`
  gap.
- [ ] 3.4 Verify the default mock run and
  `examples/expected_out/mini_paper/dossier.*` stay byte-identical.

## 4. Verification

- [ ] 4.1 `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`,
  `uv run openspec validate harden-evidence-access --strict`, and
  `uv run openspec validate --all --strict` pass.
- [ ] 4.2 `uv run aivony review examples/mini_paper --mock --out <tmp>` produces
  a dossier byte-identical to the expected output.
- [ ] 4.3 No prompt, schema, policy-matrix, competition data, or secret was
  added.

## 5. Follow-up

- [ ] 5.1 Document the limits in the change design: checks remain
  supplementary, a contradictory check still wins, and no design basis is
  inferred for other claim types.
