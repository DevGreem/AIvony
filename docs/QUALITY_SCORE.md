# Quality score

> **Label: pre-change measured run. Not the final score. Not an approval.**
>
> The score below is for paper 01 produced by commit `613ec912`, before the
> deterministic checks and collection artifacts on the current branch. The
> final collection run is pending and was blocked during packaging because
> `AIVONY_API_KEY` was absent. The current branch has not been scored on a real
> paper. Threshold 4.0 was **not met**.

## Run identity

| Field | Value |
| --- | --- |
| Paper | `01_Meigs_2008_Type_2_Diabetes` |
| Run | `01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162` |
| Commit | `613ec9122977b24aa97e941ceea53908d6144559` |
| Pipeline / policy / prompt | `0.1.0` / `1` / `1` |
| Status / validation | `complete` / `ok` |
| Dossier | `~/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162/01_Meigs_2008_Type_2_Diabetes/dossier.json` |
| Rubric | [`QUALITY_RUBRIC.md`](QUALITY_RUBRIC.md) |

The dossier has 8 claims, 7 `Verified`, 1 `Cannot be assessed`, 0 `Contradicted`,
and 23 evidence references. The score is reproducible from that artifact; the
dossier is local output and is not committed.

## Score

| Criterion | Score (1–5) | Justification |
| --- | ---: | --- |
| Summary | **2** | The published summary is 39 words of generic policy prose ("Under the review policy…"), not a paper-specific summary. The reviewer's 66-word summary was paper-specific but synthesis replaced it. |
| Claims | **3** | Eight specific numbered claims, but all eight are marked `is_main`; the central claim `C1` is the hypothesis/objective statement rather than the paper's main finding. `C1` was lowered from `predictive` to `descriptive` through a structured type dispute. |
| Evidence | **3** | Every verdict has locators: 23 references, all `paper_table` (11 section spans, 10 table cells, 2 page spans); validation is clean. But there is no `author_data` or `processed_data` evidence despite two CSVs, and some references are weakly relevant (for example, a page header/baseline table). All confidence levels are `medium`. |
| Data and code | **2** | The two CSV files are listed as `processed_data`, but `checks` is empty and `execution_status=execution_disabled`; no reported number was compared with the CSVs. |
| Reporting gaps | **3** | One correct missing-information gap (`G1`: no held-out or out-of-sample validation). No gap records the skipped data/code check or the type-dispute limitation. |
| Questions | **2** | One question, mechanically generated from `G1`; no paper-specific author questions and no question about the unused data. |
| Recommendation | **3** | `Major revision` / `medium` is plausible, but the rationale is boilerplate and the basis references are `C1`–`C7`, omitting `C8`, the claim that actually drove the caution. |

**Average: (2 + 3 + 3 + 2 + 3 + 2 + 3) / 7 = 18 / 7 = 2.57 / 5.0.**
The threshold is 4.0. The pre-change dossier does not meet it.

## What the score means

- The score is about the published dossier, not the model's private reasoning.
  The dossier passed the linter; the quality problem is in the content.
- Evidence is the strongest part of the record: 23 resolvable locators and a
  clean validation are real progress. It is still capped at 3 because all
  evidence is `paper_table` and two CSVs were never used.
- The summary and questions are synthesis artifacts. The reviewer wrote a
  66-word paper-specific summary; synthesis replaced it with 39 words of policy
  prose because it recomputed confidence. The question is generated from `G1`.
  Both are deterministic, auditable behaviors, and both are quality losses.
- `C1`'s type dispute is policy-allowed but debatable. It avoids the matrix
  failure documented in [`FAILURE_TECHNICAL.md`](FAILURE_TECHNICAL.md), but it may weaken the
  standard for a predictive claim. This is a residual risk, not a hidden fix.

## Prompt and policy iterations

**None performed.** No real run was possible after the calibration preflight
was blocked, so `PROMPT_VERSION` remains `1`; no prompt, cap, threshold, or
policy constant was changed. The design asks for at least two measured prompt
iterations; both are still pending. The score above is therefore a baseline,
not a before/after result.

| Iteration | Version | Change | Re-score |
| --- | --- | --- | --- |
| — | 1 | baseline | 2.57 (pre-change) |
| 1 | pending | candidate: derive `evidence_confidence` from the tier mapping in the reviewer response | pending |
| 2 | pending | candidate: tighten predictive type disputes; measure Claims and Evidence | pending |

A prompt change without a new run is not an iteration. Do not bump the version
or claim a re-score until a real run has produced a new dossier.

## Candidate improvements

These are proposals, not results. Each needs a real run, a version bump, and a
new score before it can be cited as an improvement.

1. **Make confidence a derived value.** Have the reviewer derive
   `evidence_confidence` from the cited tier mapping in the same response, or
   compute it before synthesis. This should prevent the confidence-only synthesis
   that replaced the paper-specific summary with boilerplate; measure Summary and
   Evidence before and after.
2. **Tighten predictive type disputes.** A claim that asserts prediction should
   stay `predictive` unless it is explicitly a study-design statement. This is
   the residual risk from `C1`; measure Claims and Evidence and confirm that the
   matrix still rejects overclaims.
3. **Use the two CSVs.** Enable deterministic data/code checks and require the
   reviewer to treat `data/figure_1b_diabetes_incidence_counts.csv` and
   `data/table_3_model_discrimination.csv` as `processed_data`. Measure Data and
   code and check whether any reported table value is contradicted.
4. **Calibrate the plan estimate.** The plan underestimates paper-01 input
   tokens by 3.09× (43,207 measured vs 14,005 estimated); total/estimate is
   4.61×. Fix the estimator or disclose it before quoting a collection budget.
5. **Write a paper-specific summary after synthesis.** If synthesis must replace
   the summary, it should preserve the paper-specific content and only rewrite
   the confidence sentences. Measure Summary without changing the policy.

The current branch adds deterministic checks and collection artifacts. Those
could change Data/code and Summary, but they have not been measured on paper 01.
The next score must use the new run, not this one.

## Final score status

| Item | Status |
| --- | --- |
| Final collection run | **pending / blocked** — `AIVONY_API_KEY` absent during packaging |
| Final per-paper score | **pending** |
| Final collection summary score | **pending** |
| Prompt iterations | **none yet**; two required |
| Current repository evidence | pre-change baseline only |

When the final run exists, replace this section with the new run ID, commit,
per-criterion scores, average, and the iteration diff. Keep the pre-change table
as the baseline instead of deleting it. Do not relabel the pre-change number as
the final score.

## Reproduce the baseline

The baseline is read-only local output. The following commands verify the
counts without reading the paper body:

```bash
DOSSIER="$HOME/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162/01_Meigs_2008_Type_2_Diabetes/dossier.json"
jq '{claims: (.main_claims | length),
     verdicts: ([.evidence_check[].verdict.value] | group_by(.) | map({(.[0]): length}) | add),
     refs: ([.evidence_check[].verdict.evidence_refs[]] | length),
     gaps: (.reporting_gaps | length),
     questions: (.questions | length),
     recommendation: .recommendation}' "$DOSSIER"
```

For the review summary and the synthesis replacement, read the
`review_response` and `dossier_pre_lint` events in `debug.jsonl`. For the
data/code status, read `data_code_check`. The local paths are evidence for the
author; they are not shipped with the repository.

See [`RUN_DETAILS.md`](../RUN_DETAILS.md) for time, tokens, and the cost caveat.
