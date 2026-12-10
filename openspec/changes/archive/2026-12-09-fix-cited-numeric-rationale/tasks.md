# Tasks

## 1. Rule

- [x] 1.1 In `src/aivony/validate/rules.py`, add `source_texts` to
  `_ProseField` and compute cited claim, evidence, span, and derived text in
  `_prose_fields`.
- [x] 1.2 In `check_no_raw_numeric_literals`, accept a token when it is
  allowlisted or present in the field's cited source tokens.
- [x] 1.3 Keep the summary, reporting gaps, questions, and a recommendation
  without resolvable refs on the conservative path.
- [x] 1.4 Do not mutate the record or change rendered content.

## 2. Tests

- [x] 2.1 The C7-style rationale with `12%` and `1.12` passes when the claim and
  evidence contain them
  (`test_cited_numeric_literals_in_confidence_rationale_pass`).
- [x] 2.2 An invented `999` in the confidence rationale still fails
  (`test_uncited_numeric_literal_in_confidence_rationale_fails`).
- [x] 2.3 An allowlisted `Table 2`/year reference still passes
  (`test_allowlisted_numeric_literal_in_confidence_rationale_passes`).
- [x] 2.4 A recommendation rationale that quotes a referenced claim passes
  (`test_cited_numeric_literal_in_recommendation_rationale_passes`).
- [x] 2.5 An invented recommendation number and a rationale without cited refs
  still fail (`test_uncited_numeric_literal_in_recommendation_rationale_fails`,
  `test_rationale_without_cited_sources_stays_conservative`).
- [x] 2.6 Linting leaves the record content unchanged
  (`test_numeric_literal_rule_does_not_change_the_record`).

## 3. Verification

- [x] 3.1 `uv run pytest -q` passes.
- [x] 3.2 `uv run ruff check .` and `uv run pyright` pass.
- [x] 3.3 The real `data-20261209-204124-6138` paper-01 pre-lint record lints
  with zero findings.
- [x] 3.4 `uv run aivony review examples/mini_paper --mock --out <tmp>` keeps
  `dossier.json` and `dossier.md` byte-identical to `examples/expected_out`.
- [x] 3.5 `uv run openspec validate fix-cited-numeric-rationale --strict` and
  `uv run openspec validate --all --strict` pass.

## Workflow follow-up

- Sync the `review-diagnostics` delta into the main spec when the change is
  archived. Do not archive before the user approves.
