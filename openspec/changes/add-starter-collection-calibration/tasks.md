# Tasks

## 1. Baseline calibration run

- [ ] 1.1 Confirm a provider configuration and key are available without printing the key; run `aivony doctor` and record the result in `.ai/calibration/<run_id>/doctor.txt`.
- [ ] 1.2 Run `aivony plan .ai/data` and record per-paper inventory, missing/quarantined files, held pages, estimated calls/tokens/cost; verify no model call is made.
- [ ] 1.3 Run `aivony review .ai/data --out <run-dir>` with the real provider and record per-paper status, parse quality, linter findings, calls, tokens, time, and cost; verify the run directory is outside the git root.
- [ ] 1.4 If the key is unavailable, record the run as blocked, use the mock path only for a fixture check, and leave the real-run tasks open.

## 2. Triage and fixes

- [ ] 2.1 Classify every failure by stage (parse, ingest/quarantine, extraction, typing, review, check, synthesis, lint, service) and record it in the calibration report; verify each has a reproducible artifact or is marked one-off.
- [ ] 2.2 For each reproducible defect, add a minimal synthetic fixture and a regression test; verify the test fails before the fix and passes after.
- [ ] 2.3 Fix the defects against the existing specs; verify the offline suite, ruff, and pyright pass after each group.
- [ ] 2.4 Verify no competition data, full paper text, or key enters a tracked file; run the hygiene check and inspect `git status`.

## 3. Prompt and quality iteration

- [ ] 3.1 Score paper 01 with the seven-criteria rubric from the design (summary, claims, evidence, data/code, gaps, questions, recommendation; 1–5; threshold 4.0) before any prompt change; record the per-criterion values and average in `.ai/`.
- [ ] 3.2 Apply at least two measured prompt/cap iterations, bumping `PROMPT_VERSION`; record the reason, the diff, and the new score for each.
- [ ] 3.3 Re-run paper 01 and the full collection after the final iteration; verify the dossiers are lint-clean and the score is at or above 4.0, or record the limitation.
- [ ] 3.4 Verify the final run's time and cost fit the configured budget and the competition's practical limits.

## 4. Handoff to the submission package

- [ ] 4.1 Write the calibration report under `.ai/calibration/` with the run IDs, measurements, failures, fixes, and open issues; verify it contains no key or full paper text.
- [ ] 4.2 Hand the per-paper/collection numbers to `docs/RUN_DETAILS.md`, one failure to `docs/FAILURE.md`, and the score/iterations to `docs/QUALITY_SCORE.md`; verify each number has a source.
- [ ] 4.3 Run a final offline regression: `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, `uv run openspec validate add-starter-collection-calibration --strict`; verify all pass.

## Workflow follow-up

- Archive the change after the calibration report and the handoff are complete.
