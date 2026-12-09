# Tasks

## 1. Evidence and failure

- [ ] 1.1 Select one real failure from a calibration run and write `docs/FAILURE.md` with claim, locator, decision path, root cause, and fix; verify every reference against the run artifacts.
- [ ] 1.2 Extract the per-paper and collection numbers from the run log and write `docs/RUN_DETAILS.md`; verify free and paid costs, time, models, providers, hardware, and command.
- [ ] 1.3 Verify neither document contains a full paper, a competition data file, or a key.

## 2. Quality

- [ ] 2.1 Write `docs/QUALITY_RUBRIC.md` with the seven criteria, 1–5 descriptors, and the 4.0 threshold; verify each criterion is scorable.
- [ ] 2.2 Score paper 01 and write `docs/QUALITY_SCORE.md` with the run ID, per-criterion values, average, and at least two prompt iterations; verify the score is reproducible from the dossier.
- [ ] 2.3 If a score is below 4.0, record the prompt change and re-score; verify the final score and the diff are documented.

## 3. Writeup and video

- [ ] 3.1 Write `docs/WRITEUP.md` with every required disclosure and a `TODO`-marked video link; verify the competition checklist against `docs/competition/deliverables.md`.
- [ ] 3.2 Write `docs/VIDEO_SCRIPT.md` with the problem, dossier, quarantine, linter, and run-details shots; verify the script can be followed in a short recording.
- [ ] 3.3 Record the video, upload it, and replace the `TODO` links in the writeup and README; verify both links resolve.

## 4. README and credits

- [ ] 4.1 Reorganize `README.md` for a judge with status, install, both quickstarts, output tree, measured run, environment variables, limitations, and links; verify the offline quickstart from a clean clone.
- [ ] 4.2 Update `CREDITS.md` with every dependency, model provider, reused code/data, and the competition data credit; verify the list matches `pyproject.toml` and the actual providers.
- [ ] 4.3 Verify no key, competition data, or oversized non-fixture file is tracked.

## 5. Submission checklist

- [ ] 5.1 Add `docs/SUBMISSION.md` (or a root checklist) covering public repo, no secrets/data, clean-clone commands, failure, run details, quality score, writeup, video, model disclosures, and final commit; verify each item has a pass/fail and remediation.
- [ ] 5.2 Add or extend a script to check links, tracked keys/data, and the final commit; verify it passes on the submission commit.
- [ ] 5.3 Run the full checklist, `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, `uv run openspec validate add-submission-package --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `submission-package` main spec.
