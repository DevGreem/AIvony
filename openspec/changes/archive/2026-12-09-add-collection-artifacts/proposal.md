# Proposal

## Why

The competition requires one dossier per paper **and** a collection summary with conflicting findings, studies that share data, and the evidence still needed. The current run publishes only the per-paper dossier pair: there is no `index.md`, no `collection_summary.md`, and no `run_log.json`, so the graded collection summary and the run-details deliverable cannot be produced.

## What Changes

- After every paper is published, build a `CollectionSummaryRecord` from the structured run records:
  - conflicts from contradictory verdicts or recommendations across papers;
  - shared data from the run input hashes and the resolved manifest;
  - further evidence from the missing-information gaps.
- Make one bounded `summarizer` call for the prose; if the role is unavailable or the call fails, publish a deterministic summary built from the structured records and record the fallback in metadata. Every assertion carries paper and claim refs plus locators, or an explicit `inference` flag and reason.
- Render and publish `<run-dir>/index.md`, `<run-dir>/collection_summary.md`, and `<run-dir>/run_log.json`.
- Add `schemas/run_log.schema.json` with a drift test.
- Publish the index and run log even when some papers failed; mark the failed papers and the unreviewed papers in the index. A collection summary for fewer than two successful dossiers is marked as not assessed, not invented.
- Print the artifact paths in `review` output and include them in `--json`; keep the per-paper output unchanged.
- Refresh `examples/expected_out/` with the mock collection artifacts and extend the offline end-to-end test.

## Capabilities

### New Capabilities

- `collection-artifacts`: the collection summary, index, run log, their schemas, and their validation/publication rules.

### Modified Capabilities

- `cli`: `review` names the collection artifacts and exposes them in `--json`; a partial collection still publishes the index and run log.

## Impact

- `src/aivony/review/summary.py`, `src/aivony/render/index.py`, `src/aivony/render/summary.py`, `src/aivony/render/run_log.py`, `src/aivony/render/__init__.py`.
- `src/aivony/service/review_service.py`, `src/aivony/service/preflight.py` (summarizer role resolution), `src/aivony/cli/main.py`.
- `src/aivony/types/run.py` (if the run result carries artifact paths), `schemas/run_log.schema.json`, `examples/expected_out/`, `tests/`, `README.md`.
- No change to the policy matrix, the per-paper dossier schema, or the exit-code contract.

## Sequencing

- Priority: P0; the collection summary and run details are graded deliverables.
- Depends on: none. `add-cost-ledger` fills the cost fields; `add-starter-collection-calibration` supplies the real measured values.
- Blocks: the collection-summary and run-details sections of `add-submission-package`.
