# Proposal

## Why

The competition judges a public repository and a Kaggle Writeup, and it explicitly requires a project document, one documented failure, run details (models, versions, time, cost), and a video. The repository has a design document and a README, but no failure report, no run details, no quality rubric/score, no writeup draft, and no video script. Those are graded deliverables, not polish.

## What Changes

- Add `docs/FAILURE.md`: one real failure from a run, with the claim, locator, what the system did, the decision path, the root cause, and the fix or workaround. Short quotes only.
- Add `docs/RUN_DETAILS.md`: models, versions, providers, role assignment, per-paper and collection time and cost, free-tier and paid-equivalent values, hardware, and the exact command.
- Add `docs/QUALITY_RUBRIC.md` and `docs/QUALITY_SCORE.md`: seven criteria scored 1–5, threshold 4.0, the paper-01 score, and the prompt iterations.
- Add `docs/WRITEUP.md`: the Kaggle writeup draft with the repository, video, failure, models, providers, time/cost, data-use, and limitations.
- Add `docs/VIDEO_SCRIPT.md`: a shot list/script that shows the problem, one dossier, the quarantine boundary, the linter, and the run details.
- Finalize the README for a judge: current status, clean-clone quickstart, real-provider run, output tree, measured run, environment variables, limitations, and links.
- Update `CREDITS.md` with every dependency, model provider, reused code/data, and the competition data credit.
- Add a submission checklist that verifies the public repository contains no key or competition data and that every required link resolves.

## Capabilities

### New Capabilities

- `submission-package`: the required public documents, the documented failure, run details, quality rubric/score, writeup, video script, and the submission checklist.

### Modified Capabilities

None. The README contract in `repository-hygiene` is unchanged; this change adds the graded documents around it.

## Impact

- `docs/FAILURE.md`, `docs/RUN_DETAILS.md`, `docs/QUALITY_RUBRIC.md`, `docs/QUALITY_SCORE.md`, `docs/WRITEUP.md`, `docs/VIDEO_SCRIPT.md`.
- `README.md`, `CREDITS.md`, and a submission checklist (repository root or `docs/SUBMISSION.md`).
- No production code or dependency change.
- Depends on `add-starter-collection-calibration` for real per-paper numbers and at least one real failure; the docs must not invent them.

## Sequencing

- Priority: P0; these are graded deliverables.
- Depends on: `add-starter-collection-calibration` for real numbers and a real failure; `add-collection-artifacts` and `add-cost-ledger` for run details.
- Blocks: the final submission.
