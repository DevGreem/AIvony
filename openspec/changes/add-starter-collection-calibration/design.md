# Design

## Context

`.ai/data/` contains the five-paper starter collection and is git-ignored. The offline suite uses `examples/mini_paper/` and `tests/fixtures/mock_responses.json`; it cannot reveal real parsing, claim-extraction, quarantine, or linter failures. The design's definition of done requires a real run, a quality score, and prompt iterations. The competition closes on 2026-12-09, so this change is time-boxed.

See `proposal.md` for motivation and `docs/design/aivony.md` “Definition of done”.

## Goals / Non-Goals

**Goals:**

- Observe the real pipeline on five papers and record what fails.
- Fix reproducible defects with synthetic regression tests.
- Produce real measurements and one real failure for the graded documents.
- Keep competition data and keys out of the repository.

**Non-Goals:**

- Adding new features or changing the policy matrix.
- Publishing competition data or full paper text.
- Overfitting the prompts to the five papers.
- Chasing optional features (vision, resolver, UI) before the core run is clean.

## Decisions

### D1. A calibration run is evidence, not a unit test

Each run gets a run ID and a report under `.ai/calibration/<run_id>/` with the command, config hash (no secrets), per-paper status, parse quality, linter findings, calls, tokens, time, and cost. The report is the source for the docs; it is never committed. The offline suite remains the only CI input.

### D2. The key is read from the environment, never printed

The run uses the provider configured in `~/.aivony/config.toml` or `AIVONY_CONFIG`; the key comes from the named environment variable. The report records only the provider/model and whether the key was present. If no key is available, the run is marked blocked and the mock path is used only to reproduce a fixture; the real-run task stays open.

### D3. Failure triage maps to a stage and a fixture

Each failure is classified as parse, ingest/quarantine, extraction, typing, review, check, synthesis, lint, or service. A reproducible failure gets a minimal synthetic fixture and a regression test. A one-off provider error is recorded but not turned into a fixture. This keeps the suite deterministic and avoids committing real paper content.

### D4. Prompt and cap changes require a measured reason

A prompt or cap change is made only when the calibration report shows a specific quality problem (for example, a claim type misclassified, a summary over 150 words, or a check ignored). The change bumps `PROMPT_VERSION`, records the score before and after, and is re-run on at least paper 01. A change that alters a policy requirement is not made here.

### D5. The report feeds the graded documents

`docs/RUN_DETAILS.md` takes the measured time/cost per paper and collection. `docs/FAILURE.md` takes one failure with its claim, locator, and decision path. `docs/QUALITY_SCORE.md` takes the paper-01 score and the prompt iterations. The docs are written in `add-submission-package`; this change only produces the evidence.

### D6. Time-box and cut order

The calibration is time-boxed. If the pipeline is not producing lint-clean dossiers, fix the core before optional features. The design's cut order (vision, native window, resolver, UI manual review, cross-platform CI) applies. A calibration that finds only optional-feature gaps is considered complete for the submission.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| Competition data leaks into a commit. | `.ai/` is ignored; the hygiene check and a final `git status` review; no full text in docs. |
| The key is printed in a log. | The report records presence only; the hygiene check scans for key-like strings. |
| A real run costs too much. | `plan` first; a per-run budget; one paper at a time for debugging; the free tier for the final run. |
| Overfitting to five papers. | Fix general failure classes, not paper-specific strings; keep the policy domain-agnostic. |
| The run exposes too many failures to fix in time. | Triage by severity; fix only submission-blocking defects; record the rest as limitations. |
| Provider variability changes the score. | Record the model version and run ID; compare scores under the same configuration. |

## Migration Plan

No schema or code migration is required beyond the fixes. The calibration reports live under `.ai/` and can be deleted after the submission; the regression tests stay. Rollback removes the fixes and fixtures if a change proves wrong.

## Open Questions

- Which provider/model will be used for the final run? This is a user/account decision, not a design change. The plan and reports record the actual choice.
- Is a provider key available in the environment? If not, the real-run tasks are blocked; the mock path is not a substitute for the definition of done.
