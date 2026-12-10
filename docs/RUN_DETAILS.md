# Run details

## Author-reported collection run

### Models

The test runs used two DeepSeek models:

- `classifier`, `extractor`, `vision`, and `summarizer`: DeepSeek 4.1 Flash 1017.
- `reviewer` and `inspector`: DeepSeek 4 Pro.

### External provider

The test runs used OpenCode as the external provider.

### Estimated time and cost for a collection

For the five-paper example collection, a review took about five minutes per
paper, roughly 25 minutes in total. The cost was no more than $2 because
DeepSeek is inexpensive.

> The summary above is the author-reported five-paper test run. The detailed
> sections below describe the archived **pre-change** paper-01 measurement and
> the offline plan; they are kept as the historical baseline. Cost in that
> archived run is **unavailable**, not zero.

## 1. Provider and models

The measured run used one OpenAI-compatible provider, `opencode`, at the
endpoint `https://opencode.ai/zen/v1` with tier `paid`. The key is read from
`AIVONY_API_KEY`; its value was never printed and is not stored in this
repository.

| Role | Provider | Model | Purpose |
| --- | --- | --- | --- |
| `classifier` | `opencode` | `deepseek-v4.1-flash` | Ambiguous claim-type decisions |
| `extractor` | `opencode` | `deepseek-v4.1-flash` | Bounded claim extraction |
| `reviewer` | `opencode` | `deepseek-v4-pro` | Structured evidence review and dossier proposal |

The run configuration records JSON-object output and a 128,000-token context.
The run manifest records the provider, role, and model assignment, so the table
above is a projection of the run record, not a reconstruction from memory.

The committed [`config.example.toml`](../config.example.toml) is a separate
example: it uses OpenRouter and `openrouter/auto`. The measured run used a local
`opencode` configuration that is not committed. No key appears in either file.

## 2. Hardware and environment

| Item | Value |
| --- | --- |
| Hardware | `unknown` — the run manifest does not record CPU, RAM, or GPU |
| Operating system | not recorded in the manifest |
| Python | not recorded per run; the project supports Python 3.12–3.14 |
| Network | provider API over HTTPS; no local model |

The report says `unknown` rather than guessing. A judge can reproduce the scale
on any machine that runs Python 3.12+ and `uv`; the dominant cost is provider
latency, not local compute.

## 3. Commands

The measured run's input path was not stored in the run database
(`manifest_path` is null), so the command below is the reproducible form, not a
literal shell history. The run ID and output path are exact.

```bash
# The key is exported in the user's shell only; never commit it or paste it.
export AIVONY_API_KEY=...

uv run aivony doctor --no-probe
uv run aivony review <paper-01-folder> \
  --out "$HOME/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162"
```

The implemented CLI contract is:

```bash
uv run aivony review <folder> --out <new-or-empty-run-dir>
```

`--out` must be new or empty for a fresh run. Use `--resume <run-dir>` to
continue an interrupted run. The full CLI surface is in
[`README.md`](../README.md).

### Final collection command (pending)

The real collection run is not done. When the key is available, the exact
pending sequence is:

```bash
export AIVONY_API_KEY=...                 # user's shell only
uv run aivony doctor --no-probe           # should report ready
uv run aivony plan .ai/data               # 5 papers, 15 calls, 89,331 input tokens
uv run aivony review .ai/data \
  --out "$HOME/.aivony/out/starter-calibration-<fresh-timestamp>"
```

`.ai/data` is the local, git-ignored starter collection. It is not distributed
with this repository. Use a fresh output directory; do not reuse the directory
of an earlier run.

## 4. Paper 01 measured run

| Field | Value |
| --- | --- |
| Paper | `01_Meigs_2008_Type_2_Diabetes` |
| Run ID | `01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162` |
| Commit | `613ec9122977b24aa97e941ceea53908d6144559` |
| Pipeline / policy / prompt | `0.1.0` / `1` / `1` |
| Status | `complete` |
| Validation | `ok` (0 linter findings) |
| Wall time | **247.4 s** (4m07.4s) |
| Model calls | **2** (1 extractor, 1 reviewer) |
| Prompt tokens | **43,207** |
| Output tokens | **21,360** |
| Reasoning tokens | **17,980** |
| Total prompt + output | **64,567** |
| Cost, free tier | **unavailable** |
| Cost, paid equivalent | **unavailable** |

### Calls by role

| Role | Model | Calls | Prompt | Output | Reasoning | Latency |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `extractor` | `deepseek-v4.1-flash` | 1 | 1,488 | 5,509 | 4,869 | 50,022 ms |
| `reviewer` | `deepseek-v4-pro` | 1 | 41,719 | 15,851 | 13,111 | 195,437 ms |
| **Total** | | **2** | **43,207** | **21,360** | **17,980** | **245,459 ms** |

Wall time minus call latency is about 1.9 s of local overhead. The two calls
both returned HTTP 200 with no retry.

### Output of the run

- 8 claims; **7 Verified**, **1 Cannot be assessed**, **0 Contradicted**.
- 23 evidence references: 11 `section_span`, 10 `table_cell`, 2 `page_span`.
- All 23 references have tier `paper_table`; 14 distinct spans are cited.
- Parse: 12 of 12 PDF pages parsed, 0 skipped; 23 table spans, 1 figure.
- Data and code: two CSVs listed as `processed_data`; `checks: []`;
  `execution_status=execution_disabled`.
- Quarantine: `supplements/correction.pdf` (correction) and span `S28`
  (`paper.pdf`, replication study). Neither entered the visible manifest.
- `run_log.json`: **absent** from this older output directory. Metrics are read
  from `~/.aivony/runs/<run-id>/run.sqlite`. Newer runs publish
  `run_log.json`; the final collection run must use the newer path.

The dossier is at
`~/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162/01_Meigs_2008_Type_2_Diabetes/dossier.json`.
It is local output, not a committed competition artifact.

## 5. Collection estimate

`uv run aivony plan .ai/data` (exit 0, no model call) produced the following
plan. This is an **estimate**, not a measured collection run.

| Paper | Files | PDF pages | Quarantined | Code detected | Est. calls | Est. input tokens |
| --- | ---: | ---: | --- | --- | ---: | ---: |
| `01_Meigs_2008_Type_2_Diabetes` | 5 | 12 | `supplements/correction.pdf`; `paper.pdf` span `S28` | no | 3 | 14,005 |
| `02_Cohen_2018_CancerSEEK` | 3 | 7 | none | no | 3 | 12,257 |
| `03_Strittmatter_1993_APOE_Alzheimers` | 4 | 5 | none | no | 3 | 8,980 |
| `04_Parsons_2008_Glioblastoma` | 11 | 13 | none | yes | 3 | 12,360 |
| `05_Mathys_2019_Alzheimers_Single_Cell` | 13 | 24 + 4 + 5 | `supplements/author_correction.pdf` | no | 3 | 41,729 |
| **Total** | | | | | **15** | **89,331** |

- No missing files and no held pages were reported.
- Cost: **unavailable in the archived plan**. Three roles resolve to `opencode`
  models; OpenCode Console rows were added on 2026-12-09, so a new plan is
  priced.
- The estimate is input-only: it uses
  `(page_chars + preview_chars) // 4 + 2000` and adds 800 output tokens per
  call. It is not a measured run.

## 6. Plan versus measured: a known underestimator

Paper 01 gives a direct comparison between the plan and the measured run:

| Quantity | Plan | Measured `c162` | Ratio |
| --- | ---: | ---: | ---: |
| Calls | 3 | 2 | 0.67× |
| Input tokens | 14,005 | 43,207 | **3.09×** |
| Prompt + output tokens | 14,005 (input estimate) | 64,567 | **4.61×** |

The plan overestimates calls and underestimates tokens. The gap comes from the
full reviewer request expansion and from output tokens, which the plan does not
model. Treat the 89,331-token collection figure as a lower bound for input
planning, not as a budget guarantee. The plan implementation is
`src/aivony/service/preflight.py`; this document does not change it. The final
collection run must replace this comparison with measured numbers.

## 7. Cost: why the archived run is unavailable

The configured provider tier is `paid`. The run recorded `NULL` in both
`model_calls.cost_free_usd` and `model_calls.cost_paid_usd`, and
`papers.cost_usd` is `NULL`. The reason is data, not a code failure:

- When the run was made, [`pricing.json`](../pricing.json) contained rows for
  `openrouter` models only and had no row for `opencode/deepseek-v4.1-flash`
  or `opencode/deepseek-v4-pro`.
- The code has no fallback price. A missing row means `null`, never `0`.
- The plan therefore also reported cost as unavailable and named the unpriced
  roles.

OpenCode Console prices for the three roles were added to `pricing.json` on
2026-12-09 (source: `https://opencode.ai/console/models`), so a new run is
priced. The archived run is not repriced retroactively: its stored call rows
keep the honest `unavailable` value. The free-tier and paid-equivalent columns
are separate fields by design. A measured `0.0` would mean a genuinely free
request (free tier, cache hit, or zero billable tokens), which is not the case.
Do not estimate from unrelated OpenRouter rows.

## 8. What is still missing for the final run

1. Restore `AIVONY_API_KEY` in the user shell and confirm `doctor` without
   `--mock`.
2. Run `plan` and `review` on all five papers; record per-paper status, parse
   quality, linter findings, calls, tokens, wall time, and cost.
3. Record whether deterministic checks ran and whether execution consent was
   granted; the audited runs used `execution_disabled` and `checks: []`.
4. Add `opencode` prices or keep cost `unavailable` in the final docs.
5. Score the final dossiers with [`QUALITY_RUBRIC.md`](QUALITY_RUBRIC.md) and
   replace the pre-change score in [`QUALITY_SCORE.md`](QUALITY_SCORE.md).
6. Perform at least two measured prompt iterations and re-run paper 01 and the
   collection.
7. Publish `run_log.json` in the final output directory.
8. Record the final commit hash and video link in
   [`WRITEUP.md`](WRITEUP.md) and [`SUBMISSION.md`](SUBMISSION.md).

The final run has no measured time or cost yet. That is the main limitation of
this document.

## 9. Source artifacts

| Artifact | Location |
| --- | --- |
| Run database `c162` | `~/.aivony/runs/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162/run.sqlite` |
| Dossier `c162` | `~/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162/01_Meigs_2008_Type_2_Diabetes/dossier.{json,md}` |
| Debug events `c162` | `~/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-044901-c162/debug.jsonl` |
| Plan | `uv run aivony plan .ai/data` (no run directory) |
| Calibration report | `.ai/calibration/20261209-023749/report.md` (local, git-ignored) |
| Failure `df06` | `~/.aivony/out/01_Meigs_2008_Type_2_Diabetes-20261209-014130-df06/` |

The local paths are evidence for the author and for a judge who reruns the
collection; the repository only ships the synthetic fixture and the code.
