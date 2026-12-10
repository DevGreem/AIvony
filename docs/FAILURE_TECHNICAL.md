# Documented failure: a predictive overclaim that the linter rejected

> **Status:** real failure from an archived run. The current tree contains a
> synthesis fix for this class of failure; the run below predates it. Paper 01
> is a starter-collection paper, not a judging paper. This document cites claim
> IDs, locators, and short system messages only. It does not reproduce the
> paper, its tables, or its data.

## At a glance

| Field | Value |
| --- | --- |
| Paper | `01_Meigs_2008_Type_2_Diabetes` |
| Run | `01_Meigs_2008_Type_2_Diabetes-20261209-014130-df06` |
| Commit | `5e6e33d21b8980fd911f6bf87cb08d8aa5892e0a` |
| Pipeline / policy / prompt | `0.1.0` / `1` / `1` |
| Claims | `C1` (main and central) and `C6`, both typed `predictive` at review time |
| Evidence | `S16` (`paper.pdf`, Results, p. 1), `S18` (`paper.pdf`, Results, p. 5), `S4` (`paper.pdf`, page span, p. 4) |
| Evidence tier / basis | `paper_table` / `out_of_sample` for both claims |
| Reviewer confidence | `high` for both claims; recommendation `Accept` / `high` |
| Outcome | linter rejected the dossier; paper recorded `failed` with `validation_status=validation_failed`; no clean dossier was published |

The failure is not a crash, a missing file, or a broken citation. Every cited
span resolved. The failure is semantic: the reviewer treated the paper's own
reported results as out-of-sample validation, verified two predictive claims,
and recommended acceptance. The policy and the linter then refused the
overclaim.

## What the system did

In the `review_response` event, the reviewer marked `C1` and `C6` as
`Verified`. Both claims were typed `predictive`; both carried
`basis_code=out_of_sample`; both used only `paper_table` evidence. The reviewer
also assigned `evidence_confidence=high` to all eight claims and produced a
pre-lint recommendation of `Accept` with `high` confidence. Its rationale
argued that the predictive performance had been assessed in the study cohort
using loci selected from earlier external studies. That is an inference from
the paper's own narrative, not a held-out evaluation recorded in the visible
evidence.

The decision path is recorded in `debug.jsonl`:

1. `review_response` — the raw reviewer record, including the `Verified`
   verdicts, `paper_table` references, and `Accept` recommendation.
2. `dossier_pre_lint` — the assembled record before lint, with the same
   verdicts and recommendation.
3. `validation` — the linter report that rejects the record.

The missing clean dossier is intentional. Because the dossier failed lint, the
paper was written as a `failed` system record with no scientific verdicts. A bad
review is not published as if it were a review.

## The linter rejection

The matrix rule is the decisive finding. `validation.json` records it on
line 6 for `C1` and line 14 for `C6`:

```text
Verified claim C1 (predictive) has no matrix row for tier paper_table and basis out_of_sample
Verified claim C6 (predictive) has no matrix row for tier paper_table and basis out_of_sample
```

The same two findings appear in the `validation` event at line 11 of
`debug.jsonl`. That archived report also contains nine confidence findings: one
for each of the eight claims with `evidence_confidence=high` where the tier
mapping gives `medium`, and one for the `Accept`/`high` recommendation whose
rubric value was `medium` under the policy in force then. The linter did not
disagree about the page numbers; it disagreed about what the evidence was
allowed to prove.

The relevant policy row is in the evidence matrix in
[`docs/design/aivony.md`](design/aivony.md#total-evidence-matrix). A
`predictive` claim needs `independent_data`, `author_data`, or `processed_data`
with `out_of_sample` or `held_out_validation`. `paper_table` is explicitly not
enough. The matrix is generated from `src/aivony/policy.py`, so the prompt and
the linter read the same rule.

## Root cause

The reviewer collapsed two different questions:

- "Does the paper report a model that predicts in its own cohort?" — yes, and
  a descriptive claim about the reported result could be `Verified` on
  `paper_table` evidence.
- "Was the prediction evaluated out of sample?" — the visible evidence does
  not show a held-out split or an external cohort, so a predictive claim cannot
  be `Verified`.

The reviewer answered the second question from the paper's discussion of its
own cohort. It then compounded the error by self-reporting `high` evidence
confidence instead of deriving confidence from the cited tier, and by moving
the recommendation to `Accept` because every main claim was marked `Verified`.

This is a known failure mode of review systems: the authors' own table looks
like independent confirmation. The policy exists to keep "the paper reports
this" separate from "the paper's analysis supports this". The linter caught the
matrix violation; `synthesize` now catches it earlier, before lint.

## Fix in the current tree

The current `synthesize` pass runs after the review call and before lint. For a
matrix-invalid predictive `Verified` on `paper_table`, it now:

- downgrades the verdict to `Cannot be assessed` with reason code
  `inference_standard_not_met`;
- keeps the resolvable evidence references for audit;
- adds a `missing_information` reporting gap for the absent held-out
  validation;
- recomputes the per-claim `evidence_confidence` from the cited tiers; the
  historical run's self-reported `high` maps to `medium` under that rule;
- recomputes the recommendation decision with the policy function, while
  preserving the reviewer's confidence percentage and capping it at the maximum
  of the level implied by the new record (`low` at most 39, `medium` at most 69,
  `high` at most 100); the cap is recorded in `metadata.synthesis`;
- records the prior and new verdict and confidence values in
  `metadata.synthesis`.

The linter still enforces the per-claim tier mapping. It no longer rejects the
recommendation percentage for differing from an ordered recommendation rubric:
in a v2 dossier it requires the percentage, checks that the stored level is
derived from it, and requires a non-empty rationale. The recommendation
*decision* is still validated against the policy.

The behavior is covered by
`tests/test_synthesize.py::test_predictive_paper_table_is_downgraded_with_evidence_and_gap`
and by `tests/test_service.py`; the offline suite passes. The archived `df06`
run predates this path, so the report above is a historical failure with a
known fix, not a new code change made while writing this document.

## Residual risk

The failure is fixed for the exact matrix row, but the underlying judgment is
not fully settled. In a later paper-01 run
(`01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162`), the reviewer avoided
the matrix failure by lowering the central claim `C1` from `predictive` to
`descriptive` through a structured `TypeDispute`. It then verified the claim on
`paper_table`/`internal_consistency`. That is allowed by the policy, but it is
debatable: a system can pass the linter by re-typing a prediction claim instead
of proving the prediction. The same run still reported `C8`, the predictive
conclusion, as `Cannot be assessed` with `held_out_validation`, which is the
honest outcome.

This residual risk must be measured in a prompt iteration, not changed
silently. A candidate experiment is to tighten the predictive type dispute so
that a claim asserting prediction stays `predictive` unless it is explicitly a
study-design statement; see
[`QUALITY_SCORE.md`](QUALITY_SCORE.md#candidate-improvements). Until that
experiment is run and scored, the policy is allowed to be permissive in this
one place, and this document is the disclosure.

## How to audit it

The run artifacts are local and read-only; they are not committed, and they
contain no key:

```bash
RUN="$HOME/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-014130-df06"
jq '.findings[] | select(.rule == "matrix")' \
  "$RUN/01_Meigs_2008_Type_2_Diabetes/validation.json"
sed -n '11p' "$RUN/debug.jsonl" | jq '.event, .data.findings'
sqlite3 "$HOME/.aivony/runs/01_Meigs_2008_Type_2_Diabetes-20261209-014130-df06/run.sqlite" \
  'select paper_id, status, validation_status from papers;'
```

The dossier in that output directory is a `failed` system record. It has
`status=failed` and `failure_reason=validation_failed`; it is not a review and
must not be read as one.

## Why this failure is the documented one

It shows the part of the system that matters most: the model can be fluent and
wrong, and the repository can still refuse to publish the wrong answer. It also
shows the limit of that guarantee: the linter rejects a matrix row, but it
cannot decide whether the reviewer chose the right claim type. That choice is
where the residual risk lives, and it is disclosed rather than hidden.

See [`RUN_DETAILS.md`](../RUN_DETAILS.md) for the measured run numbers and
[`QUALITY_SCORE.md`](QUALITY_SCORE.md) for the pre-change quality score.
