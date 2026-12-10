# Proposal

## Why

The project's definition of done requires a real run over the five-paper starter collection, a scored quality rubric, and at least two prompt iterations. The current offline suite exercises only the synthetic fixture, so real-paper failures in parsing, quarantine, claim extraction, checks, or the linter have not been observed. A judging collection may expose the same classes of failure.

This is a calibration and hardening change, not a new feature. It validates the existing specs against real papers and fixes defects it finds; any new externally visible behavior needs its own change.

## What Changes

- Run `plan` and `review` on the local, git-ignored `.ai/data/` starter collection with a configured provider, collecting per-paper status, parse quality, linter findings, call counts, tokens, time, and cost.
- Triage the failures by stage and add a minimal synthetic regression fixture for each reproducible defect; never commit competition data or a key.
- Fix defects against the existing specs and add tests; do not change the policy matrix or the dossier schema without a separate change.
- Tune prompts, caps, and thresholds only when the measured output justifies it; record the prompt version and the before/after score.
- Score paper 01 with the seven-criteria rubric from the design, iterate at least twice, and record the result.
- Write a calibration report under `.ai/` (git-ignored) with the run IDs, measurements, failures, fixes, and open issues; feed the real numbers to `docs/RUN_DETAILS.md` and one real failure to `docs/FAILURE.md`.
- Verify the repository still passes the offline suite, ruff, pyright, hygiene, and OpenSpec validation.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

None. This change validates and hardens the existing behavior; it does not change a requirement. The `.openspec.yaml` sets `skip_specs: true` for that reason.

## Impact

- `tests/` (new synthetic regression fixtures), `scripts/` (a calibration report helper if useful), and the prompt/cap constants touched by a measured fix.
- `.ai/` local calibration reports and `.ai/data/` input only; both are git-ignored.
- `docs/RUN_DETAILS.md`, `docs/FAILURE.md`, and `docs/QUALITY_SCORE.md` receive real measurements; the docs themselves belong to `add-submission-package`.
- No competition data, key, or full paper text enters the repository.
- Requires a configured provider key in the environment; if no key is available, the run is recorded as blocked and the mock path is used only for regression.

## Sequencing

- Priority: P0; it is the definition-of-done run.
- Depends on: a configured provider key. Benefits from `add-collection-artifacts`, `add-cost-ledger`, `add-deterministic-data-checks`, and `add-multi-pdf-support`.
- Blocks: the real failure, run details, and quality score in `add-submission-package`.
