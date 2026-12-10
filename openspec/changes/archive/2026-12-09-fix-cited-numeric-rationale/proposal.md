# Proposal

## Why

A real paper-01 run (`data-20261209-204124-6138`) failed validation with two
`numeric_literals` findings for the C7 evidence-confidence rationale: `12%` and
`1.12`. Both numbers appear verbatim in the claim and in the cited paper-table
evidence, so the rationale was quoting real, cited results. The rule only
exempted the policy allowlist and placeholders, which turned an honest
confidence explanation into a failed paper.

## What Changes

- Allow a numeric literal in `evidence_confidence_rationale` when the exact
  token appears in the associated claim text, the claim's stored source span, or
  any evidence ref text or cited span of that verdict.
- Allow a numeric literal in the recommendation rationale when the exact token
  appears in a claim, stored span, or derived value named by
  `recommendation.basis_refs`.
- Keep the existing allowlist for years, table/figure references, citations, and
  small counts.
- Keep the rule conservative for prose without a resolvable cited source: the
  summary, reporting gaps, questions, and a recommendation without source refs
  still reject uncited numbers.
- Do not change the dossier schema, the renderer, or any model-authored text.
  The committed mock dossier and expected output stay byte-identical.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `review-diagnostics`: `numeric_literals` distinguishes a number copied from
  cited evidence from a model-invented number.

## Impact

- `src/aivony/validate/rules.py`: numeric provenance for prose fields.
- `tests/test_linter.py`: cited, invented, allowlisted, recommendation, and
  no-source cases.
- No change to `src/aivony/ui/**`, the review prompt, the store, or the
  expected mock artifacts.

## Sequencing

- Priority: P1; removes a false validation failure observed on real data.
- Depends on: none.
- Blocks: none; it lands independently of the UI and resolver work.
