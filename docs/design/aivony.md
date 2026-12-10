# AIvony — Evidence-Traced Review of Scientific Papers

* **Author:** DevGreem
* **Status:** Draft
* **Date:** 2026-12-08

---

## Overview

AIvony is a local Python application that reviews a folder of scientific papers and writes one evidence-traced dossier per paper plus a collection summary. It is a solo entry for the AI Robotix hackathon. The judges score a Kaggle Writeup and the linked public repository, not a hosted service.

The system runs as a library, a CLI, and a desktop window over one core. It parses each paper into page-anchored text, tables, figures, and locators; runs one structured review call per paper; inspects data and code through a consent-gated tool loop; validates every citation with a mechanical linter; and renders Markdown and JSON dossiers. A run log records the provider, model, tokens, time, and cost for every call.

The design bet is that traceability and honest uncertainty matter more than model quality. Every finding carries a locator. Prohibited sources are quarantined before the reviewer can read them. When the evidence needed for a claim is absent, the system says `Cannot be assessed` instead of inventing evidence.

## The Problem

The hackathon asks for a system that reviews scientific papers from any field. For each paper, it must read the paper, its data, supplements, and code when provided; check whether the evidence supports the main claims; and write a dossier with a summary, numbered claims, an evidence check, a data and code check, reporting gaps, questions for the authors, and a recommendation with confidence. Every finding must cite the paper ID and an exact location. The full rules live in `docs/competition/rules.md`; the folder format is in `docs/competition/data.md`.

Most paper-review systems fail in three predictable ways. They summarize instead of checking: the dossier is fluent, but the citations are decorative. They treat the authors' own tables as independent evidence: a number that matches the paper's table is marked verified even when the table is the only source. They invent evidence when the paper does not provide it: a missing supplement becomes a confident finding. A judge can check a citation in seconds, so one invented page number or one quoted number that is not on the page damages the whole submission.

The starter collection makes the distinction concrete. Two papers ship CSVs that transcribe the paper's own tables; one ships an author workbook; one ships processed data; one ships eight supplementary tables. Two papers include corrections, which the rules forbid using. A system that treats all of these as "data" becomes a summarizer. A system that classifies evidence strength and says `Cannot be assessed` when the evidence is missing is both more honest and more useful.

The hackathon also requires a public repository with setup instructions, a project document, one documented real failure, run details, and a video. Those are not afterthoughts: the design has to make them producible from the run artifacts.

The binding constraint is time. The author has about 31 waking hours, no GPU, and a free-tier API for the final run. Development uses the author's OpenCode credit so debugging does not consume the final quota.

## Goals

* Produce one dossier per paper with the seven required sections, and a collection summary with conflicts, shared data, and further evidence needed.
* Cite an exact location for every finding: section, page, table, figure, or file and line.
* Enforce the evidence rules at the capability level: corrections, retractions, and commentaries are quarantined and never reach the reviewer.
* Make traceability mechanical: the linter rejects unresolvable citations, missing sections, summaries over 150 words, numbers absent from their cited span, and citations to quarantined spans.
* Distinguish evidence strength: `Verified` only when the evidence type matches the claim type; `Cannot be assessed` when it does not.
* Run on a judge's Windows or Linux machine with their own key, with `aivony plan` and `aivony doctor` before any token is spent.
* Record models, versions, providers, tokens, time, and cost per paper and per collection.
* Keep competition data out of the public repository and out of logs and dossiers beyond short quotes.

## Non-Goals

* A public multi-user service.
* Recursive citation chasing or fetching cited papers.
* Independent replication of every analysis.
* Domain-specific scoring rubrics.
* Training or fine-tuning.
* Contacting authors or editing papers.
* OCR for scanned papers in v1; a scanned page is reported as unparsable.
* Perfect scientific truth. The system reports whether the available evidence supports a claim, not whether the claim is true.

## Open Questions

* Table extraction quality with `pdfplumber` on papers 03 and 04. Measure before committing; if table extraction fails, report the limitation instead of adding an AGPL dependency.
* OpenCode API compatibility: base URL, model IDs, JSON-output support, and rate limits. Measure in M0.
* Windows install of the native window: WebView2 presence and pywebview behavior. Measure in M0.
* Actual call count and wall-clock time for a paper-01 review. Measure in M1.

## Critical User Journeys

### CUJ 1: A judge runs the starter collection

* **Given**: a clean clone, Python 3.12, a provider key in an environment variable, and the starter collection downloaded to `.ai/data/` (git-ignored) or an external folder. A clean clone alone contains only the synthetic fixture.
* **When**: the judge runs `aivony doctor`, then `aivony plan ./papers`, then `aivony review ./papers --out ~/.aivony/out/run1`.
* **Then**: `index.md` lists five papers with recommendation, confidence, verdict counts, and cost; each dossier passes the linter; `collection_summary.md` exists; `run_log.json` records provider, model, tokens, time, and cost per call; the command exits 0.

### CUJ 2: The author inspects a wrong verdict

* **Given**: a completed run with a suspicious `Verified` claim.
* **When**: the author runs `aivony inspect --run run1 --claim C3`.
* **Then**: the output shows the claim, the candidate spans and ranks, the selected span, the verdict basis, the confidence rationale, the model calls that produced it, and the parse quality of the page. The documented failure is written from that record.

### CUJ 3: A judge declines code execution

* **Given**: a paper with a `data/` folder that contains a script.
* **When**: the judge runs `aivony review ./papers --out ~/.aivony/out/run1 --no-exec`.
* **Then**: no subprocess runs; the data and code section says "execution not enabled"; the rest of the dossier is produced; the linter accepts the execution status; the run log records the decision.

### CUJ 4: The classifier quarantines a correction

* **Given**: a folder with `supplements/correction.pdf`.
* **When**: the review runs.
* **Then**: the file appears under excluded files with reason `prohibited_type`; no verdict cites it; the visible manifest contains only allowed spans; the separate-file and embedded-page canaries produce identical verdicts with and without the correction.

### CUJ 5: The author assigns different providers to different roles

* **Given**: two providers are configured, one for the classifier and one for the reviewer.
* **When**: the review runs.
* **Then**: every model call records its role, provider, and model; the run log shows the split; a missing provider for a required role stops the run at preflight with the role name.

## Review Policy

This section is the written oracle for the review prompt and the linter. It is versioned with the dossier schema; a policy change bumps both the schema version and the prompt version. The prompt's constraint text and the linter's compatibility table are generated from the matrix below, so they cannot drift.

### Claim type determination

Claims are extracted first by the extraction stage. Claim type is then decided before evidence selection by a separate one-call pass that sees only the claim text, not the candidate spans: a deterministic trigger list first, then the classifier role for ambiguous claims. The review call receives the types and may raise a claim's standard; it cannot lower it. A disagreement triggers a structured `type_dispute` that re-runs the type pass on the claim text with a reason; `Claim.claim_type_source` is `trigger`, `classifier`, `reviewer_dispute`, or `author` (the project author's manual override, never the paper's authors). A lowered type requires the dispute record, and the linter rejects a lower type without it.

### Total evidence matrix

`Verified` is allowed only when the claim type, the evidence tier, and the `basis_code` are a row in this table. Any other combination cannot be `Verified`; the verdict is `Contradicted` when a conflicting span exists, otherwise `Cannot be assessed`.

| Claim type | Allowed tiers for `Verified` | Required `basis_code` | If the row is not met |
| --- | --- | --- | --- |
| `descriptive` | independent_data, author_data, processed_data, paper_table, transcription | `internal_consistency` or `none` | `Cannot be assessed` |
| `predictive` | independent_data, author_data, processed_data | `out_of_sample` or `held_out_validation` | `Cannot be assessed` |
| `causal` | independent_data, author_data, processed_data | `randomized`, `intervention`, or `adjusted_observational` | `Cannot be assessed` |
| `prevalence` | independent_data, author_data, processed_data | `denominator_and_frame` | `Cannot be assessed` |
| `comparative` | independent_data, author_data, processed_data | `comparator_and_test` | `Cannot be assessed` |
| `mechanistic` | independent_data, author_data, processed_data | `perturbation_or_assay` | `Cannot be assessed` |
| `novelty` | — | — | `Cannot be assessed` |

Evidence tiers, strongest to weakest: `independent_data` > `author_data` > `processed_data` > `paper_table` > `transcription` > `none`. `independent_data` means a public dataset, cohort, or code record cited by the paper and fetched through the resolver; it is not produced by the paper's authors. `author_data` and `processed_data` come from the manifest. `paper_table` means an in-document table, figure, or text statement from the paper itself; the locator kind records whether it is a table, figure, or text span. `transcription` means a copy or extract of the paper's own numbers, including a CSV that transcribes a table. A `descriptive` claim can be `Verified` on `paper_table` or `transcription`; it means "the paper reports this", not "the paper's analysis is valid". A vision transcription is recorded as `transcription` with `source_kind=vision_transcription`; it can corroborate, but it cannot be the sole support for `Verified`. The linter rejects a `Verified` whose only evidence ref has `source_kind=vision_transcription`; the reason code is `vision_transcription_only`.

`internal_consistency` is allowed only for `descriptive`; it cannot support an inferential `Verified`. `prior_work` is removed: novelty claims are always `Cannot be assessed` because the system does not fetch cited papers or search the literature.

| `basis_code` | What it means |
| --- | --- |
| `randomized` | Participants or units were randomly assigned to the compared groups. |
| `intervention` | The study manipulated the supposed cause. |
| `adjusted_observational` | The study is observational and adjusts for named confounders. |
| `out_of_sample` | The model or score was evaluated on data not used to fit it. |
| `held_out_validation` | A held-out split or external cohort was used for validation. |
| `denominator_and_frame` | The frequency has a denominator and a described sampling frame. |
| `comparator_and_test` | The comparison has a control group and a statistical test with variance. |
| `perturbation_or_assay` | The mechanism was tested by a perturbation or a direct assay. |
| `internal_consistency` | The paper's own reported numbers agree; descriptive only. |
| `none` | No design basis; a contradiction of a reported value, or a descriptive claim. |

### Verdict and reason codes

The verdict is one of `Verified`, `Contradicted`, `Cannot be assessed`. Reason codes: `evidence_supports`, `evidence_conflicts`, `no_evidence`, `evidence_not_locatable`, `evidence_quarantined`, `evidence_access_controlled`, `evidence_unreadable`, `execution_disabled`, `vision_disabled`, `vision_transcription_only`, `inference_standard_not_met`. `pipeline_error`, `model_unavailable`, `too_long`, and `failed` are `ClaimStatus` values, not verdicts. A claim with a pipeline error is excluded from the verdict counts and shown as a system failure, never as a scientific conclusion.

A `Contradicted` verdict requires at least one evidence reference whose value or statement conflicts with the claim at a resolvable span. The `Verified` matrix does not apply to `Contradicted`; the basis code may be `none` or the design basis, but the conflicting span is mandatory. A `paper_table` or `transcription` mismatch is a `data_integrity_finding`, not a scientific `Contradicted`; an inferential `Contradicted` requires `author_data`, `processed_data`, or `independent_data`. A `descriptive` number conflict may be `Contradicted` only when the conflicting value is in the paper itself or a stronger tier, and the prose must say what is contradicted.

### Main, central, and key analysis

* `main claim`: a claim the paper presents in the abstract or the results conclusion, or one of the 5-8 claims the extractor marks `is_main`.
* `central claim`: the single claim the title or abstract presents as the paper's main finding. At most one per paper; if several qualify, the first in the abstract.
* `key analysis`: a data or code check attached to a main claim.

These fields are stored on the claim (`is_main`, `is_central`) and on the check (`claim_id`); the recommendation and confidence rules read them from the record, not from prose.

### Confidence

There are two confidence values with different meanings; they are not interchangeable.

`Recommendation` carries the dossier-level confidence the competition asks for:

* `confidence_percent`: an integer 0–100 chosen by the reviewer. It is the reviewer's confidence score on the versioned rubric, not a calibrated probability.
* `confidence`: the level derived in code from the percentage: `low` 0–39, `medium` 40–69, `high` 70–100. The model never chooses this level for the recommendation.
* The recommendation **decision** stays deterministic (`Reject` / `Major revision` / `Minor revision` / `Accept`); the percentage does not alter it. Whenever a policy pass (a main value change, a new gap, a check result, or `too_long`) recalculates the recommendation, the reviewer percentage is preserved and capped at the maximum of the implied level: `low` at most 39, `medium` at most 69, `high` at most 100. The cap is recorded in metadata.
* If the reviewer omits the recommendation, the policy derives the decision and level as before and uses a fixed midpoint percentage per level: `low` 20, `medium` 55, `high` 85. The record is marked `recommendation_source = "policy_fallback"`.

`VerdictRecord.evidence_confidence` is the per-claim evidence strength:

* `high`: `independent_data` or `author_data` with a matching basis.
* `medium`: `processed_data` or `paper_table` with a matching basis.
* `low`: `transcription` (including vision transcription) or `none`.

Synthesis recomputes the per-claim level from the cited evidence tiers, and the linter rejects a mismatch. This value is an internal evidence audit: it stays in `dossier.json`, the linter, and the store, and it is not rendered in `dossier.md` (no `Confidence` column and no `Evidence confidence` line). There is no per-claim percentage.

The reviewer writes a one-sentence recommendation rationale. The linter requires a v2 dossier to carry `confidence_percent`, checks that `confidence == confidence_level(confidence_percent)`, and requires a non-empty rationale. It does not compare the recommendation percentage with the deterministic recommendation rubric; the decision is validated separately by `check_recommendation`.

### Recommendation function

Apply the first matching rule; do not combine them:

1. `Reject` if the central claim is `Contradicted`.
2. `Major revision` if any main claim is `Contradicted`, any key analysis is `Cannot be assessed`, or any main claim is `Cannot be assessed`.
3. `Minor revision` if no main claim is `Contradicted` or `Cannot be assessed` and the only gaps are reporting gaps.
4. `Accept` if every main claim is `Verified`.
5. If no main claim was extracted, the paper is `failed` with `no_main_claims`.

The recommendation carries `basis_refs` to the claims and gaps that justify it. The decision is independent of the confidence percentage.

### Locators and spans

Locator kinds: `page_span` (file, PDF page, character range, optional bbox, text hash), `section_span` (file, section, character range; produced by the parser's heading map), `table_cell` (file, page, table ID, row, column, caption), `sheet_cell` (file, sheet, row, column), `figure_caption` (file, page, figure ID, caption range), `file_line` (file, line range), and `image_transcription` (file, page, bbox, image hash, model version). The PDF page is the citation page; the printed page is stored when the parser can infer it.

### Placeholder grammar

Model-authored prose uses two placeholder forms:

* `{{span:ID}}` resolves to the exact stored text of a visible span.
* `{{derived:ID}}` resolves to a value the renderer computes from a `DerivedValue` record (operation, input span IDs, unit, precision). The model supplies the operation and inputs, not the output; the renderer computes it and the linter verifies the arithmetic.

Check results are structured records in the data and code section, not placeholders; they carry their own locator. The renderer substitutes the placeholders; the linter resolves every placeholder and rejects unknown or quarantined IDs. No numeric literal that is a reported quantitative result appears in model-authored prose outside a placeholder; years, table/figure/section numbers, citation numbers, and non-result counts are allowed. The allowlist lives in `policy.py`. The summary is counted after expansion, not before.

### Reporting gaps, questions, and recommendation

`ReportingGap` is a structured record: `id`, `gap_type` (`documented_problem` or `missing_information`), `text`, `basis_refs` (a locator or claim ID), and an `inference` flag with an `inference_reason` when no locator exists. A `documented_problem` is never inference; it must have a locator. `Question` carries `basis_refs`, `inference`, and `inference_reason`. The recommendation carries `basis_refs`. `CollectionSummaryRecord` carries the `inference` flag and `inference_reason` per assertion, not per record; a cross-paper conflict or shared-data assertion is never inference. The linter rejects a factual finding without a locator; a question may be inference only with a reason.

### Manifest mapping

When `sources.csv` is present, the classifier maps `material_type` to a label and an evidence tier:

| `material_type` | Label | Tier or handling |
| --- | --- | --- |
| `Article PDF` | paper | visible; `paper_table` for its tables, figures, and text statements |
| `Correction PDF` | correction | quarantine |
| `Extract from publication` | transcription | `transcription` |
| `Author workbook` | data | `author_data` |
| `Author supplementary table` | data | `author_data` |
| `Processed study data` | data | `processed_data` |
| `Data documentation` | metadata | not evidence; visible as documentation |
| `Supplement PDF` | supplement | visible; default `paper_table`; author data -> `author_data`; a copy of the paper's numbers -> `transcription`; the classifier records the tier and reason |

Unknown values fall back to filename and header rules and are logged. The manifest is resolved from `--manifest`, `AIVONY_MANIFEST`, or `<folder>/sources.csv`, in that order.

### Quarantine policy

The policy is page- and span-level, not only file-level. Each page's header region is scanned with the deterministic rules; ambiguous pages go to a `held` state, listed in the dossier's excluded files. `aivony release-held --run <id> --span <id>` records an audit event, re-parses the source, creates a new visible-manifest version, and re-reviews the affected paper; deny-overrides still blocks corrections, retractions, commentaries, peer reviews, replication studies, and published re-analyses. A page or span with one of those labels is excluded from the visible index. A "Corrected" header on a published article is not a correction label; "Correction to" or "Erratum" is. The quarantine record stores the hash, the label, the reason, and a redacted header span, never the body. The canary includes a separate correction file and an embedded correction page.

### Generated enforcement

The matrix, the confidence rules, and the recommendation function are the single source in `src/aivony/policy.py` (`POLICY_VERSION`, `CLAIM_MATRIX`, `BASIS_CODES`, `CONFIDENCE_RULES`, `RECOMMENDATION_RULES`). `validate/rules.py` and `review/prompt.py` import it; the Markdown table is a render, not the source. Tests cover: every claim type has a total mapping; a recommendation level must match its derived percentage; a per-claim `evidence_confidence` must match the tier mapping; a `prevalence` claim on `transcription` fails; a `causal` claim relabeled `descriptive` is caught by the type pass or requires a `type_override_reason`; a novelty `Verified` fails; a vision-only `Verified` fails; a collection-summary inference without a flag fails.

## Technical Plan (Architecture)

### 1. System shape

AIvony is one Python package with a typed core, adapters at the edges, and two shells: a CLI and a NiceGUI window. The core does not import the shells. The CLI is the runnable artifact; the UI calls the same service and never reads the store or artifacts directly.

```text
folder
  |
  v
[ingest_files] --> file_manifest: file-level allowlist
  |
  v
[parse_memory] --> ParsedDocument: pages, spans, tables, figures, locators (not persisted)
  |
  v
[classify_pages] --> visible_manifest, quarantine_manifest, resource_scope (page/span level)
  |
  v
[persist_visible] --> only visible spans in the store
  |
  v
[extract_claims] --> Claim[]: text, locator, is_main, is_central
  |
  v
[classify_types] --> claim types, claim_type_source
  |
  v
[review] --> ReviewRecord: evidence_candidates, provisional verdicts, vision/data/code plans, prose
  |  ^
  |  +-- [inspect] tools: read_data_slice, fetch_resource, run_code (consent)
  |  +-- [resolve] allowlisted fetch, resource catalog
  |  +-- [vision]  image transcription (only when the toggle is on)
  v
[apply_checks] --> ReviewRecord with check results and vision spans
  |
  v
[synthesize] --> final verdicts, per-claim confidence, recommendation (% + level)
  |
  v
[summarize] --> CollectionSummaryRecord
  |
  v
[lint]   --> ValidationReport (dossiers + collection summary)
  |
  v
[render] --> dossier.md, dossier.json, index.md, collection_summary.md, run_log.json
```

The pipeline is deterministic except for model calls: claim extraction, the claim-type classifier for ambiguous claims, the per-paper review, the classifier fallback for ambiguous files, the bounded inspector and vision sub-stages, and the collection summary. The synthesis pass is deterministic: it never calls a model and caps the reviewer's recommendation percentage when a policy change alters the decision. The reviewer has a closed, read-only tool set over the visible manifest: `list_visible()` and `read_visible(span_id)`, capped at 4 calls. It never receives a filesystem path and cannot open the quarantine store. The inspector is the other tool loop, over data and code. `plan` reports the worst case: 1 extraction + 1 type + 1 review + 4 reviewer tool calls + 1 classifier + 3 vision + 12 inspector calls per paper, plus 1 collection summary per run.

### 1.1 Service sequence

The diagram and `ReviewService` use one ordered list; no second sequence exists.

1. `ingest_files` — file allowlist from the manifest, filename, and first-page headings.
2. `parse_memory` — parse allowed files into `ParsedDocument`; no store writes.
3. `classify_pages` — page/span header scan; visible, quarantine, and resource manifests; `held` pages.
4. `persist_visible` — write only visible spans; quarantine hash and redacted header only.
5. `extract_claims` — claim text, locator, `is_main`, `is_central`.
6. `classify_types` — claim type and `claim_type_source`.
7. `review` — evidence candidates, provisional verdicts, prose, vision/data/code plans.
8. `resolve` / `vision` — optional, bounded, consent-gated.
9. `inspect` — deterministic checks first, agentic loop for irregular data.
10. `apply_checks` — attach results; mark confidence stale on a main-verdict change.
11. `synthesize` — final verdicts, tier-derived per-claim confidence, recommendation decision with the reviewer percentage capped.
12. `summarize` — one collection-summary call.
13. `lint` — validator over the final `DossierRecord` and `CollectionSummaryRecord`.
14. `render` — dossier, index, summary, run log.

### 2. Package and import boundaries

| Package | Responsibility | Must not import |
| --- | --- | --- |
| `aivony.types` | Frozen domain models, enums, locator encoding, schema version. | Any other internal package. |
| `aivony.policy` | Versioned matrix, basis codes, confidence and recommendation rules. | `parse`, `review`, `validate`, `ui`, `cli`, `store`, `llm`. |
| `aivony.parse` | `pypdfium2` text/pages, `pdfplumber` tables, spreadsheet and code readers, image rendering. Returns `ParsedDocument`. | `review`, `ui`, `cli`. |
| `aivony.classify` | File and page rules plus optional header-only model classifier. Returns the visible, quarantine, and resource manifests. | `review`, `ui`. |
| `aivony.review` | Extracts claims, classifies types, builds the per-paper request, parses `ReviewRecord`, stores evidence candidates. | `ui`, `cli`. |
| `aivony.inspect` | Deterministic check templates first, closed tool loop for irregular data. Returns `CheckResult[]`. | `ui`, `cli`. |
| `aivony.resolve` | Allowlisted resolver: identifier extraction, DOI metadata, bounded fetch, structured catalog. | `review`, `ui`, `cli`. |
| `aivony.validate` | Linter over the final `DossierRecord` and `CollectionSummaryRecord`. | `ui`, `cli`. |
| `aivony.render` | Markdown and JSON renderers, placeholder substitution, index and summary. | `ui`, `cli`. |
| `aivony.store` | SQLite repository, file store, cache, atomic publish. | `ui`, `cli`. |
| `aivony.llm` | Provider gateway, rate limiter, cache, cost ledger. | `review`, `inspect`, `ui`, `cli`. |
| `aivony.service` | `ReviewService` facade: start, progress, resume, inspect. | `ui`, `cli`. |
| `aivony.cli` | Typer commands and exit codes. | `ui`. |
| `aivony.ui` | NiceGUI screens. Calls `service`; never reads the store or imports the pipeline. | `review`, `inspect`, `parse` internals. |

Import order (each layer may import the previous): `types`, `policy` → `parse`, `classify`, `llm`, `store` → `review`, `inspect`, `resolve`, `validate`, `render` → `service` → `cli`, `ui`. The package split is logical; v1 may collapse `review` and `inspect` into `pipeline` if the schedule requires. The import-linter is optional until the boundaries stabilize.

### 3. Domain model

| Type | Fields |
| --- | --- |
| `PaperId` | Folder name. Stable across a run. |
| `Locator` | `kind` plus `file`, `page`, `char_start`, `char_end`, `bbox`, `text_hash`, and kind-specific fields. |
| `Claim` | `id` (`C1`, `C2`), `text`, `claim_type`, `claim_type_source`, `type_dispute`, `is_main`, `is_central`, `status`, `quantitative` JSON, `locator`. |
| `EvidenceRef` | `span_id`, `locator`, `text`, `tier`, `source_kind` (including `vision_transcription`), `matches_claim`. |
| `VerdictRecord` | `value`, `reason_code`, `basis_code`, `basis_refs`, `evidence_confidence`, `evidence_confidence_rationale`, `evidence_refs`. |
| `DataCodeCheck` | `files`, `tiers`, `checks`, `execution_status`, `isolation_tier`, `outcomes`. |
| `CheckResult` | `claim_id`, `template_id`, `inputs`, `output`, `reported_value`, `locator`, `status`, `basis_code`, `tier`, `source_kind`, `evidence_ref`. |
| `DossierRecord` | `schema_version`, `paper_id`, `status` (`ok`, `failed`, `too_long`), `failure_reason`, `sections_not_assessed`, `summary`, `main_claims`, `evidence_check`, `data_code_check`, `reporting_gaps`, `questions`, `recommendation`, `excluded_files`, `metadata`. |
| `CollectionSummaryRecord` | `conflicts`, `shared_data`, `further_evidence`, each with paper and claim references, plus a per-assertion `inference` flag and `inference_reason`. |
| `RunManifest` | `run_id`, `name` (optional human label), `schema_version`, `pipeline_version`, `policy_version`, `prompt_version`, `git_commit`, `config_hash`, `manifest_path`, `providers`, `roles`, `execution_consent`, `vision_enabled`, `allow_in_repo`, `too_long_policy`, `budget`, `input_hashes`, `started_at`, `ended_at`. |

`Locator` kinds: `page_span`, `section_span`, `table_cell`, `sheet_cell`, `figure_caption`, `file_line`, `image_transcription`. The JSON encoding is versioned. The rendered citation is human-readable (`paper.pdf p. 4, Table 2, row 3`), while the JSON carries the full locator.

Claim types: `descriptive`, `predictive`, `causal`, `prevalence`, `comparative`, `mechanistic`, `novelty`. The type selects the evidence standard from the total matrix in the Review Policy. It does not add a fourth verdict.

Evidence tiers: `independent_data`, `author_data`, `processed_data`, `paper_table`, `transcription`, `none`. `source_kind` is separate: `text`, `table`, `figure`, `file`, `vision_transcription`.

Verdict reason codes: `evidence_supports`, `evidence_conflicts`, `no_evidence`, `evidence_not_locatable`, `evidence_quarantined`, `evidence_access_controlled`, `evidence_unreadable`, `execution_disabled`, `vision_disabled`, `vision_transcription_only`, `inference_standard_not_met`. `pipeline_error`, `model_unavailable`, `too_long`, and `failed` are `ClaimStatus` values, not verdicts. A claim with a pipeline error is excluded from the verdict counts and shown as a system failure.

The reviewer chooses the recommendation confidence percentage and writes its rationale; code derives the recommendation level. The per-claim `evidence_confidence` is derived from the cited evidence tier, not chosen as a free value. The linter checks the recommendation percentage/level consistency and the per-claim tier mapping.

Additional domain types: `DerivedValue` (operation, input span IDs, unit, precision; the renderer computes the output); `VisionNeed` (claim ID, figure locator, reason); `ReportingGap` (`id`, `gap_type`, `text`, `basis_refs`, `inference`); `Question` (`text`, `basis_refs`); `Recommendation` (`decision`, `confidence`, `confidence_percent`, `rationale`, `basis_refs`). `Claim` carries `status` and `claim_type_source`; `Verdict` carries `basis_code`, `basis_refs`, and `evidence_confidence`.

### 4. Review call contract

Input: paper ID, page-anchored visible spans, table and figure captions, a compact data preview (5 rows and 2,000 characters per sheet), the Review Policy (the total matrix, confidence scales, recommendation function), the extracted claims and their types, the closed verdict vocabulary, the placeholder grammar, and the output JSON schema. The review call may raise a claim's standard; a lower type requires a structured `type_dispute`. The reviewer has a closed, read-only tool set over the visible manifest: `list_visible()` and `read_visible(span_id)`, capped at 4 calls. It never receives a filesystem path and cannot read the quarantine store.

Output: a `ReviewRecord` that references the extracted claim IDs. It carries `evidence_candidates` (two or three per claim, each with rank and a reject reason, to populate `claim_decisions`), provisional verdicts with `basis_code`, confidence, rationale, a data and code plan, a `vision_need` list, `derived_values` (operation plus input span IDs), reporting gaps split into documented problems and missing information, questions with `basis_refs`, and a recommendation with `basis_refs` and an integer `confidence_percent` (the level is not returned). All model-authored prose uses `{{span:ID}}` and `{{derived:ID}}` placeholders; check results are structured records with a locator, not placeholders. The model does not retype numbers or quotes.

The verdicts are provisional until `apply_checks` and `synthesize` run. If a paper exceeds the token threshold, `review` asks the user (or reads `--on-too-long`) to stop or continue with `too_long_summary`, a deterministic extract of the abstract, section headings, and tables/captions. `stop` marks the paper `too_long`; the run continues other papers and exits 3 at the end. `too_long_summary` records `sections_not_assessed` and caps the recommendation confidence percentage at 69 (`medium`). The default is `ask` on a TTY and `stop` otherwise; the choice is stored in the run manifest.

### 5. Inspector contract

The inspector receives the paper's data and code inventory and the claims that depend on data or code. The deterministic check templates run first: row count, column sum, rate n/N, group comparison, and reported-versus-recomputed delta. The agentic loop is used only for data that does not fit a template. Tools:

* `read_data_slice(file, sheet, start_row, end_row, columns)` returns a bounded slice.
* `fetch_resource(resource_id)` returns an allowlisted, cached resource or a failure class.
* `run_code(file, args)` runs a script only when consent is enabled.

If execution is declined, `run_code` is not registered and the dossier records `execution_disabled`. Caps: 12 tool calls, 120 seconds, 100 MB per paper, two data checks per paper. The inspector returns `CheckResult[]` attached to claim IDs and check IDs. Each `CheckResult` carries a locator (`table_cell`, `sheet_cell`, or `file_line`), a `tier`, a `source_kind`, and a `basis_code`; `apply_checks` rejects a result without a locator and materializes an `EvidenceRef` when it changes a verdict.

A bounded vision sub-stage runs before `apply_checks` when the toggle is on and a `vision_need` exists. It stores an `image_transcription` span with its tier and image hash; when vision is off, the claim gets `vision_disabled`. `apply_checks` updates the data and code section and can change a verdict only when the result cites a span and a `basis_code`; the change is logged and marks the confidence stale. `synthesize` then recomputes the recommendation decision deterministically; the reviewer's confidence percentage is preserved and capped at the maximum of the new level, and the cap is recorded in metadata.

### 6. Quarantine and capability boundary

Ingest is four phases; the store is written only in phase 4.

1. `ingest_files`: file-level allowlist from the manifest `material_type`, filename, and first-page headings. `material_type` governs file inclusion only; page-level rules always run on every parsed page and may quarantine a page or span within a listed file.
2. `parse_memory`: parse allowed files into `ParsedDocument`; no `files` or `spans` rows are written.
3. `classify_pages`: scan each page's header region; build the `visible_manifest` (files, pages, spans, hashes), the `quarantine_manifest` (label, reason, redacted header, hash), and the `resource_scope`. Ambiguous pages go to `held`.
4. `persist_visible`: write only visible spans to the store; the quarantine record stores the hash and redacted header, never the body.

Deny-overrides: the visible manifest is the intersection of deterministic rules and the classifier output; the classifier may narrow, never widen. A manifest `Article PDF` (for example, the corrected 05 article) is not quarantined by a "Corrected" header; only a page or section that is actually a separate correction is excluded. The reviewer gets `list_visible` and `read_visible(span_id)` as read-only tools; it never receives a filesystem path and cannot open the quarantine store. The inspector gets `read_data_slice`, `fetch_resource`, and `run_code`. The README is metadata, not evidence; its prose stays out of the retrieval index. The canary covers a separate correction file and an embedded correction page, and asserts that neither body appears in any prompt, store, log, or dossier.

### 7. Provider gateway

One `LLMClient` protocol over two wire formats selected per provider by `api_format`. `openai` (the default) uses the `openai` SDK with a configurable `base_url`; `anthropic` uses the existing `httpx` dependency against `{base_url}/messages` with `x-api-key` and `anthropic-version: 2023-06-01`. The `base_url` includes the version segment (`https://api.anthropic.com/v1`), and no new dependency is added. A provider is an endpoint plus a key reference; a role is a provider plus an optional model override. The registry holds `providers[]` (`id`, `base_url`, `api_key_env`, `api_format`, `tier`, capabilities) and `roles{}` (`provider_id`, `model`). The v1 roles are `classifier`, `extractor`, `reviewer`, `inspector`, `summarizer`, and `vision`; `writer` and `resource_describer` are removed because v1 does not call them. Precedence is CLI override, then role, then default provider, then environment. Keys come from environment variables, as rule 5d requires; the OS keychain is an optional desktop convenience, never the judge path.

The gateway owns the token bucket for RPM, TPM, and RPD, retries with jitter and `Retry-After`, a hard retry cap, the response cache, the cost ledger, and the normalized `LLMCall` record. Each provider declares `api_format`, `supports_vision`, `supports_json`, `supports_json_schema`, `supports_tools`, and `max_context`; `doctor` and `review` validate them at preflight. `pricing.json` includes input, cached, output, reasoning, and image prices. The gateway also normalizes the optional reasoning text (`reasoning_content` first, `reasoning` second), caps it, and keeps it in the response cache; it does not enter `LLMCall` or the prompt hash.

`api_format` selects only the network transport. Prompt hashing, quarantine checks, cache lookup, limiter, retry cap, cost lookup, and the one-record-per-attempt rule stay shared; both transports normalize text, JSON, usage, finish reason, provider model version, and latency into the same `LLMCall`. On the anthropic format, structured roles require `supports_json = true` and the prompt embeds the schema because the Messages API has no `response_format`; tools and strict `json_schema` are not implemented, so `supports_tools = true` or `supports_json_schema = true` fails capability validation. Vision is supported as a base64 image content block followed by the text block; the image bytes never enter the cache, a log, or a call record. A model without a verified `pricing.json` row leaves the cost fields `None` (unavailable), never zero.

### 8. Linter

The linter validates the final `DossierRecord` after `synthesize` and the `CollectionSummaryRecord` after `summarize`, not rendered prose. `ReviewRecord` is an intermediate. Rules:

* Schema and required sections.
* Every locator resolves to a stored span; the span hash matches. `section_span` is produced by the parser's heading map.
* Every placeholder resolves (`span`, `derived`); a `derived` value is recomputed by the renderer and matches the record; no numeric literal appears in model-authored prose outside a placeholder.
* One of the three verdicts; `Verified` and `Contradicted` have at least one evidence reference and a `basis_code`; `Cannot be assessed` has a reason code. `Contradicted` has a conflicting evidence ref with a resolvable span; a `Contradicted` without a conflict fails. The verdict and reason code are compatible: a `Verified` with `no_evidence` or a `Cannot be assessed` with `evidence_supports` fails.
* The `basis_code` is compatible with the claim type and the evidence tier from the generated Review Policy matrix. A causal `Verified` on `paper_table` or `transcription` fails; a prevalence `Verified` on `paper_table` or `transcription` fails; a novelty `Verified` fails; a `Verified` whose only evidence is a `vision_transcription` fails; a `type_override_reason` is required when the review call lowers a claim's standard.
* The recommendation carries `confidence_percent` in a v2 dossier, `confidence == confidence_level(confidence_percent)`, and a non-empty rationale. The linter does not compare the percentage with the deterministic recommendation rubric; `check_recommendation` validates the decision separately. Per-claim `evidence_confidence` matches the tier mapping. `is_main` and `is_central` come from the claim record.
* No citation intersects the quarantine manifest.
* Summary is 150 words or fewer after placeholder expansion.
* Reporting gaps and questions have a resolvable `basis_refs` or are marked inference with a reason; the recommendation has `basis_refs`.
* The collection summary cites at least one locator per paper for every cross-paper assertion, or is marked as inference.

The only automatic repair is deterministic: re-materialize placeholders and normalize whitespace. A missing section, an invalid verdict, a failed matrix, or a missing basis is not repaired; the linter writes `validation.json` and exits 4 for that dossier. The run publishes the lint-clean dossiers, marks the failed one as a `failed` system record, and keeps the index and run log.

### 9. Storage and atomic output

Data root: `AIVONY_DATA_ROOT`, default `~/.aivony`. Output root: `AIVONY_OUT`, default `~/.aivony/out`. Input may live anywhere, including the git-ignored `.ai/data/`; the data root and output are refused inside the git root unless `--allow-in-repo` is passed, and the exception is logged. A rendered quote is at most 25 words. The manifest is resolved from `--manifest`, `AIVONY_MANIFEST`, or `<folder>/sources.csv`, in that order.

```text
~/.aivony/
  config.toml
  cache/<sha256>.json
  runs/<run_id>/
    run.sqlite
    artifacts/
  out/<run_id>/
    index.md
    collection_summary.md
    run_log.json
    <paper_id>/dossier.md
    <paper_id>/dossier.json
```

SQLite is the single source of truth; `run_log.json` is generated at the end. Tables: `runs`, `papers` (with `status` including `too_long` and `failed`), `files`, `spans`, `parse_quality`, `claims`, `claim_decisions` (populated by the review call's `evidence_candidates`), `verdicts`, `derived_values`, `check_results`, `model_calls`, `executions`, `fetches`, `resources`, `quarantine`, `events`. WAL mode, a single writer, `PRAGMA user_version` migrations, append-only events. Each lint-clean dossier is published independently; a failed one is written as a `failed` system record. On Windows, publish to a unique run directory or a pointer file. A lockfile prevents concurrent writers. `--resume` replays the run and hits the response cache; per-stage checkpoints are not a separate store.

### 10. CLI

```text
aivony doctor [--no-probe]
aivony plan <folder> [--manifest <path>] [--json]
aivony review <folder> --out <run-dir> [--manifest <path>] [--resume <run>]
              [--name <label>] [--allow-exec|--no-exec] [--vision|--no-vision]
              [--provider role=id] [--allow-in-repo]
              [--on-too-long ask|stop|summarize] [--max-requests N] [--budget-usd X] [--json]
aivony inspect --run <id> [--claim C3] [--failure] [--json]
aivony release-held --run <id> --span <id>
aivony validate <run-dir>
aivony render <run-id>
aivony ui [--mode auto|browser|native] [--port 0] [--no-open]
```

Exit codes: 0 complete, 2 configuration or key error, 3 partial run, 4 validation failure. `--json` writes machine-readable output to stdout; progress goes to stderr. `--out` is the run directory; `AIVONY_OUT` is the parent root. `--name` stores a trimmed human label of at most 80 characters; an empty value means no name, and the run ID, output directory, and resume lookup never change. The default text output prints each paper's duration and a final `run time:` line, and `--json` adds `name` plus per-paper and top-level `elapsed_ms`; an unavailable value is `unavailable` or `null`, never zero. `doctor` makes one capability check unless `--no-probe` is passed; `plan` makes no model calls. `plan` and `doctor` compare the estimated calls and tokens with the provider's remaining RPD/TPM and warn or fail before spend. `--on-too-long` defaults to `ask` on a TTY and `stop` otherwise. Any failed paper forces exit 3; exit 0 means every paper produced a dossier and every dossier passed lint. `inspect --failure` exports the failure view; there is no separate `failure-report` command. `release-held` re-parses the source and re-reviews the affected paper; it still refuses prohibited labels. The static HTML render is a future improvement, not a v1 command.

### 11. UI

NiceGUI with a native window through pywebview and a browser fallback. The UI is M4, after the five-paper run and before the final documentation pass. Screens: runs, new run (folder path, role and provider assignment, vision and execution toggles, budget), progress, dossier viewer, index, run log, excluded files, settings. The UI calls `ReviewService`; it does not read the SQLite store or import the pipeline. If WebView2 or WebKit is missing, `--mode browser` serves on localhost and prints the URL. If the schedule slips, a single read-only page over `index.md` and a dossier is the fallback. The UI is not required for any CLI capability. The new-run form accepts an optional `Run name`; the run page shows `name (run_id)` when present, the total duration, and each paper's duration, and the history card shows the name (or the ID) plus a duration when it can be derived from the run log, otherwise `unavailable`.

A run in progress can be stopped from the run page with **Stop run**. Cancellation is cooperative: `ReviewService.start` checks an optional `CancelToken` before each paper and before each model call, so an in-flight call may finish and no new call starts. A stopped run is a partial run: the dossiers already published stay, every unprocessed paper is `not_reviewed`, the index and collection summary are published from what exists, `stop_reason` is `stopped_by_user`, and the exit code is 3. The UI never kills the worker thread.

Optional model reasoning is read from `.reasoning/papers/<paper_id>.json` and `.reasoning/collection.json` in the published run directory and shown in a collapsed **Model reasoning (not evidence)** panel on the dossier page and a **Collection summary reasoning** panel on the run page. While `start()` is still running, the run page shows a **Live model reasoning (not evidence)** panel with the latest completed calls (paper or collection, role, model, reasoning tokens, and escaped text), refreshed at the polling rate; it is not token-by-token streaming, because the service emits one event per completed model call. The page frame is built once and each poll appends only new events to a bounded scroll area, so the page and the user's scroll position are not reset. Long reasoning, code, error text, and paths wrap inside the viewport (`white-space: pre-wrap`, `overflow-wrap: anywhere`, `max-width: 100%`) through the `.aivony-wrap` rule; Markdown tables keep their own horizontal scroll (`aivony-scroll`) and do not widen the page. The live panel is ephemeral and is replaced by the final dossier and collection panels when the run finishes; the published `.reasoning/` artifacts remain the source of truth. The hidden `.reasoning/papers` directory keeps a paper named `reasoning` or `collection` from colliding with the artifacts. It is narration, not evidence: it does not enter the dossier, the JSON, the run log, validation, verdicts, confidence, or the recommendation. Runs without the artifact show “not available”.

The run page shows a **Ver resultados de ejecución** button on each paper, and the dossier page shows the same action on the **Data and code check** card. It opens a read-only modal titled `Resultados de ejecución — <paper_id>` over the paper's bounded `<paper_id>/executions.json`: entries are collapsed to the executed file name and result (`succeeded`/`failed`, exit code or failure class, duration), with the command as the name when no path was recorded, and expanding one shows the executed source first, escaped and syntax-highlighted for `.py`/`.r`, then `Output (up to 20 lines)` when output was recorded. The dialog never re-runs code, writes a file, or edits the dossier; a missing, malformed, or empty artifact produces an explicit note, and an empty list is not a pass or a failure. Runs that predate the artifact still load and show it as not available.

### 12. Security and privacy

Execution is off by default. Consent is asked once per collection, after inventory and before spend, and recorded in the run manifest. The agent has a closed tool set, not a shell. Subprocesses run in a temporary directory with a timeout, a size cap, and an environment allowlist with no API keys. The Docker tier uses `--network=none`; the process tier has network available and is disclosed as not a security boundary. Vision is a per-run toggle; images are sent only when needed. Paper text is delimited as data in prompts; instruction-like spans are flagged and never followed; the reviewer's only tools are visible-manifest reads; the renderer receives structured records. The provider data policy is shown for all data sent (paper text, data slices, images). Logs redact keys and full paper text; only short quotes and locators are kept.

### 13. Failure handling and resume

A failed paper produces a `failed` dossier with `DossierRecord.status=failed` and a reason; the linter validates it as a system-failure record with no verdicts. A failure of a claim-scoped call marks that claim `model_unavailable`; a failure of the review or extraction call marks the paper `failed`. A paper too long for the context prompts the user (or reads `--on-too-long`); `stop` marks it `too_long` and exits 3, `too_long_summary` records `sections_not_assessed` and caps the recommendation confidence percentage at 69 (`medium`). A quota stop replays from the cache and prints the resume command. Partial runs exit 3 and list unreviewed papers in the index. A user-requested stop is a partial run with `stop_reason=stopped_by_user` and exit 3; it is not a paper failure. The run log distinguishes "execution not enabled" from "could not be run".

### 14. Observability

SQLite is the single source of truth; `run_log.json` is generated at the end. `claim_decisions` stores the review call's evidence candidates, rank, selected flag, and reject reason. `model_calls` stores one row per attempt, including failures. `parse_quality` stores per-page characters, tables, figures with and without captions, and skipped pages. `executions` and `fetches` store isolation tier, exit code, hashes, and failure class. `<paper_id>/executions.json` is the bounded projection the UI reads without writing: at most 100 entries; 20 output lines and 4,000 output characters per entry; and 20,000 code characters per entry, with per-entry and top-level truncation flags; it is published atomically beside the dossier only when the paper recorded executions, its path is exposed as `PaperResult.dossier_paths["executions"]` only when the file exists, and the history reader discovers it for historical runs without SQLite. It is additive and not part of the policy path: dossier content, verdicts, confidence, recommendation, policy, store schema, run log, and exit codes do not change, and runs without it remain loadable with an explicit not-available state. `aivony inspect --failure` reads these tables. Cost uses `pricing.json` keyed by provider, model, tier, and date; free-tier and paid-equivalent costs are reported separately.

`RunManifest.name` and `RunLog.name` are optional labels; the run ID remains the directory name, the SQLite primary key, and the only lookup key. The CLI and UI derive per-paper and total elapsed time from the persisted ISO-8601 `started_at`/`ended_at` timestamps; `--json` exposes `elapsed_ms` per paper and at the top level, and the index keeps its `Time` column. A missing or unparseable timestamp yields `None`, rendered `unavailable` and emitted `null`, never zero.

### 15. Testing

Unit tests cover locator encoding, linter rules, word counting after expansion, number normalization, placeholder substitution, the generated claim-type/evidence/basis matrix, type overrides, the recommendation percentage/level consistency and per-claim tier mapping, prevalence on a transcription, derived values, check-driven evidence refs, and deny-overrides. A contract-consistency test compares `policy.py`, the locator enum, the domain model, the linter, the role registry, and provider capabilities. Integration tests run the synthetic fixture through a mock LLM and assert a lint-clean dossier, the canary result (separate, embedded, and visible-article instruction), the resume path, CSV/.xls/.xlsx/.rda/.Rd reading, and that a per-paper lint failure still publishes the other dossiers. A quota-fit test asserts the `plan` estimate against a low-RPD provider. Contract tests run the OpenAI adapter against a local stub and the Anthropic adapter through `httpx.MockTransport`; both must normalize into the same call record. CI runs 3.12 and 3.14, a Windows 3.12 smoke job, and an offline test suite. A one-page manual quality rubric covers summary, claim selection, evidence relevance, data/code check, gaps, questions, and recommendation; it is scored on paper 01 before M2.

### 16. Performance and cost caps

The measured corpus is about 64k tokens of text; one paper ranges from 28k to 107k characters. Caps: 12 claims per paper, 3 vision calls per paper, 4 reviewer tool calls per paper, 12 tool calls per paper, 2 data checks per paper. Budgets: `--max-requests`, `--budget-usd`, 8 minutes per paper, 60 minutes per collection; `plan` derives the collection deadline from the estimate. The gateway stops starting new work at the deadline and writes what exists. The worst case per paper is 1 extraction + 1 type + 1 review + 4 reviewer tool calls + 1 classifier + 3 vision + 12 inspector calls, plus 1 collection summary for the run; `plan` reports the estimate. Expected final run: 20-50 calls in the common case, 0.3-1.0M input tokens, 10-45 minutes.

### 17. Repository layout

```text
pyproject.toml
README.md
LICENSE
CREDITS.md
src/aivony/
  policy.py
  types/
  parse/        (pdf, tables, spreadsheets, code, images, document)
  classify/     (rules, classifier, pages, manifests)
  review/       (extract, claim_type, prompt, schema, reviewer)
  inspect/      (tools, sandbox, checks, inspector, apply, synthesize)
  resolve/
  validate/
  render/
  store/
  llm/
  service/
  cli/
  ui/
tests/
examples/mini_paper/
examples/expected_out/
scripts/
.github/workflows/ci.yml
```

The package split is logical. If the schedule is tight, `review` and `inspect` collapse into `pipeline`, and `resolve` stays optional. `docs/competition/` is the source of truth; `.ai/data/` is the local, git-ignored starter collection.

## Alternatives Considered

The author rejected these alternatives for the reasons below; the decision record is `.ai/concepts_brief.md`.

### Alternative A: Eleven-stage agent pipeline

* **Pros**: Granular control per stage, per-stage retries, a specialized prompt for each step, and an audit record for every handoff.
* **Cons**: Eleven handoffs, 60-100 model calls per collection, serialization between stages, reconciliation, more code, and more quota. The measured corpus is about 64k tokens for all five papers, so the context does not require the split.
* **Reason for Rejection**: The hybrid performs the same checks with one review call per paper, one inspector loop, and a linter. Fewer calls and fewer failure modes.

### Alternative B: Deliverable-per-agent swarm

* **Pros**: Each deliverable gets a specialized agent and a model tuned for it; work can run in parallel.
* **Cons**: It fragments the dossier, duplicates context, requires reconciliation, and multiplies calls. The summary, the claims, and the evidence check all depend on the same evidence.
* **Reason for Rejection**: One review call per paper plus the renderer keeps the dossier coherent. Per-role model assignment is still supported through the provider registry.

### Alternative C: Public web application

* **Pros**: No install for the judge, accessible from anywhere, easy to demo.
* **Cons**: Executing third-party code on a public server is remote code execution as a service. It needs hosting, authentication, rate limits, and a data-handling policy, and the competition data leaves the machine. The UI is not what judges score.
* **Reason for Rejection**: Local-first desktop and CLI.

### Alternative D: Electron, Tauri, PySide6, Streamlit, Gradio, or a packaged .exe

* **Pros**: Native look, a single binary, or a familiar UI framework.
* **Cons**: Two toolchains, packaging, signing, cross-compilation, slower UI iteration, and job-control friction. A Windows .exe must be built on Windows or CI. The rules ask for a repository, not an installer.
* **Reason for Rejection**: NiceGUI with an optional pywebview window, installed with `pip`, no .exe.

### Alternative E: Browser-only UI or CLI plus static HTML

* **Pros**: Fewer dependencies, headless by default, simpler than a native window.
* **Cons**: It is not the requested desktop surface, the demo is weaker, and the UI is part of the product the author wants to show.
* **Reason for Rejection**: The native window is the default; the browser is the fallback when WebView2 or WebKit is missing.

### Alternative F: Recursive citation chasing

* **Pros**: More context and a chance to find data behind cited work.
* **Cons**: Rule 5b risk, because a cited paper can be a commentary or a re-analysis. It multiplies downloads and calls, and it does not solve unauthorized browsing.
* **Reason for Rejection**: The allowlisted resolver follows explicit identifiers, depth one, and never fetches cited papers.

### Alternative G: Fixed README-plus-methods resolver scope

* **Pros**: Deterministic, avoids bibliography noise, and is cheap to implement.
* **Cons**: The classifier may know better which resources are relevant to a claim, and the author wants the classifier to make the scope decision.
* **Reason for Rejection**: The classifier emits an in-scope and excluded resource manifest; the resolver resolves every in-scope dataset, code, or record under the allowlist. Deny-overrides still blocks prohibited types.

### Alternative H: Domain rubric or reference dossier

* **Pros**: Comparable scoring across papers, easier calibration, and a clear test target.
* **Cons**: A domain rubric does not generalize across fields. It encodes assumptions about cancer, genetics, or neuroscience that will misfire elsewhere.
* **Reason for Rejection**: The domain-agnostic inference contract maps claim type to evidence type, and the linter checks form and traceability. Neither encodes field knowledge.

### Alternative I: Descriptive/inferential split as a verdict rule

* **Pros**: A clear evidence standard for each claim type.
* **Cons**: The three verdicts compare a claim with the evidence, not with the claim's type. A fourth category would violate the rules' vocabulary.
* **Reason for Rejection**: As a verdict rule, the split is rejected. The split survives as an evidence requirement: it tells the pipeline what kind of evidence to look for.

### Alternative J: Deterministic or capped confidence

* **Pros**: Comparable across papers, auditable, and easy to test.
* **Cons**: A deterministic function can hide context the model sees, and a cap can turn a nuanced judgement into a mechanical number.
* **Reason for Rejection**: The reviewer chooses the recommendation percentage against a versioned rubric; code derives the level, and the percentage is capped whenever a policy pass recalculates the recommendation (a main value change, a new gap, a check result, or `too_long`). Per-claim confidence stays tier-derived. The rationale and the evidence tier are stored for audit.

### Alternative K: Always-on or never-on figure analysis

* **Pros**: A simple policy with no per-run state.
* **Cons**: Always-on pays for figures whose captions already contain the number; never-on leaves figure-dependent claims unassessed.
* **Reason for Rejection**: Vision is a per-run toggle, default off, and demand-driven when enabled.

### Alternative L: AGPL parsing stack

* **Pros**: PyMuPDF has mature table extraction; pyreadr is a known reader for `.rda`.
* **Cons**: AGPL forces the repository license and limits reuse. The permissive stack covers the same files.
* **Reason for Rejection**: `pypdfium2` + `pdfplumber` + `rdata` + `xlrd`. PyMuPDF is not a v1 dependency; a table-extraction failure is reported.

### Alternative M: Python 3.14 only or Python 3.12 only

* **Pros**: A single-version matrix and fewer wheel combinations.
* **Cons**: A 3.14-only package fails on a judge's 3.12 install; a 3.12-only package ignores the author's preference and the newer runtime.
* **Reason for Rejection**: Support 3.12-3.14, develop on 3.14, and test the judge path on a clean 3.12 install.

### Alternative N: Framework-heavy stack (LangChain, LangGraph, embeddings, vector database)

* **Pros**: Prebuilt abstractions for agents, retrieval, and orchestration.
* **Cons**: Dependency weight, hidden prompts, harder debugging, and a vector database that the 64k-token corpus does not need. The design can use the OpenAI-compatible SDK and SQLite directly.
* **Reason for Rejection**: Standard library, a small provider gateway, SQLite, and no embeddings in v1. A retriever is added only if a paper exceeds the context threshold.

### Alternative O: Zoom-out minimal scope

* **Pros**: The fastest path to five dossiers: parse, one call per paper, lint, summary. It removes the UI, the resolver, the agentic tools, and cross-platform work.
* **Cons**: It cuts the product surface the author wants and removes the data/code inspection that distinguishes a review from a summary.
* **Reason for Rejection**: The features stay, the schedule risk is accepted, and the minimal scope is kept only as a contingency if the pipeline is not producing dossiers by hour 18.

## Risks & Mitigations

| Risk | Impact | Likelihood | Mitigation | Gate |
| --- | --- | --- | --- | --- |
| Schedule overrun | Graded documents or video late | High | Vertical slice first; cut order vision → native window → resolver → UI manual review; freeze at T-8h | M1/M2 |
| Free-tier quota exhaustion | Partial run | Medium | `plan`/`doctor` quota check; response cache; `--resume`; paid development key | M0/M2 |
| One invalid dossier blocks publication | Missing dossier | Medium | Per-paper publication; failed system record; deterministic repair | M1 |
| Competition-data leak | Rule 4e violation | Low | `.ai/data/` ignored; data/output refused in the repo; pre-commit hash check; 25-word quote cap | M0 |
| Network-off overclaim | Security misrepresentation | Medium | Docker `--network=none`; process tier disclosed as best-effort | M3 |
| Prompt injection from visible text | Steered verdicts | Medium | Data delimiters; instruction-like flag; visible-article canary; relevance check | M1/M3 |
| `independent_data` unreachable | Tier unused | Medium | Resolver path plus `CheckResult` evidence ref, or remove the tier | M3 |
| Provider lacks tool support | Reviewer or inspector fails | Medium | `supports_tools` probe per role; deterministic-check fallback | M0 |
| Manifest path wrong | Hygiene or classifier fails | High | `--manifest`, `AIVONY_MANIFEST`, auto-discovery; `.ai/data` input; tests | M0 |

## Non-Functional Requirements

* **Security and privacy**: Execution is off by default and gated by a closed tool set. API keys come from environment variables and never enter the config, database, logs, or dossiers; the keychain is an optional desktop convenience. Competition data stays outside the tracked repository (`.ai/data/` is ignored); a rendered quote is at most 25 words; the public artifacts contain short quotes and locators only. The classifier sees only headers; the reviewer sees only visible spans. The Docker tier uses `--network=none`; the process tier has network available and is disclosed as not a security boundary. Paper text is data; instruction-like spans are flagged and never followed.
* **Performance and cost**: The measured corpus is about 64k tokens. The common case is 20-50 calls per collection; the worst case is reported by `plan` (1 extraction + 1 type + 1 review + 4 reviewer tool calls + 1 classifier + 3 vision + 12 inspector calls per paper, plus one summary). Caps: 8 minutes per paper, 60 minutes per collection, 0.3-1.0M input tokens. `plan` and `doctor` check the estimate against the provider's remaining RPD/TPM. The gateway stops starting new work at the deadline and reports both free-tier and paid-equivalent costs.
* **Rollout and rollback**: The app is local and keeps no server state between runs; the local SQLite store and the response cache persist. Each lint-clean dossier is published independently; a failed dossier is written as a system record. On Windows, publish to a unique run directory or a pointer file. `--resume` replays the run and hits the response cache. The run manifest stores the config hash and the resolved providers; configuration edits are not a separate event stream.

## Additional Resources

* `AGENTS.md` (project context and artifact directory).
* `.ai/concepts_brief.md` (the brainstorm brief).
* `docs/competition/overview.md`, `rules.md`, `data.md`, `deliverables.md` (the source of truth).
* `.ai/data/README.md` and `.ai/data/sources.csv` (the local, git-ignored starter collection manifest; not part of the public design).
* `openspec/config.yaml` (project spec workflow; the design is not an OpenSpec change in this step).

## Future Improvements

* **Long-paper retrieval**: add BM25 or embeddings only when a paper exceeds the context threshold.
* **Richer execution templates**: add more vetted checks for common statistical analyses without allowing free-form generated code.
* **Provider-native prompt caching**: use it as an additional cost optimization when the endpoint supports it.
* **Local model support**: the OpenAI-compatible gateway already allows a local endpoint; a tested preset would make it easier for judges.
* **Multi-language papers**: add language detection and a translation policy for non-English papers.

## Implementation Contract

This section is the zero-decision appendix. The plan entries assign files and milestones; this contract defines the data, APIs, and algorithms they implement. If an entry and this contract disagree, this contract wins.

### Database

SQLite, one file per run at `<data_root>/runs/<run_id>/run.sqlite`, WAL, `PRAGMA user_version`.

```sql
CREATE TABLE runs (
  run_id TEXT PRIMARY KEY, schema_version TEXT NOT NULL, pipeline_version TEXT NOT NULL,
  policy_version TEXT NOT NULL, prompt_version TEXT NOT NULL, git_commit TEXT NOT NULL,
  config_hash TEXT NOT NULL, manifest_path TEXT, execution_consent TEXT NOT NULL,
  vision_enabled INTEGER NOT NULL, allow_in_repo INTEGER NOT NULL, too_long_policy TEXT NOT NULL,
  budget_json TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, status TEXT NOT NULL
);
CREATE TABLE papers (
  run_id TEXT, paper_id TEXT, title TEXT, status TEXT, failure_reason TEXT,
  sections_not_assessed_json TEXT, started_at TEXT, ended_at TEXT, cost_usd REAL,
  validation_status TEXT, PRIMARY KEY (run_id, paper_id)
);
CREATE TABLE files (
  run_id TEXT, paper_id TEXT, path TEXT, sha256 TEXT, material_type TEXT,
  label TEXT, tier TEXT, visible INTEGER NOT NULL,
  PRIMARY KEY (run_id, paper_id, path)
);
CREATE TABLE spans (
  run_id TEXT, paper_id TEXT, span_id TEXT PRIMARY KEY, file TEXT, kind TEXT,
  page INTEGER, char_start INTEGER, char_end INTEGER, bbox_json TEXT, text TEXT,
  text_hash TEXT, section TEXT, table_id TEXT, figure_id TEXT, sheet TEXT,
  row INTEGER, col INTEGER, line_start INTEGER, line_end INTEGER, visible INTEGER NOT NULL
);
CREATE TABLE parse_quality (
  run_id TEXT, paper_id TEXT, page INTEGER, chars INTEGER, tables INTEGER, figures INTEGER,
  figures_with_caption INTEGER, skipped_reason TEXT, PRIMARY KEY (run_id, paper_id, page)
);
CREATE TABLE claims (
  run_id TEXT, paper_id TEXT, claim_id TEXT, text TEXT, claim_type TEXT,
  claim_type_source TEXT, type_dispute_json TEXT, is_main INTEGER, is_central INTEGER,
  status TEXT, quantitative_json TEXT, locator_json TEXT,
  PRIMARY KEY (run_id, paper_id, claim_id)
);
CREATE TABLE claim_decisions (
  run_id TEXT, paper_id TEXT, claim_id TEXT, candidate_span_id TEXT, rank INTEGER,
  selected INTEGER, reject_reason TEXT, review_call_id TEXT, updated_by TEXT,
  PRIMARY KEY (run_id, paper_id, claim_id, candidate_span_id)
);
CREATE TABLE verdicts (
  run_id TEXT, paper_id TEXT, claim_id TEXT, value TEXT, reason_code TEXT, basis_code TEXT,
  basis_refs_json TEXT, evidence_confidence TEXT, evidence_confidence_rationale TEXT,
  evidence_refs_json TEXT, model_call_id TEXT,
  PRIMARY KEY (run_id, paper_id, claim_id)
);
CREATE TABLE derived_values (
  run_id TEXT, paper_id TEXT, derived_id TEXT PRIMARY KEY, operation TEXT,
  input_span_ids_json TEXT, unit TEXT, precision INTEGER, computed_output TEXT
);
CREATE TABLE check_results (
  run_id TEXT, paper_id TEXT, check_id TEXT PRIMARY KEY, claim_id TEXT, template_id TEXT,
  inputs_json TEXT, output TEXT, reported_value TEXT, locator_json TEXT, status TEXT,
  basis_code TEXT, tier TEXT, source_kind TEXT, evidence_ref_json TEXT
);
CREATE TABLE model_calls (
  call_id TEXT PRIMARY KEY, run_id TEXT, paper_id TEXT, role TEXT, provider_id TEXT,
  configured_model TEXT, provider_model_version TEXT, prompt_hash TEXT, prompt_tokens INTEGER,
  cached_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER, image_tokens INTEGER,
  finish_reason TEXT, error_class TEXT, latency_ms INTEGER, retry_count INTEGER,
  http_status INTEGER, cost_free_usd REAL, cost_paid_usd REAL, created_at TEXT
);
CREATE TABLE executions (execution_id TEXT PRIMARY KEY, run_id TEXT, paper_id TEXT, record_json TEXT);
CREATE TABLE fetches (fetch_id TEXT PRIMARY KEY, run_id TEXT, record_json TEXT);
CREATE TABLE resources (resource_id TEXT PRIMARY KEY, run_id TEXT, record_json TEXT);
CREATE TABLE quarantine (quarantine_id TEXT PRIMARY KEY, run_id TEXT, paper_id TEXT, record_json TEXT);
CREATE TABLE events (event_id TEXT PRIMARY KEY, run_id TEXT, seq INTEGER, kind TEXT, record_json TEXT);
```

Every JSON column has a named Pydantic model; the column list is the authority, the JSON shape is the model. `claim_decisions` is updated by `apply_checks` and `synthesize` with `updated_by`.

### Core signatures

```python
ingest_files(folder, manifest) -> FileManifest
parse_memory(files) -> ParsedDocument
classify_pages(parsed) -> PageManifests
persist_visible(parsed, manifests, store) -> None
extract_claims(parsed, spans, policy) -> list[Claim]
classify_types(claims, policy, llm) -> list[Claim]
review(paper, claims, policy, llm) -> ReviewRecord
resolve(paper, scope, policy) -> ResourceCatalog
vision(record, images, llm) -> list[ImageTranscription]
inspect(paper, claims, tools) -> list[CheckResult]
persist_check_span(check, store) -> EvidenceRef
apply_checks(record, checks, store) -> ReviewRecord
synthesize(record, checks, policy) -> DossierRecord
lint(dossier, summary, policy) -> ValidationReport
summarize(dossiers, manifest, llm) -> CollectionSummaryRecord
render(run, store) -> None
```

### Stage ownership

| Stage | Module | Input | Output | Model role |
| --- | --- | --- | --- | --- |
| `ingest_files` | `aivony.ingest` | folder + manifest | `FileManifest` | none |
| `parse_memory` | `aivony.parse.document` | `FileManifest` | `ParsedDocument` | none |
| `classify_pages` | `aivony.classify.pages` | `ParsedDocument` | `PageManifests` | classifier for ambiguous headers |
| `persist_visible` | `aivony.store.files` | `ParsedDocument` + manifests | stored spans | none |
| `extract_claims` | `aivony.review.extract` | `ParsedDocument` | `Claim[]` | extractor |
| `classify_types` | `aivony.review.claim_type` | `Claim[]` | `Claim[]` | classifier |
| `review` | `aivony.review.reviewer` | claims + visible spans | `ReviewRecord` | reviewer |
| `resolve` | `aivony.resolve` | resource scope | `ResourceCatalog` | none |
| `vision` | `aivony.inspect.vision` | `VisionNeed[]` | `ImageTranscription[]` | vision |
| `inspect` | `aivony.inspect` | claims + tools | `CheckResult[]` | inspector |
| `persist_check_span` | `aivony.inspect.apply` | check | `EvidenceRef` | none |
| `apply_checks` | `aivony.inspect.apply` | record + checks | `ReviewRecord` | none |
| `synthesize` | `aivony.inspect.synthesize` | record + checks | `DossierRecord` | none (deterministic; caps the recommendation percentage if a main verdict changes) |
| `lint` | `aivony.validate` | dossier + summary | `ValidationReport` | none |
| `summarize` | `aivony.review.summary` | dossiers + manifest | `CollectionSummaryRecord` | summarizer |
| `render` | `aivony.render` | records | artifacts | none |

### Claim extraction

- Claims come from the abstract and results. `Claim.text` is an exact substring of the visible span; a paraphrase is rejected.
- 5-12 claims per paper; `is_main` is true for 5-8; `is_central` is the first main claim in the abstract; at most one.
- `QuantitativeClaim` = `value`, `comparator`, `unit`, `numerator`, `denominator`, `reported_text`, `source_span`.
- Deterministic triggers classify the type; the `extractor` role handles the rest; the 12-claim cap is enforced before the type call.
- If no main claim is extracted, the paper is `failed` with `no_main_claims`.

### Check status and verdict changes

`CheckStatus` = `ok`, `not_run`, `execution_disabled`, `failed`, `no_template`.

- `ok` + matching value: supports the claim. `ok` + conflicting value: contradicts.
- `execution_disabled`, `not_run`, `failed`, `no_template`: if the claim depends on the check, `Cannot be assessed` with the status as reason; the recommendation confidence percentage is capped at 69 (`medium`) whenever a policy pass recalculates the recommendation (a main value change, a new gap, a check result, or `too_long`).
- A check changes a verdict only with a stored span, `tier`, `source_kind`, and `basis_code`; the change updates `claim_decisions.updated_by` and records the prior verdict in `events`.
- A vision transcription corroborates; it is never the sole support for `Verified`.

### Synthesis

Start from the review verdicts. Apply checks by `(claim_id, template_id)`; a `contradicts` check wins over a `Verified` review; a `Cannot be assessed` check downgrades only a claim that depends on it. Recompute per-claim `evidence_confidence` from the cited tiers and the recommendation decision from `policy.py`; preserve the reviewer's recommendation percentage and cap it at the maximum of the level implied by the new record (39/69/100), recording the cap in `metadata.synthesis`. A change only to a claim's confidence is recorded as `confidence_recomputed` and does not recompute the recommendation or regenerate the summary. If a main claim's verdict **value** changed, regenerate the summary and evidence prose from templates; mark any overtaken prose `superseded`. If zero main claims, the paper is `failed`.

### Failure and too-long records

`failure_record(dossier, reason) -> DossierRecord` returns `status=failed`, `failure_reason`, no verdicts, empty sections; the linter accepts it as a system record. A `too_long` dossier keeps `status=too_long`, `sections_not_assessed`, and a recommendation confidence percentage at most 69 (`medium`); the linter accepts the same branch. `review` exits 3 if any paper is `failed` or `too_long`; `validate` exits 4 for a lint failure.

### Run log

`out/<run_id>/run_log.json`, generated from SQLite at the end:

```json
{
  "schema_version": "2", "run_id": "...", "name": null, "policy_version": "...", "prompt_version": "...",
  "providers": [], "roles": {},
  "calls": [{"call_id": "", "role": "", "provider_id": "", "configured_model": "",
    "provider_model_version": "", "prompt_hash": "", "prompt_tokens": 0, "cached_tokens": 0,
    "output_tokens": 0, "reasoning_tokens": 0, "image_tokens": 0, "finish_reason": "",
    "error_class": "", "latency_ms": 0, "retry_count": 0, "cost_free_usd": 0.0,
    "cost_paid_usd": 0.0}],
  "papers": [{"paper_id": "", "title": "", "status": "", "started_at": "", "ended_at": "",
    "cost_usd": 0.0, "validation_status": ""}],
  "totals": {"calls": 0, "tokens": 0, "time_ms": 0, "cost_free_usd": 0.0, "cost_paid_usd": 0.0}
}
```

### Address model

`plan` and `review` take `<folder>`; `inspect`, `validate`, and `render` take `--run <id>` and read `run.sqlite`. `--out` is the run directory; `AIVONY_OUT` is the parent. Publish each dossier independently; on Windows write a pointer file, not a directory `os.replace`.

### Quality rubric

`docs/QUALITY_RUBRIC.md`: seven criteria (summary, claims, evidence, data/code, gaps, questions, recommendation), 1-5 each, threshold 4.0 average; the paper-01 score is stored in `docs/QUALITY_SCORE.md` and `RunManifest.metadata`.

## Detailed Implementation Plan

### Target Files to Create/Modify

#### 1. `pyproject.toml` (Create)

* **Type / Scope**: Build configuration.
* **Milestone**: M0.
* **Proposed Changes**: Project metadata, `requires-python = ">=3.12,<3.15"`, runtime dependencies (`pypdfium2`, `pdfplumber`, `openpyxl`, `xlrd`, `rdata`, `pydantic`, `typer`, `rich`, `httpx`, `openai`; `csv` and `tomllib` from the standard library), optional extras (`ui` for `nicegui` and `pywebview`; `dev` for `pytest`, `ruff`, `pyright`), the console entry point `aivony = aivony.cli.main:app`, and tool configuration for pytest, ruff, and pyright. The lockfile is generated from this file.

#### 2. `README.md` (Create)

* **Type / Scope**: Project document and judge quickstart.
* **Milestone**: M0 skeleton, M5 final.
* **Proposed Changes**: One-line pitch; 30-second demo link; three-command quickstart for PowerShell and bash; provider and environment variable table; data layout; output tree; measured time and cost per paper and per collection; troubleshooting table; limitations (provider support, R without `Rscript`, process-level isolation); links to the design document, the documented failure, the video, and the run details.

#### 3. `LICENSE` (Create)

* **Type / Scope**: Repository license.
* **Milestone**: M0.
* **Proposed Changes**: MIT license text, consistent with the permissive stack. If the author prefers Apache-2.0, replace the text and the `pyproject.toml` classifier together.

#### 4. `CREDITS.md` (Create)

* **Type / Scope**: License and attribution inventory.
* **Milestone**: M0.
* **Proposed Changes**: Each dependency, its license, and its role; the competition data credit; the model providers; the reused libraries and data. The file must satisfy the rules' credit requirement and state that PyMuPDF is not a v1 dependency.

#### 5. `.gitignore` (Modify)

* **Type / Scope**: Repository hygiene.
* **Milestone**: M0.
* **Proposed Changes**: Extend the existing file with `docs/competition/data/`, `runs/`, `out/`, `cache/`, `*.sqlite*`, `.env`, `*.pdf`, `*.xlsx`, `*.xls`, `*.rda`, `.aivony/`, and `.ai/`. Add `!examples/mini_paper/**/*.pdf` so the synthetic fixture is the only committed PDF. `.ai/data/` is covered by `.ai/`; keep the legacy `docs/competition/data/` path so it is rejected if it reappears.

#### 6. `.env.example` (Create)

* **Type / Scope**: Headless configuration example.
* **Milestone**: M0.
* **Proposed Changes**: Variable names and comments, never values: `AIVONY_CONFIG`, `AIVONY_DATA_ROOT`, `AIVONY_OUT`, `AIVONY_MANIFEST`, and one placeholder per provider (`AIVONY_<PROVIDER>_KEY`). Keys come from environment variables; the keychain is an optional desktop convenience, never the judge path.

#### 7. `config.example.toml` (Create)

* **Type / Scope**: Provider and role configuration example.
* **Milestone**: M0.
* **Proposed Changes**: A `providers` array with two examples (one free-tier, one paid), each with an endpoint, an `api_key_env`, a tier, and capabilities (`supports_vision`, `supports_json`, `supports_tools`, `max_context`, `max_output_tokens`); a `default_provider`; a `roles` map for the six v1 roles (`classifier`, `extractor`, `reviewer`, `inspector`, `summarizer`, `vision`), each mapping a provider to an optional model override; per-provider RPM/TPM/RPD limits; the config path and search order; the manifest path or `AIVONY_MANIFEST`; the caps (claims per paper, vision calls, tool calls, data checks); the vision toggle; the execution policy; and the data and output roots. `.env` is loaded only if the `env` extra is installed; otherwise the user exports the variables. No secrets.

#### 8. `pricing.json` (Create)

* **Type / Scope**: Cost ledger input.
* **Milestone**: M0.
* **Proposed Changes**: Entries keyed by provider, model, tier (free or paid), and effective date; input, cached, output, reasoning, and image prices per million tokens; a `source_url` and a `retrieved_at` field. The gateway reads this file and never hardcodes prices.

#### 9. `schemas/dossier.schema.json` (Create)

* **Type / Scope**: Versioned JSON schema for the graded artifact.
* **Milestone**: M0.
* **Proposed Changes**: Generated from the Pydantic models and committed. It covers the seven dossier sections, the locator union, the verdict enum, the reason codes, the evidence tiers, the recommendation percentage, its derived level, and its rationale, the recommendation enum, and the collection summary record. A test regenerates it and fails on drift.

#### 10. `.github/workflows/ci.yml` (Create)

* **Type / Scope**: Continuous integration.
* **Milestone**: M0.
* **Proposed Changes**: Matrix on Ubuntu with Python 3.12 and 3.14; one Windows 3.12 smoke job; install with `pip install --only-binary=:all:` where possible; run ruff, pyright, pytest, the schema drift check, the repository hygiene check, and an offline end-to-end test with the mock LLM. No network and no API key in CI.

#### 11. `scripts/check_repo_hygiene.py` (Create)

* **Type / Scope**: Pre-commit and CI guard.
* **Milestone**: M0.
* **Proposed Changes**: Reject tracked PDFs, workbooks, `.rda`, and files over 1 MB unless the path is under `examples/mini_paper/`; reject `.ai/data/` and the legacy `docs/competition/data/` if they are ever tracked; resolve the manifest from `--manifest`, `AIVONY_MANIFEST`, or `.ai/data/sources.csv`; compare hashes locally when the manifest is present and warn when it is absent; in CI, use a committed hash-only list generated from the manifest or skip the comparison. Print the offending path and the remediation.

#### 12. `scripts/make_fixture.py` (Create)

* **Type / Scope**: Reproducible synthetic fixture generator.
* **Milestone**: M1.
* **Proposed Changes**: Generate the single two-page synthetic paper (title, abstract, table, figure caption, separate correction file, embedded correction page, visible-article instruction), a small CSV, and a Python analysis script under `examples/mini_paper/`. Expected outputs are generated at M2 under `examples/expected_out/`. Tests point at this fixture; there is no second input copy under `tests/fixtures/`.

#### 13. `src/aivony/types/enums.py` (Create)

* **Type / Scope**: Shared enums.
* **Milestone**: M0.
* **Proposed Changes**: `VerdictValue` (`Verified`, `Contradicted`, `Cannot be assessed`), `VerdictReason`, `BasisCode`, `ClaimStatus` (`ok`, `pipeline_error`, `model_unavailable`, `too_long`, `failed`), `EvidenceTier`, `ClaimType`, `ExecutionStatus`, `IsolationTier`, `ResourceType`, `ResourceAccess`, and `Role` (six). `PaperStatus` and `RunStatus` live in `run.py`, not here. No behavior; the enums are the contract.

#### 14. `src/aivony/types/locators.py` (Create)

* **Type / Scope**: Locator union and encoding.
* **Milestone**: M0.
* **Proposed Changes**: Frozen models for `PageSpan`, `SectionSpan`, `TableCell`, `FigureCaption`, `FileLine`, and `ImageTranscription`; a discriminated union `Locator`; JSON encode/decode; a validation function that rejects missing fields; a stable string form for logs and a human-readable form for Markdown. The page number convention is the PDF page, with the printed page stored when the parser can infer it.

#### 15. `src/aivony/types/claims.py` (Create)

* **Type / Scope**: Claim and evidence models.
* **Milestone**: M0.
* **Proposed Changes**: `Claim` (with `claim_type_source`, `type_dispute`, and `status`), `TypeDispute` (claim ID, original type, proposed type, reason, re-run result), `EvidenceCandidate` (span, rank, reject reason), `EvidenceRef`, `VerdictRecord` (value, reason code, `basis_code`, `basis_refs`, `evidence_confidence`, rationale, evidence references), `DerivedValue` (operation, input span IDs, unit, precision; output computed by the renderer), `VisionNeed`, `CheckResult`, `DataCodeCheck`, `ReportingGap` (`id`, `gap_type`, text, `basis_refs`, `inference`, `inference_reason`), `Question` (text, `basis_refs`, `inference`, `inference_reason`), and `Recommendation` (decision, confidence, `confidence_percent`, rationale, `basis_refs`).

#### 16. `src/aivony/types/dossier.py` (Create)

* **Type / Scope**: Dossier and collection summary records.
* **Milestone**: M0.
* **Proposed Changes**: `DossierRecord` with the seven required sections, `status`, `failure_reason`, `sections_not_assessed`, excluded files, and metadata; `CollectionSummaryRecord` with conflicts, shared data, further evidence, and a per-assertion `inference` flag and `inference_reason`; `ValidationReport`; `schema_version` constants. `ReportingGap`, `Question`, and `Recommendation` are the structured types from `claims.py`. The Markdown renderer and the linter consume these types only.

#### 17. `src/aivony/types/run.py` (Create)

* **Type / Scope**: Run and configuration models.
* **Milestone**: M0.
* **Proposed Changes**: `RunManifest` (run ID, optional `name`, `schema_version`, pipeline, `policy_version`, `prompt_version`, git commit, config hash, manifest path, providers, roles, `execution_consent`, `vision_enabled`, `allow_in_repo`, `too_long_policy`, `budget`, input hashes, start and end), `PaperStatus` (including `too_long` and `failed`), `RunStatus`, `ProviderConfig` (endpoint, `api_key_env`, `api_format`, tier, capabilities), `RoleConfig` (provider ID plus optional model), `Budget`, and `Caps`. The manifest is written at run start and updated atomically at run end.

#### 18. `src/aivony/types/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M0.
* **Proposed Changes**: Re-export the public models. No logic.

#### 19. `src/aivony/types/schema.py` (Create)

* **Type / Scope**: Schema generation.
* **Milestone**: M0.
* **Proposed Changes**: Build the JSON schema from `DossierRecord` and `CollectionSummaryRecord`, write `schemas/dossier.schema.json`, and expose a `--check` mode used by CI. The schema version is bumped when a field changes.

#### 20. `src/aivony/store/db.py` (Create)

* **Type / Scope**: SQLite connection and transaction management.
* **Milestone**: M0.
* **Proposed Changes**: Open the per-run database with WAL, `busy_timeout`, and foreign keys; apply migrations through `user_version`; provide a single-writer transaction context. No SQL outside the store package.

#### 21. `src/aivony/store/migrations.py` (Create)

* **Type / Scope**: Schema migrations.
* **Milestone**: M0.
* **Proposed Changes**: Idempotent migrations for `runs`, `papers` (with `status` including `too_long` and `failed`), `files`, `spans`, `parse_quality`, `claims`, `claim_decisions` (candidate span, rank, selected flag, reject reason), `verdicts`, `model_calls`, `executions`, `fetches`, `resources`, `quarantine`, and `events`. Append-only events; indexes on run, paper, and claim IDs.

#### 22. `src/aivony/store/repository.py` (Create)

* **Type / Scope**: Repository interface.
* **Milestone**: M0.
* **Proposed Changes**: Typed methods to insert and query runs, papers, spans, claims, decisions, verdicts, calls, executions, fetches, quarantine records, and events; no raw SQL exposed to callers. The repository returns domain models, not rows.

#### 23. `src/aivony/store/files.py` (Create)

* **Type / Scope**: File layout and atomic publish.
* **Milestone**: M0.
* **Proposed Changes**: Resolve the data root and output root; create the run directory; stage output under `<out>/.aivony/staging/<run_id>`; publish with `os.replace` only after lint; take a lockfile; refuse paths inside the git root unless `--allow-in-repo`; compute input hashes; persist only visible spans after phase 4, never before the page manifest exists.

#### 24. `src/aivony/store/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M0.
* **Proposed Changes**: Re-export the repository and file store.

#### 25. `src/aivony/llm/providers.py` (Create)

* **Type / Scope**: Provider registry and role resolution.
* **Milestone**: M0.
* **Proposed Changes**: Load providers and roles from the config; validate base URLs, model IDs, and capabilities; resolve the key from the named environment variable (the keychain is optional); apply the precedence CLI > role > default > environment; fail at preflight only for roles the plan actually needs.

#### 26. `src/aivony/llm/gateway.py` (Create)

* **Type / Scope**: The only path to a model.
* **Milestone**: M0.
* **Proposed Changes**: `complete(role, request)` normalizes the response (text, JSON, token usage, finish reason, provider model version, latency), consults the cache, applies the limiter, retries with jitter and `Retry-After`, enforces the hard cap, records an `LLMCall`, and computes cost. It never logs prompts containing quarantined text.

#### 27. `src/aivony/llm/cache.py` (Create)

* **Type / Scope**: Local response cache.
* **Milestone**: M0.
* **Proposed Changes**: Key by `sha256(provider | model | prompt | schema_version | temperature)`; atomic write and read; store the normalized response and usage; expose hit and miss counts; support offline replay.

#### 28. `src/aivony/llm/limiter.py` (Create)

* **Type / Scope**: Token bucket and quota ledger.
* **Milestone**: M0.
* **Proposed Changes**: Per-provider and per-model RPM, TPM, and RPD limits; persisted daily counters; `Retry-After` handling; a hard retry cap; a check that refuses new calls when the per-run or per-paper budget is exhausted.

#### 29. `src/aivony/llm/pricing.py` (Create)

* **Type / Scope**: Cost calculation.
* **Milestone**: M0.
* **Proposed Changes**: Load `pricing.json`; look up provider, model, tier, and date; compute input, cached, output, reasoning, and image costs; return `None` with a warning when no price entry exists. Free-tier and paid-equivalent costs are separate fields.

#### 30. `src/aivony/llm/mock.py` (Create)

* **Type / Scope**: Deterministic test double.
* **Milestone**: M0.
* **Proposed Changes**: A mock client that returns recorded responses keyed by prompt hash; a strict mode that fails on an unrecorded prompt; a mode that streams partial JSON to test repair. No network.

#### 31. `src/aivony/llm/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M0.
* **Proposed Changes**: Re-export the gateway, providers, and mock.

#### 32. `src/aivony/parse/pdf.py` (Create)

* **Type / Scope**: PDF text and page extraction.
* **Milestone**: M1.
* **Proposed Changes**: Use `pypdfium2` to extract page text with character offsets and bounding boxes; detect pages with no text layer; compute a text hash per span; expose page count, page size, and the printed page label when present.

#### 33. `src/aivony/parse/tables.py` (Create)

* **Type / Scope**: Table extraction.
* **Milestone**: M1.
* **Proposed Changes**: Use `pdfplumber` to extract tables, cells, captions, and page numbers; store table IDs and cell locators; record extraction quality; a failed extraction is reported, not replaced by an AGPL fallback.

#### 34. `src/aivony/parse/spreadsheets.py` (Create)

* **Type / Scope**: Workbook and R-data readers.
* **Milestone**: M1.
* **Proposed Changes**: The standard-library `csv` reader for `.csv` (single implicit sheet), `openpyxl` for `.xlsx`, `xlrd` for `.xls`, `rdata` for `.rda`, and a text reader for `.Rd`, `DESCRIPTION`, and `LICENSE`; return sheet names, headers, row counts, dtypes, missingness, and a bounded sample; never load a full sheet into memory when a slice is enough; return `Unsupported(reason)` instead of raising.

#### 35. `src/aivony/parse/images.py` (Create)

* **Type / Scope**: Figure rendering.
* **Milestone**: M2.
* **Proposed Changes**: Render a page region to PNG at 150 DPI; compute the image hash; store the artifact under the run directory; return the image path and dimensions for the vision call.

#### 36. `src/aivony/parse/document.py` (Create)

* **Type / Scope**: Parsed document model and folder parser.
* **Milestone**: M1.
* **Proposed Changes**: `ParsedDocument`, `Span`, `Table`, `Figure`, `PageQuality`; `parse_folder` parses the file allowlist in memory, dispatches by file type, and returns the document plus per-page quality and the heading map that produces `section_span` locators. The page/span manifest is built after parsing; no store writes happen before `persist_visible`. A scanned page is marked `unparsable` with a reason, not silently skipped.

#### 37. `src/aivony/parse/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M1.
* **Proposed Changes**: Re-export the parser and the document types.

#### 38. `src/aivony/classify/rules.py` (Create)

* **Type / Scope**: Deterministic file rules.
* **Milestone**: M1.
* **Proposed Changes**: Filename patterns for correction, erratum, retraction, commentary, supplement, data, and code; first-page and per-page header detection; the `sources.csv` `material_type` mapping from the Review Policy; the deny-overrides set; unknown material types fall back to filename/header rules and are logged. Rules return a label, an evidence tier or quarantine decision, a confidence, and a header span.

#### 39. `src/aivony/classify/classifier.py` (Create)

* **Type / Scope**: File classifier.
* **Milestone**: M1.
* **Proposed Changes**: Run deterministic rules first; for ambiguous files, call the classifier role with only the first ~500 characters and a label-only output schema; never store the body; merge the labels with deny-overrides; produce the resource scope decision with reason codes.

#### 40. `src/aivony/classify/manifests.py` (Create)

* **Type / Scope**: Visible, quarantine, and resource manifests.
* **Milestone**: M1.
* **Proposed Changes**: Build the immutable `visible_manifest` (files, pages, and spans with hashes) after parsing, the `quarantine_manifest` (file/page/span label, reason, redacted header span, hash), and the `resource_scope` (in-scope and excluded resources with reason codes). Ambiguous pages go to `held`, listed in the dossier; `release-held` records an audit event. The visible manifest is the intersection of deterministic rules and classifier output.

#### 41. `src/aivony/classify/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M1.
* **Proposed Changes**: Re-export the classifier and manifest builders.

#### 42. `src/aivony/resolve/allowlist.py` (Create)

* **Type / Scope**: Resolver host and type policy.
* **Milestone**: M3.
* **Proposed Changes**: Host allowlist (GitHub, Zenodo, NCBI, Synapse, DataCite, Crossref), allowed resource types (dataset, code, record), forbidden types (journal article, commentary, correction, retraction), extension limits, size caps, timeout, and the no-authentication rule.

#### 43. `src/aivony/resolve/resolver.py` (Create)

* **Type / Scope**: Cited-resource resolver.
* **Milestone**: M3.
* **Proposed Changes**: Extract URLs, DOIs, and accessions from the classifier's in-scope sources; resolve DOIs through Crossref and DataCite; discard journal articles; fetch metadata and bounded content; record URL, type, license, size, access, status, hash, and failure class; cache under the data root; depth one, no recursive links.

#### 44. `src/aivony/resolve/catalog.py` (Create)

* **Type / Scope**: Structured resource catalog.
* **Milestone**: M3.
* **Proposed Changes**: Build a card per resource with accessions, table names, column headers, sample sizes, license, access status, and a deterministic short description from the resource itself. The reviewer sees the catalog, not the content.

#### 45. `src/aivony/resolve/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M3.
* **Proposed Changes**: Re-export the resolver and catalog.

#### 46. `src/aivony/review/prompt.py` (Create)

* **Type / Scope**: Per-paper prompt construction.
* **Milestone**: M1.
* **Proposed Changes**: Build the system and user messages with the page-anchored paper, table and figure captions, the data preview, the generated Review Policy matrix and confidence rules, the extracted claims and their types, the closed verdict vocabulary, the span/derived placeholder grammar, and the output schema. The review call may raise a claim's standard; a lower type requires a structured `type_dispute`. Ask for `evidence_candidates`, `vision_need`, and `derived_values`. Delimit paper text as data; the reviewer's only tools are `list_visible` and `read_visible(span_id)`, capped at 4 calls; no quarantined content.

#### 47. `src/aivony/review/schema.py` (Create)

* **Type / Scope**: Review response schema.
* **Milestone**: M1.
* **Proposed Changes**: Pydantic models for the review response: `summary` (the 150-word draft), claims with `claim_type_source` and `type_dispute`, `evidence_candidates`, provisional `VerdictRecord`s with `basis_code` and `evidence_confidence`, `derived_values`, data/code plan, `vision_need`, reporting gaps, questions with `basis_refs`, and a recommendation with `basis_refs` and an integer `confidence_percent` (the model never returns the level). Reject responses with unknown fields or a fourth verdict.

#### 48. `src/aivony/review/reviewer.py` (Create)

* **Type / Scope**: Review orchestration.
* **Milestone**: M1.
* **Proposed Changes**: Check the token threshold; run the extraction and claim-type passes first; call the gateway with the reviewer role and the read-only visible-manifest tools (max 4 calls); parse the response; validate placeholders, basis codes, and type disputes; store the `ReviewRecord`, the extracted claims, the evidence candidates, and the provisional verdicts; return the record. A paper over the threshold follows `--on-too-long` and `too_long_summary`; there is no reconciliation call.

#### 49. `src/aivony/review/merge.py` (Removed)

* **Type / Scope**: Removed after Stage 5 review.
* **Milestone**: N/A.
* **Proposed Changes**: Do not create this module. A paper over the context threshold is marked `too_long` and gets a `sections_not_assessed` note; there is no reconciliation call.

#### 50. `src/aivony/review/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M1.
* **Proposed Changes**: Re-export the reviewer.

#### 51. `src/aivony/inspect/tools.py` (Create)

* **Type / Scope**: Closed tool set for the inspector.
* **Milestone**: M3.
* **Proposed Changes**: Tool schemas and implementations for `read_data_slice`, `fetch_resource`, and `run_code`. Each tool checks the visible manifest and the caps. `run_code` is not registered when execution is disabled.

#### 52. `src/aivony/inspect/sandbox.py` (Create)

* **Type / Scope**: Execution isolation.
* **Milestone**: M3.
* **Proposed Changes**: Temporary directory, timeout, size cap, environment allowlist with no API keys, network off by default, Docker detection and `--network=none` when available; process-level fallback with the exact README disclaimer; record the isolation tier and exit status.

#### 53. `src/aivony/inspect/checks.py` (Create)

* **Type / Scope**: Check templates.
* **Milestone**: M2.
* **Proposed Changes**: A small library of vetted checks: row count, column sum, rate `n/N`, group comparison, reported-versus-recomputed delta. Each check records its input file, sheet, columns, template ID, output, and the reported value it compares to. No free-form generated code.

#### 54. `src/aivony/inspect/inspector.py` (Create)

* **Type / Scope**: Agentic data and code loop.
* **Milestone**: M3.
* **Proposed Changes**: Run the inspector role with the closed tool set; cap calls and time; return `CheckResult[]`; record every tool call and result. It cannot read quarantined files or call an unregistered tool.

#### 55. `src/aivony/inspect/apply.py` (Create)

* **Type / Scope**: Apply checks to the review record.
* **Milestone**: M2.
* **Proposed Changes**: Attach check results and vision spans to claim IDs; update the data and code section; allow a verdict change only when the result cites a span and a `basis_code`; log the change and the prior verdict; mark the confidence stale when a main verdict changes.

#### 56. `src/aivony/inspect/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M3.
* **Proposed Changes**: Re-export the inspector, check templates, and `synthesize`.

#### 57. `src/aivony/validate/rules.py` (Create)

* **Type / Scope**: Linter rules.
* **Milestone**: M1.
* **Proposed Changes**: One function per rule: schema, required sections, locator resolution, placeholder resolution (`span`, `derived`), no reported quantitative result as a raw numeric literal outside a placeholder except the `policy.py` allowlist (years, table/figure/section numbers, citation numbers, non-result counts); check results are structured records, not placeholders; verdict enum; generated `basis_code`/claim-type/evidence-tier compatibility; `TypeDispute` presence for a type change; recommendation percentage, derived-level, and rationale rules (the decision is checked separately); per-claim evidence confidence tier mapping; reason code presence; quarantine intersection; word count after expansion; structured gaps/questions/recommendation `basis_refs`; and collection summary locators.

#### 58. `src/aivony/validate/linter.py` (Create)

* **Type / Scope**: Linter orchestration.
* **Milestone**: M1.
* **Proposed Changes**: Run all rules, collect a `ValidationReport`, allow one repair pass, write `validation.json` on failure, and return a pass or fail. The linter validates the record, not the rendered prose.

#### 59. `src/aivony/validate/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M1.
* **Proposed Changes**: Re-export the linter.

#### 60. `src/aivony/render/placeholders.py` (Create)

* **Type / Scope**: Span placeholder substitution.
* **Milestone**: M1.
* **Proposed Changes**: Parse and substitute `{{span:ID}}` and `{{derived:ID}}`; resolve each to the exact stored text or recompute the derived value from its operation and input spans; reject unknown or quarantined IDs; record the expansion map. The renderer never invents text. The summary is counted after expansion.

#### 61. `src/aivony/render/markdown.py` (Create)

* **Type / Scope**: Dossier Markdown renderer.
* **Milestone**: M1.
* **Proposed Changes**: Render the seven sections, the claim table, the evidence details, the data and code status, the reporting gaps, the questions, the recommendation, and the excluded files. Use human-readable citations; keep bounding boxes in JSON only. Escape every record-derived value (`summary`, titles, claims, quotes, gaps, questions, rationale, enums, paths, locators, and warnings) or wrap identifiers and machine values in inert code spans, so none of them can be read as emphasis, links, headings, lists, or table columns; only the renderer's own headings, lists, tables, labels, and inert code spans stay active Markdown. `<`, `>`, `&`, `~`, and `$` are deliberately left unescaped because the UI runs `html.escape` before Markdown and no portable escape survives it; HTML sanitization belongs to the UI.

#### 62. `src/aivony/render/json.py` (Create)

* **Type / Scope**: Canonical dossier JSON.
* **Milestone**: M1.
* **Proposed Changes**: Serialize `DossierRecord` with the schema version, stable field order, and no prose-only fields. The JSON is the source for the Markdown renderer, the UI, and the linter.

#### 63. `src/aivony/render/index.py` (Create)

* **Type / Scope**: Collection index.
* **Milestone**: M2.
* **Proposed Changes**: One row per paper with ID, title, recommendation, confidence as `<percent>% (<level>)`, verdict counts, execution status, excluded file count, validation status, time, and cost. The index preamble says the percentage is a confidence score, not a calibrated probability. The index is the first artifact a judge sees.

#### 64. `src/aivony/render/summary.py` (Create)

* **Type / Scope**: Collection summary renderer.
* **Milestone**: M2.
* **Proposed Changes**: Render conflicts, shared data, and further evidence from `CollectionSummaryRecord`; every cross-paper assertion carries paper and claim references; unvalidated inference is marked as such.

#### 65. `src/aivony/render/failure.py` (Removed)

* **Type / Scope**: Folded into `aivony inspect --failure`.
* **Milestone**: N/A.
* **Proposed Changes**: Do not create this module.

#### 66. `src/aivony/render/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M1.
* **Proposed Changes**: Re-export the renderers.

#### 67. `src/aivony/service/config.py` (Create)

* **Type / Scope**: Configuration loading and validation.
* **Milestone**: M0.
* **Proposed Changes**: Load `config.toml`, environment overrides, and CLI overrides; validate provider and role references, caps, roots, and paths; compute a config hash; produce actionable errors for missing or invalid values.

#### 68. `src/aivony/service/errors.py` (Create)

* **Type / Scope**: Error taxonomy and messages.
* **Milestone**: M0.
* **Proposed Changes**: Typed errors for configuration, key, model, quota, parse, validation, and execution failures; one user-facing format (problem, cause, fix, README anchor); no traceback unless `--debug`.

#### 69. `src/aivony/service/preflight.py` (Create)

* **Type / Scope**: `doctor` and `plan`.
* **Milestone**: M1.
* **Proposed Changes**: `doctor` checks Python, packages, optional readers, key presence, model reachability with one cheap call, output writability, Docker, WebView2, and `Rscript`; `plan` inventories papers, missing files, quarantined files, detected code, execution state, and estimated calls, tokens, and cost without a model call.

#### 70. `src/aivony/service/review_service.py` (Create)

* **Type / Scope**: Orchestration facade.
* **Milestone**: M1.
* **Proposed Changes**: `start`, `resume`, `progress`, `inspect`, `release_held`, `validate`, and `render`. It implements the 14-step sequence in §1.1, including `summarize` and `synthesize`; writes the run manifest and events; isolates per-paper failures; enforces budgets and deadlines; exposes the same API to CLI and UI.

#### 71. `src/aivony/service/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M0.
* **Proposed Changes**: Re-export the service and errors.

#### 72. `src/aivony/cli/main.py` (Create)

* **Type / Scope**: CLI commands.
* **Milestone**: M1.
* **Proposed Changes**: Implement `doctor`, `plan`, `review`, `inspect`, `release-held`, `validate`, `render`, and `ui`; add `--manifest` and `--allow-in-repo` to `plan`/`review`; add `inspect --failure`; add `--debug`; make `validate` take `--run <id>`; parse flags; map errors to exit codes (0 complete, 2 configuration or key, 3 partial, 4 validation); support `--json`; add the quota check to `plan`/`doctor`.

#### 73. `src/aivony/cli/output.py` (Create)

* **Type / Scope**: CLI output formatting.
* **Milestone**: M1.
* **Proposed Changes**: Progress, heartbeat, per-paper summary, final table, JSON output, and redaction. Progress goes to stderr; machine-readable output goes to stdout.

#### 74. `src/aivony/cli/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M1.
* **Proposed Changes**: Re-export the app.

#### 75. `src/aivony/__main__.py` (Create)

* **Type / Scope**: Module entry point.
* **Milestone**: M0.
* **Proposed Changes**: Call `aivony.cli.main:app` so `python -m aivony` works without PATH changes.

#### 76. `src/aivony/__init__.py` (Create)

* **Type / Scope**: Package metadata.
* **Milestone**: M0.
* **Proposed Changes**: Version constant and package docstring. No imports of UI or CLI.

#### 77. `src/aivony/ui/app.py` (Create)

* **Type / Scope**: NiceGUI application.
* **Milestone**: M4.
* **Proposed Changes**: Start the UI in native or browser mode; configure the port; call `ReviewService`; do not read the SQLite store directly; handle WebView2/WebKit failure by printing the localhost URL. M4, after the five-paper run and the graded documents.

#### 78. `src/aivony/ui/screens.py` (Create)

* **Type / Scope**: UI screens.
* **Milestone**: M4.
* **Proposed Changes**: Runs list, new run (folder path, role and provider assignment, vision and execution toggles, budget), progress, dossier viewer, index, run log, excluded files, and settings. No pipeline imports.

#### 79. `src/aivony/ui/state.py` (Create)

* **Type / Scope**: UI view models.
* **Milestone**: M4.
* **Proposed Changes**: Read-only view models for runs, papers, dossiers, and progress; no business logic.

#### 80. `src/aivony/ui/__init__.py` (Create)

* **Type / Scope**: Package exports.
* **Milestone**: M4.
* **Proposed Changes**: Re-export the app.

#### 81. `tests/conftest.py` (Create)

* **Type / Scope**: Test fixtures.
* **Milestone**: M1.
* **Proposed Changes**: Temporary data root, temporary output root, mock LLM with recorded responses, synthetic fixture paths, a sample `ReviewRecord`, and a helper to build a lint-clean dossier.

#### 82. `tests/test_locators.py` (Create)

* **Type / Scope**: Unit tests.
* **Milestone**: M0.
* **Proposed Changes**: Encode/decode each locator kind; reject missing fields; check the stable string and the human-readable form.

#### 83. `tests/test_classify.py` (Create)

* **Type / Scope**: Unit and integration tests.
* **Milestone**: M1.
* **Proposed Changes**: Deny-overrides for correction, retraction, and commentary; header-only classifier; resource scope reason codes; the canary correction produces identical verdicts and appears in no prompt, store, log, or dossier.

#### 84. `tests/test_parse.py` (Create)

* **Type / Scope**: Unit tests.
* **Milestone**: M1.
* **Proposed Changes**: Page text and offsets, table cells, section spans from the heading map, scanned page detection, `.csv`, `.xlsx`, `.xls`, `.rda`, `.Rd`/`DESCRIPTION` reading, unsupported file reasons.

#### 85. `tests/test_review.py` (Create)

* **Type / Scope**: Unit tests.
* **Milestone**: M1.
* **Proposed Changes**: Prompt delimiters, schema validation, `evidence_candidates`, `vision_need`, placeholder extraction, fourth-verdict rejection, `too_long` status.

#### 86. `tests/test_linter.py` (Create)

* **Type / Scope**: Unit tests.
* **Milestone**: M1.
* **Proposed Changes**: Every rule, the 150-word count after expansion, number normalization, the generated claim-type/evidence/basis matrix, type overrides, the recommendation percentage/derived-level boundary, the per-claim tier mapping, a prevalence claim on a transcription fails, derived-value resolution, reporting-gap/question `basis_refs`, quarantine intersection, missing section, invalid verdict, unknown placeholder, one deterministic repair pass.

#### 87. `tests/test_store.py` (Create)

* **Type / Scope**: Unit tests.
* **Milestone**: M0.
* **Proposed Changes**: Migrations, WAL, single writer, atomic publish, resume after a crash, lockfile, data-root refusal inside the git root.

#### 88. `tests/test_provider.py` (Create)

* **Type / Scope**: Contract tests.
* **Milestone**: M0.
* **Proposed Changes**: Provider registry, role precedence, key resolution, missing key error, mock OpenAI-compatible server, token and cost accounting, cache hit and miss.

#### 89. `tests/test_inspect.py` (Create)

* **Type / Scope**: Unit tests.
* **Milestone**: M3.
* **Proposed Changes**: Consent off means no `run_code`; caps; sandbox timeout; env allowlist; check templates; vision on/off; verdict change requires a span and a `basis_code`; `synthesize` recomputes per-claim confidence, recomputes the recommendation decision, and caps the reviewer percentage without replacing it.

#### 90. `tests/test_end_to_end.py` (Create)

* **Type / Scope**: Offline integration test.
* **Milestone**: M2.
* **Proposed Changes**: Run the synthetic fixture with the mock LLM, assert a lint-clean dossier, index, summary, and run log; assert the separate and embedded correction canaries; assert the resume path; assert the quality rubric score is recorded.

#### 91. `tests/test_hygiene.py` (Create)

* **Type / Scope**: Repository guard test.
* **Milestone**: M0.
* **Proposed Changes**: Run the hygiene script against the git index; assert no competition data, PDFs outside the fixture, workbooks, `.rda`, or files over 1 MB.

#### 92. `tests/fixtures/` (Create)

* **Type / Scope**: Test data.
* **Milestone**: M1.
* **Proposed Changes**: Recorded mock LLM responses only. The input fixture is `examples/mini_paper/`; the expected outputs are `examples/expected_out/`. No second copy of either. All synthetic; no competition data.

#### 93. `examples/mini_paper/` (Create)

* **Type / Scope**: Committed demo fixture.
* **Milestone**: M1.
* **Proposed Changes**: Two-page synthetic paper, README, CSV, fake correction, and analysis script. This is the only committed PDF and the only dataset a fresh clone can run.

#### 94. `examples/expected_out/` (Create)

* **Type / Scope**: Expected demo output.
* **Milestone**: M2 (refresh at M5).
* **Proposed Changes**: `index.md`, `collection_summary.md`, `run_log.json`, and one dossier in Markdown and JSON, produced by the mock run. The README links to the dossier.

#### 95. `docs/FAILURE.md` (Create)

* **Type / Scope**: Documented failure deliverable.
* **Milestone**: M5.
* **Proposed Changes**: One real failure from a run, the claim and locator, what the system did, the decision-path evidence, the root cause, and the fix or workaround. Short quotes only; no full paper text.

#### 96. `docs/RUN_DETAILS.md` (Create)

* **Type / Scope**: Run details deliverable.
* **Milestone**: M5.
* **Proposed Changes**: Models, versions, providers, per-role assignment, time and cost per paper and per collection, free-tier and paid-equivalent costs, hardware, and the exact command used.

#### 97. `docs/design/aivony.md` (Modify)

* **Type / Scope**: Final design document.
* **Milestone**: M5 / Step 6.
* **Proposed Changes**: Finalize in place at `docs/design/aivony.md`; the README links to it.

#### 98. `src/aivony/inspect/synthesize.py` (Create)

* **Type / Scope**: Final consistency pass.
* **Milestone**: M2.
* **Proposed Changes**: After `apply_checks`, recompute verdict consistency and per-claim confidence from the structured ledger; recompute the recommendation decision and cap the reviewer percentage at the implied level whenever a policy pass recalculates the recommendation (a main value change, a new gap, a check result, or `too_long`); record the prior and new values, including the cap. A confidence-only change does not touch the recommendation or the summary. It never edits the dossier prose.

#### 99. `src/aivony/review/claim_type.py` (Create)

* **Type / Scope**: Separate claim-type classification pass.
* **Milestone**: M1.
* **Proposed Changes**: Run deterministic triggers on each claim text, then the classifier role for ambiguous claims; store `claim_type_source`; the review call may raise the standard, never lower it without `type_override_reason`.

### Additional files

The files below are part of the target state. The Review Policy and the Implementation Contract above are authoritative; these entries assign file and milestone only.

#### 100. `src/aivony/review/extract.py` (Create)

* **Type / Scope**: Claim extraction.
* **Milestone**: M1.
* **Proposed Changes**: Run deterministic extraction plus one bounded model call over the visible paper text; return `Claim[]` with text, locator, quantitative content, `is_main`, `is_central`. The review call receives these claims and does not discover them.

#### 101. `src/aivony/policy.py` (Create)

* **Type / Scope**: Versioned policy module.
* **Milestone**: M0.
* **Proposed Changes**: `POLICY_VERSION`, `CLAIM_MATRIX`, `BASIS_CODES`, `CONFIDENCE_RULES`, `RECOMMENDATION_RULES`. Imported by `review/prompt.py` and `validate/rules.py`; the Markdown table is a render. A test asserts the matrix is total.

#### 102. `src/aivony/classify/pages.py` (Create)

* **Type / Scope**: Page/span manifest.
* **Milestone**: M1.
* **Proposed Changes**: Scan page headers after in-memory parse; build `visible_manifest`, `quarantine_manifest`, and `held`; `material_type` decides file inclusion, while page rules scan every parsed page and may quarantine a span; no store writes before `persist_visible`.

#### 103. `src/aivony/parse/code.py` (Create)

* **Type / Scope**: Code text reader.
* **Milestone**: M2.
* **Proposed Changes**: Read `.py` and `.R` into `file_line` spans for the data/code check; unsupported code files return a reason.

#### 104. `src/aivony/ingest.py` (Create)

* **Type / Scope**: File-level ingest.
* **Milestone**: M1.
* **Proposed Changes**: Implement `ingest_files(folder, manifest) -> FileManifest`: file allowlist from `material_type`, filename, and first-page headings; no store writes.

#### 105. `src/aivony/inspect/vision.py` (Create)

* **Type / Scope**: Vision sub-stage.
* **Milestone**: M3.
* **Proposed Changes**: Consume `VisionNeed` from the review record; render the figure region; call the vision role (max 3 per paper); store an `ImageTranscription` span with image hash, bbox, and `source_kind=vision_transcription`; `vision_disabled` when the toggle is off.

#### 106. `src/aivony/review/summary.py` (Create)

* **Type / Scope**: Collection summary call.
* **Milestone**: M2.
* **Proposed Changes**: Compute shared data from `RunManifest.input_hashes` and the manifest; compute conflicts from the structured verdicts; call the summarizer for prose; return `CollectionSummaryRecord` with per-assertion `inference` and `inference_reason`.

#### 107. `src/aivony/render/run_log.py` (Create)

* **Type / Scope**: Run-log writer.
* **Milestone**: M2.
* **Proposed Changes**: Generate `out/<run_id>/run_log.json` from SQLite; include per-call, per-paper, and totals records with free and paid costs; policy and prompt versions; the schema in `schemas/run_log.schema.json`.

#### 108. `src/aivony/service/release_held.py` (Create)

* **Type / Scope**: Held-page release.
* **Milestone**: M3.
* **Proposed Changes**: Re-parse the source, create a new visible-manifest version, record an append-only audit event, and re-review the affected paper; expose `release-held` in the CLI and service.

#### 109. `src/aivony/review/too_long.py` (Create)

* **Type / Scope**: Too-long fallback.
* **Milestone**: M2.
* **Proposed Changes**: Build the deterministic `too_long_summary` extract (abstract, headings, tables/captions); set `sections_not_assessed`; cap the recommendation confidence percentage at 69 (`medium`); do not call the reviewer on the missing sections.

#### 110. `schemas/run_log.schema.json` (Create)

* **Type / Scope**: Run-log schema.
* **Milestone**: M2.
* **Proposed Changes**: JSON schema for the run log; a drift test regenerates it and fails on change.

#### 111. `docs/QUALITY_RUBRIC.md` (Create)

* **Type / Scope**: Manual quality rubric.
* **Milestone**: M1.
* **Proposed Changes**: Seven criteria (summary, claims, evidence, data/code, gaps, questions, recommendation), 1-5 each, threshold 4.0 average; the paper-01 score is stored in `docs/QUALITY_SCORE.md` and `RunManifest.metadata`.

#### 112. `docs/WRITEUP.md` (Create)

* **Type / Scope**: Kaggle Writeup draft.
* **Milestone**: M5.
* **Proposed Changes**: The submission text with models, versions, providers, time and cost per collection, the documented failure link, the repository link, and the video link.

#### 113. `docs/VIDEO_SCRIPT.md` (Create)

* **Type / Scope**: Video outline and shot list.
* **Milestone**: M5.
* **Proposed Changes**: A short script that shows the problem, one dossier, the quarantine boundary, the linter, and the run details; recorded from the M2 five-paper run.

### Build order and verification

| Milestone | Scope | Verification |
| --- | --- | --- |
| M0 (3-4h) | Repo hygiene, types, policy module, config, manifest resolution, provider stub. | `pytest` on types/policy/config; hygiene check passes. |
| M1 (7-9h) | Four-phase ingest, parse, claim extraction, claim types, review, linter, render, CLI, fixture. | One dossier lint-clean; extraction/type tests pass; manual quality rubric scored. |
| M2 (6-7h) | Five papers, deterministic checks, `apply_checks`, `synthesize`, collection summary, run log, cache, resume, too-long. | Full run; end-to-end test; resume; index and run log correct. |
| M3 (4-5h) | Agentic inspector, resolver, consent, vision, code reader. | `--no-exec`/`--allow-exec`; caps; check results with locators; vision on/off. |
| M4 (4-5h) | UI native and browser fallback. | `aivony ui --mode browser --port 0 --no-open` starts; native window on Windows; no store imports. |
| M5 (6-7h) | README, documented failure, run details, video, writeup. | Fresh-clone quickstart; failure report reproducible; video uploaded; writeup submitted. |

If a milestone overruns, the cut order is vision, native window, resolver, UI manual review, cross-platform CI. The linter, quarantine, graded dossiers, and documentation are never cut. `plan` reports the worst-case call and budget estimate before spend.

### Definition of done

Acceptance criteria: 100% citation resolution; the three canaries pass; paper 01 scores at or above the manual rubric threshold; no fabricated locator in an audit; the collection fits 60 minutes and the provider's remaining RPD/TPM; a lint failure on one paper still publishes the others; the policy and prompt versions are recorded in the run manifest.

* Five dossiers and one collection summary produced by the real pipeline and passing the linter.
* `aivony doctor` and `aivony plan` work on a clean Windows and Linux install; the manifest resolves from `--manifest`, `AIVONY_MANIFEST`, or `<folder>/sources.csv`.
* The four-phase ingest writes only visible spans; the canary and a store query confirm no quarantined body is persisted.
* Claim extraction and the claim-type pass run before the review call; every claim has a type and a source.
* Every dossier cites exact locations; no citation resolves to a quarantined span or an invented number; every `Verified` passes the claim-type/evidence matrix; a `Contradicted` has a conflicting span; a vision-only `Verified` fails.
* The run log reports provider, model, tokens, time, and cost per call and per collection; the policy version is recorded.
* A `too_long` paper follows the user's ask/stop/summarize choice; failed and too-long records validate as system-failure records.
* The embedded-correction canary and the separate-correction canary both pass; the documented failure is written from a real run.
* The manual quality rubric has been scored on paper 01 and the prompt iterated at least twice.
* The repository hygiene check passes; the competition data is not tracked.
* The README, design doc, run details, failure, and video are linked from the repository.
