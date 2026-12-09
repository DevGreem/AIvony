# Tasks

## 1. Synthesize module

- [x] 1.1 Add `src/aivony/review/synthesize.py` with `synthesize(record, policy)` that downgrades matrix-invalid `Verified` verdicts, recomputes confidence, recommendation, summary, and gaps, and records `metadata.synthesis`; verify it is pure and idempotent.
- [x] 1.2 Add `tests/test_synthesize.py`: predictive/paper_table downgrade, descriptive/paper_table unchanged, no evidence, vision-only, confidence high→medium, recommendation Accept→Major, summary replacement, gap uniqueness, second pass no-op.

## 2. Service integration

- [x] 2.1 Call `synthesize` in `ReviewService` after `review_paper` and excluded files/warnings, before `lint`/`repair`; verify the expected mock dossier is byte-identical (its claims already satisfy the matrix).
- [x] 2.2 Log `dossier_review`, `synthesis`, and `dossier_pre_lint` when `--debug`; verify `debug.json` shows the prior and new values.
- [x] 2.3 Add a service test with a synthetic overclaiming record; verify the published dossier is lint-clean, the summary no longer says everything is supported, and the recommendation is recomputed.

## 3. Documentation and gate

- [x] 3.1 Document the policy synthesis in `README.md`: the model proposes, synthesis applies the matrix, the linter validates, and the audit is in `metadata.synthesis`.
- [x] 3.2 Verify the real paper-01-shaped overclaim (predictive on paper_table, high confidence, Accept) becomes `Cannot be assessed`/`Major revision` and passes the linter.
- [x] 3.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-policy-synthesis --strict`; verify all pass.
