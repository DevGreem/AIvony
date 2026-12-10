# Quality rubric

This is the manual quality rubric for a review dossier. It is separate from the
mechanical linter: the linter answers "is this record structurally valid?" and
the rubric answers "is this a good review?". A dossier can pass the linter and
still fail the rubric; that is exactly what the pre-change paper-01 score shows.

The rubric is the one referenced by
[`docs/design/aivony.md`](design/aivony.md#quality-rubric). It has seven
criteria, each scored 1–5, with an average threshold of **4.0**. The scores and
the run they belong to are recorded in [`QUALITY_SCORE.md`](QUALITY_SCORE.md).

## Scale

| Score | Meaning |
| ---: | --- |
| 1 | Missing, wrong, or misleading. A judge cannot use this section. |
| 2 | Present but generic, boilerplate, or incomplete in a way that changes the conclusion. |
| 3 | Usable with caveats: specific in places, but a material part is weak or missing. |
| 4 | Solid and specific. A judge can verify the finding from the cited evidence. |
| 5 | Judge-ready: precise, complete, and no material gap for the criterion. |

Scores are integers. The average is the arithmetic mean of the seven scores,
reported to two decimals. The dossier passes the rubric at **4.0 or above**.
A criterion scored 1 or 2 is a flag even when the average passes; it must be
mentioned in the score file and in the remediation plan.

## Evidence used

| Source | What it is used for |
| --- | --- |
| `dossier.json` / `dossier.md` | The reviewed artifact. All scores are about this record, not the model's private reasoning. |
| `validation.json` | Whether the linter accepted the record and which rules fired. |
| `debug.jsonl` | The reviewer response, synthesis changes, and the pre-lint record. Used to detect boilerplate replacement or hidden changes. |
| `run.sqlite` | Models, calls, tokens, time, and cost for the run that produced the dossier. |
| The paper and its visible files | Spot checks that a locator resolves and that the cited text supports the finding. Short quotes only. |
| `run_log.json` | Use when present. Older runs may not have it; say so. |

A score is not a score of the model's prose alone. It is a score of the
published dossier: claims, verdicts, evidence, checks, gaps, questions, and
recommendation.

## How to score

1. Pick a completed, lint-clean dossier and record its paper ID, run ID, commit,
   and prompt/policy/pipeline versions.
2. Read the dossier without the reviewer's hidden reasoning. If a finding is not
   in the dossier, it does not count.
3. For each criterion, read the relevant section and score it with the
   descriptors below. Do not average sub-findings; choose the descriptor that
   matches the section as a whole.
4. Spot-check at least three locators, including the central claim and one
   quantitative claim. A locator that does not resolve caps Evidence at 2.
5. Check `validation.json`. A clean lint is necessary but not sufficient.
6. Record one sentence of justification per criterion, the average, and the
   run ID. Keep the score reproducible from the artifact.
7. If a behavior changes (prompt, policy, checks, model), bump the recorded
   version and re-score. A score without a run ID and version is not a
   measurement.

## Criterion 1 — Summary

The summary must say what the paper claims, not what the policy did. It must be
150 words or fewer after placeholder expansion.

| Score | Descriptor |
| ---: | --- |
| 1 | Missing, wrong, or a summary of the system rather than the paper. |
| 2 | Generic policy or process prose; the reader cannot tell what the paper found. Over 150 words. |
| 3 | Accurate but general; covers the topic but omits the main finding or the verdict structure. |
| 4 | Paper-specific, within the limit, and consistent with the claims and recommendation. |
| 5 | Self-contained and precise: the reader knows the question, the main result, and the review's conclusion without opening another section. |

Evidence to read: the `## Summary` section, the claim table, and the
recommendation. Compare the published summary with the reviewer's pre-synthesis
summary in `debug.jsonl` when synthesis replaced it.

## Criterion 2 — Claims

The dossier should have 5–8 numbered, specific main claims with a defensible
type and a clear hierarchy. One claim should be central, and it should be the
paper's main finding, not merely the objective statement.

| Score | Descriptor |
| ---: | --- |
| 1 | No usable claims, invented claims, or claims that are not in the paper. |
| 2 | Vague or merged claims; types are wrong; no main/central distinction. |
| 3 | Specific numbered claims, but all are marked main, the central claim is weak, or a type dispute weakens the standard. |
| 4 | Clear claims with types that match the text and a defensible main/central hierarchy. |
| 5 | Complete set of the paper's key claims, correctly typed, with a central claim that is the actual finding and no material omission. |

Evidence to read: `main_claims` in `dossier.json`, `claims_typed` and
`review_response` in `debug.jsonl`, and the claim locations in the paper.

## Criterion 3 — Evidence

Every verdict must cite a resolvable locator and relevant evidence. The evidence
tier and basis must satisfy the policy matrix, and `evidence_confidence` must
match the tier mapping. The per-claim level is an internal evidence audit: it
stays in `dossier.json`, the store, and the `validation.json` findings, and it is
not rendered in `dossier.md`. There is no per-claim percentage.

| Score | Descriptor |
| ---: | --- |
| 1 | Verdicts without evidence, or locators that do not resolve. |
| 2 | Decorative references: they resolve but do not support the claim, or the tier is too weak for the verdict. |
| 3 | Resolvable, relevant evidence, but weak tiers throughout, some irrelevant refs, or a confidence mismatch. |
| 4 | Relevant, tier-appropriate evidence for most claims, with at least one stronger data tier where the paper offers it. |
| 5 | Decisive evidence for the key claims: independent or author data where required, contradictions handled explicitly, and every confidence derived from the tier. |

Evidence to read: `evidence_check` and each verdict's `evidence_refs`,
`validation.json` confidence findings, each verdict's `evidence_confidence` in
`dossier.json` (it is not shown in the Markdown dossier), and at least three
source spans.

## Criterion 4 — Data and code

The dossier must say which data and code files exist, which checks ran, what they
found, and what could not run. Listing a file is not a check.

| Score | Descriptor |
| ---: | --- |
| 1 | Claims data or code checks that did not happen; fabricated numbers. |
| 2 | Files are listed but no check was run, or the execution status is inconsistent with the prose. |
| 3 | Honest status for most files, with at least one real check or a clear reason why none ran. |
| 4 | Checks cover key claims, mismatches are handled at the right tier, and disabled execution is explicit. |
| 5 | Reproduces the key reported numbers or states precisely why it cannot; files, checks, consent, and limitations are auditable. |

Evidence to read: `data_code_check`, `check_results` when present, the visible
data files, and the run manifest's `execution_consent`.

## Criterion 5 — Reporting gaps

The dossier must separate documented problems from missing information. Each gap
needs a basis. Material gaps include an unrun data/code check, an
under-specified inference, and a type dispute that lowers the standard.

| Score | Descriptor |
| ---: | --- |
| 1 | No gaps, or gaps that are invented or contradict the evidence. |
| 2 | One generic gap, or gaps without a basis; documented problems and missing information are mixed. |
| 3 | At least one valid, located gap, but a material limitation is missing. |
| 4 | The material gaps are present, correctly classified, and cited. |
| 5 | Complete and honest: every material limitation is a gap, documented problems are separate, and each gap has a resolvable basis. |

Evidence to read: `reporting_gaps`, the data/code status, the synthesis record,
and the claims with a downgraded verdict.

## Criterion 6 — Questions for the authors

Questions must be paper-specific, tied to a gap, and actionable. A mechanical
"please provide the evidence in G1" is a placeholder, not a review question.

| Score | Descriptor |
| ---: | --- |
| 1 | No questions where gaps exist, or questions that are irrelevant or invented. |
| 2 | Only mechanically generated questions; no paper-specific content. |
| 3 | One relevant question, but it is generic or ignores an obvious data/code question. |
| 4 | Specific questions tied to the gaps, with the right evidence references. |
| 5 | Incisive, non-redundant questions that close the material gaps and distinguish missing data from missing analysis. |

Evidence to read: `questions`, the gaps they cite, and the author-visible data
and code.

## Criterion 7 — Recommendation

The decision must follow the deterministic policy function. The confidence is
the reviewer's integer percentage (0–100) with the level derived from it by code
(`low` 0–39, `medium` 40–69, `high` 70–100), and the rationale must cite the
claims and gaps that drove the decision. A high percentage next to a main
`Contradicted` claim is not forced to `low` and is not a confidence finding by
itself: judge the **decision** against the policy. If the percentage is
inconsistent with its derived level or the rationale is empty, that is a linter
finding.

| Score | Descriptor |
| ---: | --- |
| 1 | Contradicts the policy or the verdicts; the confidence is missing, outside 0–100, or inconsistent with its derived level; no rationale. |
| 2 | Plausible decision but boilerplate rationale; key claims or gaps omitted. |
| 3 | Policy-consistent decision, but the rationale is generic or the basis is incomplete. |
| 4 | Consistent decision and a percentage with its derived level, with a specific rationale tied to the main claims. |
| 5 | Fully justified: decision, confidence percentage and derived level, and basis are correct and complete, and the reader can see exactly which claims and gaps produced it. |

Evidence to read: `recommendation`, the main claims, the gaps, and the policy
recommendation rule in [`docs/design/aivony.md`](design/aivony.md#recommendation-function).

## Reporting the score

The score file must contain:

- the paper ID, run ID, commit, and prompt/policy/pipeline versions;
- one integer per criterion and a one-sentence justification;
- the average and whether the 4.0 threshold was met;
- a label that separates a pre-change measurement from the final run;
- prompt or policy iterations that changed the score, or an explicit statement
  that none were performed;
- the candidate improvements, marked as proposals rather than results.

Do not report the score as an approval. A score below 4.0 is a quality finding,
not a reason to rewrite the dossier by hand; the system's output must remain the
system's output.
