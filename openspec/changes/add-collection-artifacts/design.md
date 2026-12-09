# Design

## Context

The current `ReviewService.start` loop reviews papers, publishes each dossier pair, records calls and papers in SQLite, and stops. `CollectionSummaryRecord` and `SummaryAssertion` already exist in `src/aivony/types/dossier.py`, and `model_calls` already stores cost fields, but nothing builds the summary, index, or run log.

See `proposal.md` for motivation. The competition requirements are in `docs/competition/overview.md` and `docs/competition/deliverables.md`.

## Goals / Non-Goals

**Goals:**

- Produce `index.md`, `collection_summary.md`, and `run_log.json` for every run, including partial runs.
- Keep every cross-paper assertion traceable to papers, claims, and locators, or explicitly marked as inference.
- Keep the summarizer call bounded and optional; the run must not fail because the model is unavailable.
- Make the run log the single audit view of models, tokens, time, and cost.

**Non-Goals:**

- Changing the per-paper dossier schema or the policy matrix.
- Fetching new evidence or resolving cited papers in this change.
- Pricing computation; until `add-cost-ledger` lands, cost fields may be zero or unavailable and the artifacts must say so.
- A UI.

## Decisions

### D1. Conflicts and shared data are derived, prose is summarized

`review/summary.py` first derives the structured assertions:

- conflicts: claims with comparable types and opposite verdicts (`Verified` vs `Contradicted`) or incompatible recommendations, grouped by normalized claim text/quantity;
- shared data: equal input hashes, the same manifest path, or the same data file name and hash across papers;
- further evidence: missing-information gaps grouped by topic.

The summarizer receives only these structured assertions and the dossier summaries; it writes prose for each assertion and may add a synthesis sentence, but it cannot add a new assertion. If it does, the validator rejects the response and the deterministic prose is used. This keeps the graded collection summary from becoming free-form model speculation.

### D2. The summary role is optional with a deterministic fallback

`Role.SUMMARIZER` already exists in the enum. Resolution uses the normal precedence: explicit role, then default provider. If no provider/key resolves, or the call fails, the builder renders deterministic prose from the structured assertions and records `metadata.summarizer = {"status": "deterministic_fallback", "reason": ...}`. The run continues and exits with its normal code. This avoids making a judge's key for a fourth role mandatory.

### D3. The index and run log are store projections

`render/index.py` reads the `papers` table and the published dossiers; `render/run_log.py` reads `runs`, `papers`, and `model_calls`. Neither reads in-memory results, so a resumed or partially failed run produces the same artifacts as a clean run. Unreviewed papers are listed from the ingestion manifest even when they have no `papers` row. Cost is `cost_free_usd`/`cost_paid_usd` when present; otherwise the cell says `unavailable`.

### D4. Publication is staged and atomic per artifact

The service writes the three artifacts under the existing run staging area and publishes each with the same atomic replace used by `publish_dossier`. The index and run log are published first; the summary is published last. If summary validation fails, the service publishes a failed summary record and logs the findings; it does not overwrite the index or run log.

### D5. Validation lives with the existing linter

`validate/rules.py` gains collection rules that take the `CollectionSummaryRecord` and a resolver over the run's stored dossiers/spans. The summary validator reuses the locator-resolution and quarantine checks. The run-log schema is generated from a Pydantic `RunLog` model and checked by a drift test, following the existing dossier schema pattern.

### D6. One collection summary call per run

The call is made after the last paper, with a prompt that contains the structured assertions and compact dossier summaries, not full papers. This preserves the design's worst-case call budget (one summary per run) and avoids re-sending the corpus.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| The model invents a conflict that the structured derivation did not find. | Reject unknown assertions; publish deterministic prose instead. |
| A partial run produces a misleading summary. | Mark failed/unreviewed papers and state that cross-paper findings are incomplete. |
| Cost fields are zero until `add-cost-ledger` lands. | Render them as `unavailable`, not as measured zero. |
| The summarizer role is not configured on a judge's machine. | Fall back deterministically; never block the run. |
| Very large collections make the index unreadable. | Keep one compact row per paper and put details in the dossiers. |

## Migration Plan

Additive. No database migration is required for the artifacts; the service writes them after the existing loop. Existing run directories remain valid. Rollback removes the artifact publication and leaves the per-paper output untouched.

## Open Questions

None. The exact conflict-grouping heuristic can be tuned during `add-starter-collection-calibration` without changing the contract.
