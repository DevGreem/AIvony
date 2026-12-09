# Design

## Context

The pipeline already parses CSV, `.xlsx`, `.xls`, `.rda`, and text files with bounded previews; `CheckResult`, `DataCodeCheck`, `CheckStatus`, and `IsolationTier` already exist. `reviewer._data_code_check` currently records the plan with `execution_disabled` and no checks. `parse_folder` reads code files as generic text but does not build `file_line` spans for `.py`/`.R`.

See `proposal.md` for motivation. The design's inspector and check contracts are in `docs/design/aivony.md` §5, §10, and the Implementation Contract.

## Goals / Non-Goals

**Goals:**

- Verify simple, high-value quantitative claims against supplied data with a citable cell.
- Keep every check deterministic, bounded, and reproducible offline.
- Make the data/code section honest when a check cannot run.
- Prepare the evidence path that the opt-in execution change will reuse.

**Non-Goals:**

- Running arbitrary code, installing packages, or network fetches.
- Reimplementing the authors' full analysis.
- General-purpose statistical inference or a new policy matrix.
- Replacing the reviewer's qualitative evidence.

## Decisions

### D1. A closed template set, not generated code

The first version supports row count, column sum, rate `n/N`, group comparison, and reported-versus-recomputed delta. Each template is a pure function over a bounded `SheetData` slice; it cannot import, execute, or write. This is deliberately narrower than an agent that writes pandas code: the output is reviewable, reproducible, and safe for a judge to run.

Alternative considered: let the inspector write and run analysis code. Rejected for this change; it belongs to `add-sandboxed-code-execution` and needs consent.

### D2. Claim-to-data matching is conservative

For each main claim with a quantitative value, the matcher looks for a sheet whose headers and values can satisfy the claim: a column with the reported unit or a matching numerator/denominator, a row whose label matches the claim's comparator, or a sum/count that matches the claimed value. It uses exact string/number normalization first and a small tolerance (default 1%) only for reported rounded values. If the match is ambiguous, it records `no_template` with the candidates instead of guessing. This protects the dossier from a confident check against the wrong column.

### D3. Checks run after the review, before synthesis

The reviewer has already identified the claims and the data/code plan. `inspect` runs after the review call and before `synthesize`, so a check can change a provisional verdict and synthesis can apply the policy and confidence caps. The deterministic stage does not call a model.

### D4. Status semantics are explicit

- `ok` + matching value: the check supports the claim; the evidence tier decides whether the matrix allows `Verified`.
- `ok` + mismatch: a data-integrity finding. It becomes a scientific `Contradicted` only when the tier is `author_data`, `processed_data`, or `independent_data` and the policy allows the combination; a `paper_table`/`transcription` mismatch stays a finding.
- `not_run`, `execution_disabled`, `failed`, `no_template`: if the claim depends on the check, the verdict becomes `Cannot be assessed` with the status as the reason and recommendation confidence is capped at `medium`.
- A check never upgrades a claim on its own; it fills the evidence gap the reviewer identified.

### D5. Evidence is materialized from the locator

`apply_checks` resolves the check's `sheet_cell`/`table_cell`/`file_line` locator to a stored span, copies its text and hash into an `EvidenceRef`, and sets the tier from the file record (`author_data`, `processed_data`, etc.). A result without a locator, a hash mismatch, or a quarantined span is rejected and kept as `failed`; it cannot change a verdict. The prior verdict is written to `events`, and a main-verdict change marks confidence stale for synthesis.

### D6. Storage is additive and idempotent

Add a `check_results` table keyed by `(run_id, paper_id, check_id)` with the JSON record, claim ID, template ID, status, and locator. Re-running the same check on the same inputs replaces the record with an identical value and does not duplicate events. The migration is additive (`PRAGMA user_version` bump), and existing run databases remain readable.

### D7. `--no-checks` is a first-class honest path

Checks are on by default because the competition asks for them. `--no-checks` disables the stage and records `not_run` with reason `user_disabled`; the dossier still reports the plan. This gives a judge a fast path that does not fabricate a check.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A check matches the wrong column or row. | Conservative matcher, ambiguity -> `no_template`, and the cited cell is visible in the dossier. |
| A rounded reported value differs slightly. | Bounded tolerance and a recorded tolerance; the raw values are shown. |
| A check contradicts a claim that the paper's own table supports. | The tier policy keeps it a data-integrity finding unless a stronger tier supports the contradiction. |
| Checks add latency. | Two checks per paper, bounded slices, no model call. |
| A code-dependent claim is downgraded. | That is the honest outcome until execution is enabled; the reason is `execution_disabled`. |

## Migration Plan

Add one table and its repository methods; bump `user_version`. No existing column changes. Rollback drops the table and restores the reviewer's current disabled data/code record.

## Open Questions

None. Template coverage will be measured on the starter collection in `add-starter-collection-calibration`.
