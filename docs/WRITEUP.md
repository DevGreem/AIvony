# AIvony: evidence-traced review of scientific papers

> **Draft status:** this is the Kaggle Writeup draft, not the submitted text.
> The video link is `TODO`; the final five-paper collection run is pending and
> was blocked during packaging because `AIVONY_API_KEY` was absent. The measured
> numbers below are a **pre-change** paper-01 run, clearly labelled. Nothing in
> this draft has been hand-edited from a model output: the dossiers are the
> system's records, and the failure report is an archived run.

| Link | Value |
| --- | --- |
| Public repository | <https://github.com/DevGreem/AIvony> |
| Video | `TODO` — record, upload, then replace this cell and the README link |
| Documented failure | [`docs/FAILURE.md`](FAILURE.md) |
| Run details | [`docs/RUN_DETAILS.md`](RUN_DETAILS.md) |
| Quality rubric | [`docs/QUALITY_RUBRIC.md`](QUALITY_RUBRIC.md) |
| Quality score | [`docs/QUALITY_SCORE.md`](QUALITY_SCORE.md) |
| Submission checklist | [`docs/SUBMISSION.md`](SUBMISSION.md) |
| Design | [`docs/design/aivony.md`](design/aivony.md) |

## The problem

A scientific review is only useful if a reader can check it. Too many
LLM-generated reviews are fluent summaries with decorative citations: the page
number is plausible, the quote is not on the page, and the reviewer never says
"the evidence is missing". Competition rules make the requirement explicit:
every finding must cite the paper ID and an exact location; evidence that is not
available must be marked `Cannot be assessed`, not invented.

AIvony is built around that constraint. It reviews a folder in the competition
format (paper, README, data, supplements, and code when present), checks each
main claim against visible evidence, and writes one dossier per paper plus a
collection summary. The model proposes; a versioned policy and a mechanical
linter decide what may be published.

## The approach

The system does not ask a model to "review this paper" and trust the prose. It
separates the work into stages with typed records between them:

1. **Ingest and quarantine.** A file-level allowlist plus page- and span-level
   header rules remove corrections, errata, retractions, commentaries, peer
   reviews, replications, and published re-analyses before the reviewer can read
   them. Ambiguous pages and spans are held for an explicit human release, not
   silently admitted. The gateway also refuses any request that contains a
   quarantined page or span body, before a network call.
2. **Parse.** Each visible PDF is parsed into page-anchored spans, tables,
   figures, and locators; multiple PDFs keep their own page numbering and
   relative paths, so a supplement page 1 does not collide with the article page
   1. Spreadsheets, CSV files, and R data files are read as visible data. Code is
   detected and listed; it is not executed.
3. **Extract and type claims.** One bounded extractor call returns 5–8 numbered
   claims with locators and main/central flags. A separate type pass uses
   deterministic triggers, then the classifier role for ambiguous claims. The
   reviewer may raise a claim's standard but cannot lower it without a structured
   type dispute.
4. **Review.** One structured reviewer call returns evidence candidates,
   provisional verdicts, a data/code plan, reporting gaps, questions, and a
   recommendation with an integer confidence percentage (0–100). It does not
   have the last word.
5. **Deterministic checks.** A closed set of five templates compares a claim
   with visible tabular data: row count, column sum, rate `n/N`, group
   comparison, and reported delta. At most two checks run per paper. The stage
   makes no model call, runs no code, and uses no network. Statuses are honest:
   `ok`, `not_run`, `failed`, `no_template`, `execution_disabled`.
6. **Policy synthesis.** A versioned policy recomputes verdict consistency,
   per-claim evidence confidence from the cited tiers, the recommendation
   decision, and the summary. A matrix-invalid `Verified` becomes
   `Cannot be assessed` with the matching reason code; a downgraded main claim
   gets a reporting gap and a question for the authors. The reviewer's
   recommendation percentage is preserved and capped whenever a policy pass
   recalculates the recommendation (a main value change, a new gap, a check
   result, or `too_long`); a confidence-only change does not touch the
   recommendation or the summary.
7. **Lint and publish.** The linter resolves every placeholder, checks that
   numbers appear in their cited spans, validates the matrix and the per-claim
   confidence mapping, checks the recommendation percentage against its derived
   level, enforces the 150-word summary cap, and rejects citations to
   quarantined material. A rejected dossier is replaced by a `failed` system
   record plus `validation.json`; the other papers still publish.
8. **Collection artifacts.** After the paper loop, the run writes `index.md`,
   `collection_summary.md`, and `run_log.json`. The index lists every input
   paper, including failed ones. The collection summary derives conflicts and
   shared data from stored dossiers and input hashes, not from free model prose,
   and is `not_assessed` when fewer than two dossiers exist. The run log is a
   projection of SQLite with models, tokens, latency, retries, and free/paid
   costs; it contains no key and no prompt text.

The pipeline also has operational defenses: a response cache keyed by provider,
model, prompt hash, schema version, and temperature; `--resume` for interrupted
runs; request, spend, and deadline budgets; a too-long path that publishes an
honest partial record with `sections_not_assessed`; persisted rate limits; and
a single writer with append-only events.

## What is different

- **Evidence is structural, not decorative.** Every finding carries a locator in
  the dossier, and the linter resolves it. The same record is machine-readable
  in `dossier.json`.
- **`Cannot be assessed` is a first-class outcome.** The system prefers an
  honest gap to a confident invention. The policy matrix, not the model's
  optimism, decides whether a claim type can be `Verified` on a given evidence
  tier.
- **Prohibited evidence never reaches the model.** Quarantine is enforced at the
  capability boundary, not only by a prompt instruction.
- **The model proposes; the policy disposes.** Synthesis and lint are
  deterministic and versioned, and every change is recorded in the dossier
  metadata.
- **Confidence is readable.** The recommendation shows the reviewer's exact
  percentage with the level derived from it, for example `55% (medium)`. The
  per-claim evidence level is an internal tier audit and is not rendered in the
  Markdown dossier.
- **The artifacts are auditable.** A judge can inspect the dossier, the
  validation report, the debug events, and the run log; a failure is a record,
  not a silent retry.
- **Cost is reported honestly.** A missing price is `unavailable`, never zero,
  and free-tier and paid-equivalent costs are separate fields.

## Measured run (pre-change)

The most recent complete paper-01 run was produced before the deterministic
checks and collection artifacts on the current branch. It is a real measurement,
but it is not the final collection run.

| Field | Value |
| --- | --- |
| Paper | `01_Meigs_2008_Type_2_Diabetes` |
| Run | `01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162` |
| Commit | `613ec9122977b24aa97e941ceea53908d6144559` |
| Wall time | **247.4 s** |
| Calls | 2 (1 extractor, 1 reviewer) |
| Prompt + output tokens | **43,207 + 21,360 = 64,567** |
| Reasoning tokens | 17,980 |
| Claims | 8: 7 `Verified`, 1 `Cannot be assessed`, 0 `Contradicted` |
| Validation | `ok` |
| Evidence | 23 references, all `paper_table` |
| Cost | **unavailable in the archived run** (no `opencode` row when it ran; rows added 2026-12-09) |

The full breakdown, including per-role tokens and latency, is in
[`RUN_DETAILS.md`](RUN_DETAILS.md). The five-paper estimate is a plan, not a
run: 5 papers, 15 calls, 89,331 input tokens, cost unavailable. The plan
underestimates paper-01 input tokens by 3.09× and total tokens by 4.61×; the
final run must replace the estimate.

## Documented failure

In an early paper-01 run
(`01_Meigs_2008_Type_2_Diabetes-20261209-014130-df06`), the reviewer marked two
predictive claims `C1` and `C6` as `Verified` using only `paper_table` evidence
with an `out_of_sample` basis, assigned `high` confidence, and recommended
`Accept`. The policy allows a predictive `Verified` only on
`independent_data`, `author_data`, or `processed_data` with
`out_of_sample`/`held_out_validation`. The linter rejected both claims and the
paper was recorded as `failed` with `validation_status=validation_failed`; no
clean dossier was published.

The current `synthesize` pass downgrades that matrix row to `Cannot be assessed`
with `inference_standard_not_met`, adds a missing-information gap, recomputes
the recommendation decision, and caps the reviewer's confidence percentage to
the new level. The run predates the fix. The residual risk is a later
paper-01 run that avoided the matrix failure by lowering `C1` from `predictive`
to `descriptive` through a type dispute; that is policy-allowed but debatable and
must be measured in a prompt iteration. The full report, with claim IDs,
locators (`S16`, `S18`, `S4`), and linter line references, is
[`FAILURE.md`](FAILURE.md).

## Quality

The baseline paper-01 dossier scores **2.57 / 5.0** on the seven-criterion
rubric, below the 4.0 threshold. That score is **pre-change** and is not an
approval. The strongest area is evidence (many resolvable locators); the weakest
are the summary, data/code use, and questions. No prompt iteration was possible
because no real run followed the blocked preflight; the measured run used
`PROMPT_VERSION` 1, while the current tree uses 2 (the reviewer now returns a
recommendation confidence percentage).
The candidate improvements are listed in
[`QUALITY_SCORE.md`](QUALITY_SCORE.md#candidate-improvements). The final score
is pending the real collection run.

## Models and providers

| Role | Provider | Model |
| --- | --- | --- |
| `classifier` | `opencode` (`https://opencode.ai/zen/v1`, paid tier) | `deepseek-v4.1-flash` |
| `extractor` | `opencode` | `deepseek-v4.1-flash` |
| `reviewer` | `opencode` | `deepseek-v4-pro` |

The key is read from `AIVONY_API_KEY`; it is not in the repository, the docs, or
the run artifacts. The committed [`config.example.toml`](../config.example.toml)
is a separate OpenRouter example (`openrouter/auto`), not the measured profile.
Every model call records role, provider, configured and returned model, prompt
hash, tokens, finish reason, retry count, latency, and free/paid cost in the run
database. No model is bundled; the offline mock path uses recorded responses.

## Time and cost

For paper 01, the measured wall time was 247.4 s (4m07.4s), with 245.459 s in
the two provider calls and about 1.9 s of local overhead. The collection plan
estimates 15 calls and 89,331 input tokens for five papers, but it does not model
output tokens and it underestimates input by about 3.1× on paper 01.

The archived measured cost is **unavailable**. The configured tier is `paid`,
both `cost_free_usd` and `cost_paid_usd` are `NULL`, and `pricing.json` had no
entry for the three `opencode` models when the run was made. The code never
invents a fallback price. OpenCode Console rows were added on 2026-12-09, so a
new run is priced; the archived run keeps its honest `unavailable` value. See
[`RUN_DETAILS.md`](RUN_DETAILS.md#7-cost-why-the-archived-run-is-unavailable).

## Data use

The competition's starter collection is used only to develop and test the
system, as the rules require. The collection is **not redistributed**: `.ai/data`
and the legacy `docs/competition/data/` path are git-ignored, and only the
synthetic `examples/mini_paper/` fixture is committed. The repository contains
no paper PDF, workbook, or data file from the competition.

The system does not search for or use other people's assessments: no peer
reviews, replication studies, commentaries, corrections, retraction notices, or
published re-analyses. Corrections and replication-study spans are quarantined
before the reviewer can read them. The visible evidence is limited to the
paper's folder and to public resources the paper itself cites, when a resolver
is enabled; this slice does not include the resolver. Dossiers render quotes
capped at 25 words; full paper text is not committed.

No training or fine-tuning was performed. The synthetic fixture is generated
with `reportlab` and contains no real paper text.

## Limitations

- The final five-paper collection run is **pending / blocked**: `AIVONY_API_KEY`
  was absent during packaging. There is no measured collection time or cost yet.
- Cost is **unavailable** for the measured provider; no dollar figure is
  claimed.
- The plan underestimates tokens (3.09× input, 4.61× total on paper 01); do not
  treat 89,331 as a measured budget.
- The quality score is a **pre-change** baseline (2.57); the final score and the
  two prompt iterations are pending.
- Code execution is disabled. Deterministic checks read visible tabular data but
  do not run scripts; a code-dependent claim is `execution_disabled`.
- Vision is disabled. Figures are cited by caption only; figure-body claims
  become `Cannot be assessed` with `vision_disabled`.
- The resolver and the `inspect` command are not in this slice; the system does
  not fetch cited external datasets or chase citations. The failure evidence was
  read from `validation.json`, `debug.jsonl`, and `run.sqlite`.
- The linter enforces structure and traceability, not scientific truth. A
  policy-allowed but debatable type dispute can still weaken a review; the
  residual risk is disclosed, not hidden.
- The measured run is single-paper and single-reviewer. Table extraction quality
  varies by paper; a scanned page is reported as unparsable, not OCR'd.
- The hardware used for the measured run is not recorded (`unknown`).
- Older real output directories do not contain `run_log.json`; newer runs do.
  The final run must publish it.

## How to run

Requires Python 3.12–3.14 and [`uv`](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/DevGreem/AIvony.git aivony
cd aivony
uv sync --extra dev

# Offline path: no key, synthetic fixture.
uv run aivony doctor --mock
uv run aivony plan examples/mini_paper
OUT=$(mktemp -d /tmp/opencode/aivony-writeup-XXXX)
uv run aivony review examples/mini_paper --mock --out "$OUT"

# Real provider: copy the example, set the key named by api_key_env, then:
uv run aivony doctor
uv run aivony review <paper-folder> --out <new-run-dir>
```

`--out` must be new or empty; use `--resume <run-dir>` to continue. The output
tree is `dossier.md`, `dossier.json`, `validation.json` (on rejection),
`index.md`, `collection_summary.md`, and `run_log.json`. The full command
surface, output tree, environment variables, and exit codes are in
[`README.md`](../README.md).

## Credits

Dependencies, licenses, the competition-data credit, and the measured model
providers are in [`CREDITS.md`](../CREDITS.md). The competition collection is
credited to the AI Robotix organizers and the original paper authors. The
synthetic fixture is generated locally with `reportlab`; no competition data is
redistributed.

## Video

The video is **not recorded yet**. The planned 3–5 minute walkthrough and shot
list are in [`VIDEO_SCRIPT.md`](VIDEO_SCRIPT.md). Before submission:

- [ ] Record the offline demo from a clean clone.
- [ ] Show the dossier, locators, quarantine boundary, linter/policy, collection
      summary, run log, run details, and the documented failure.
- [ ] Upload to YouTube or Google Drive and set the visibility to "anyone with
      the link".
- [ ] Replace this section's `TODO`, the table cell at the top of this file, and
      the video link in [`README.md`](../README.md).
- [ ] Run `uv run python scripts/check_submission.py --strict` after the links
      are replaced; it must pass.

## Submission status

The repository checklist is [`SUBMISSION.md`](SUBMISSION.md). Items already
true: public repository, no tracked key or competition data, offline quickstart,
documented failure, run details, rubric, pre-change score, writeup draft,
credits. Items pending: final collection run, final quality score, two prompt
iterations, video, final commit hash, and the Kaggle submission itself.
