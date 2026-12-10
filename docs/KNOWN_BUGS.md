# Known content-quality bugs in the review pipeline

> **Status:** Bug 1 is **fixed** by the `recommendation-confidence-percent`
> change: synthesis now distinguishes a verdict value change from a
> confidence-only change, so a confidence-only pass no longer regenerates the
> summary or recomputes the recommendation. Bug 2 remains documented and
> unfixed. Both cases pass the mechanical linter; they are content-quality
> failures, not structural ones. Scope of the original report:
> `feat/wave2-integration`
> ([PR #6](https://github.com/DevGreem/AIvony/pull/6)).

## Why these are bugs

The linter answers "is this record structurally valid?"; the quality rubric
answers "is this a good review?". The paper-01 baseline in
[`QUALITY_SCORE.md`](https://github.com/DevGreem/AIvony/blob/feat/wave2-integration/docs/QUALITY_SCORE.md)
(run `01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162`) passed lint and still
scored **2.57 / 5.0**. The behaviours below account for a material part of that
loss. They are deterministic pipeline behaviours, not model hallucinations, so
they can be fixed without changing the policy or the evidence matrix. Bug 1 is
fixed in the current tree; Bug 2 remains open.

## Bug 1 — A confidence-only change replaces the paper-specific summary (fixed)

> **Resolved** by the `recommendation-confidence-percent` change.
> `synthesize` now derives `main_value_changed` from verdict **value** changes,
> records a confidence-only normalization with
> `reason="confidence_recomputed"`, and does not regenerate the summary or
> recompute the recommendation for it. The historical evidence below documents
> the failure that motivated the fix.

### Symptom

The reviewer wrote a 66-word, paper-specific summary. The published dossier
contains a 39-word generic policy summary instead. The dossier is still
lint-clean, so the loss is invisible to validation.

### Evidence

- Run: `01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162`.
- `metadata.synthesis.summary_regenerated` is `true`.
- `metadata.synthesis.changed_claims` lists a main claim whose `prior_value`
  and `new_value` are identical; only `evidence_confidence` changed.
- The published summary is `_CONFIDENCE_SUMMARY` from
  `src/aivony/review/synthesize.py`.

### Location

- `src/aivony/review/synthesize.py:222` —
  `main_changed = bool(changed_ids & main_ids)` treats a confidence-only
  change as a main-claim change.
- `src/aivony/review/synthesize.py:244-245` — `elif main_changed:` selects
  `_CONFIDENCE_SUMMARY`, replacing the reviewer text.
- `src/aivony/review/synthesize.py:263` — `summary_regenerated` records the
  same conflated flag, so the audit hides that only confidence changed.

### Root cause

`main_changed` conflates two different events: a verdict **value** change
(`Verified`, `Contradicted`, `Cannot be assessed`) and an
`evidence_confidence` change. The summary is replaced on either.

### Expected behaviour

- A confidence-only change must keep the reviewer's paper-specific summary
  byte-identical.
- Regenerate the summary only when a main claim's verdict **value** changes.
  This is the implemented trigger: `summary_regenerated = main_value_changed`.
- A new reporting gap, including a gap on a non-main claim, can change the
  recommendation decision without regenerating the summary. That narrowing is
  deliberate: the reviewer's summary is not replaced for a decision change that
  is not a main verdict value change, and in particular a confidence-only
  normalization must not overwrite it.
- If a policy note is required, append it to the reviewer summary instead of
  replacing the whole text.
- `summary_regenerated` must reflect the actual trigger, so the audit remains
  truthful.

### Fix sketch

1. Derive `main_value_changed` from
   `change.prior_value is not change.new_value` for claims in `main_ids`.
2. Use `main_value_changed` for the summary branch; `main_downgraded` only
   selects the recommendation rationale. Keep confidence recomputation
   independent.
3. Keep the recommendation recomputation; preserve the reviewer percentage and
   record the cap, and let the policy rationale describe the recomputed
   decision.
4. Add a regression test with a confidence-only change and assert the summary
   is unchanged; add a second test where a value change still regenerates it.

### Acceptance criteria

- A synthesis pass that only lowers confidence leaves `summary` unchanged.
- A verdict value change still regenerates the summary.
- The audit distinguishes confidence-only from value changes.
- The new tests pass with `uv run pytest -q`.

## Bug 2 — The central claim is the first abstract main claim, usually the objective

### Symptom

Paper 01 marks `C1` as main and central, but `C1` is the hypothesis/objective
statement, not the paper's main finding. All eight claims are marked `is_main`.
The manual rubric scores Claims **3 / 5** and flags the hierarchy.

### Evidence

- `docs/QUALITY_SCORE.md` (paper 01 baseline), criterion 2.
- `src/aivony/review/prompt.py:60` instructs the extractor: "Mark at most one
  central claim: the first main claim from the abstract."
- `src/aivony/review/extract.py:226-249` (`_central_index`) returns the first
  main claim that appears in the abstract, falling back to the first main.

### Root cause

The prompt encodes a positional rule ("first main claim from the abstract")
instead of a semantic one (the paper's main finding). The heuristic reinforces
it. Abstracts usually put the objective or hypothesis before the result, so
the rule systematically selects the wrong sentence.

### Expected behaviour

- The central claim is the paper's main finding: a result sentence, usually
  with a result verb and often a number or effect.
- Objective, aim, hypothesis, and design sentences are eligible as main claims
  but not as the central claim when a result sentence exists.
- The 5-8 main-claim band stays unchanged.

### Fix sketch

1. Reword the extraction prompt: the central claim is the main finding, not
   the first abstract sentence; do not use an objective or aim statement.
2. Add a conservative result-cue preference to `_central_index`: result verbs
   (`found`, `show`, `demonstrate`, `associated with`, `increased`,
   `decreased`, `reduced`, `improved`) and numeric values; penalize objective
   cues (`aimed`, `tested`, `hypothesized`, `evaluated`, `sought`).
3. Keep the deterministic fallback (first main claim) only when no result cue
   exists.
4. Add a synthetic fixture whose abstract contains an objective first and a
   finding second; assert the finding is central.

### Acceptance criteria

- Paper 01's central claim is a result sentence, not the objective.
- The new unit test selects the finding when both sentences are main claims.
- Existing extraction and policy tests pass.

## Related issues (not part of this fix)

These were observed in the same review but are separate scopes:

- **Stale checks notice.** `src/aivony/review/prompt.py:36` still says "Data
  and code checks are not executed in this slice", while deterministic checks
  now run after the review. Align the notice with the pipeline stage, or make
  it conditional. This affects how the reviewer describes the data/code
  section, not the checks themselves.
- **Missing prices (fixed 2026-12-09).** `pricing.json` now has OpenCode
  Console rows for `opencode/deepseek-v4.1-flash` and
  `opencode/deepseek-v4-pro`, with source URL and retrieval date. The archived
  measured run still reports cost as unavailable because its stored call rows
  predate those prices; a new run is priced.
- **Plan underestimates tokens.** `plan` estimates paper-01 input tokens at
  14,005 against 43,207 measured (3.09x). Treat the plan as a lower bound for
  budgeting, not a guarantee. This is documented in `../RUN_DETAILS.md`; it is a
  reporting limitation, not a correctness bug.

## Constraints for the fix

- No model calls and no prompt change for Bug 1; it is pure policy-synthesis
  logic.
- Neither bug requires a change to the evidence matrix or the claim-type rules.
- Keep the synthesis audit trail (`metadata.synthesis`) accurate.
- No paper text, competition data, or credentials in tests; use synthetic
  fixtures and short locators only.
- Re-score paper 01 with the manual rubric after the fix; a code change without
  a new measured dossier is not an improvement.

## Verification after the fix

```bash
uv run pytest -q
uv run ruff check .
uv run pyright
uv run aivony review <paper-01-folder> --out <fresh-run-dir>
```

Then compare the new dossier's summary and central claim with the baseline,
and update `docs/QUALITY_SCORE.md` with the new run ID, versions, and score.
