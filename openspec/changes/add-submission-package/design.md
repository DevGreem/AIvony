# Design

## Context

The repository already has `README.md`, `docs/design/aivony.md`, `CREDITS.md`, and `docs/competition/deliverables.md`. The missing pieces are the graded submission artifacts: a real failure, run details, a quality rubric/score, a writeup, and a video script. `docs/competition/deliverables.md` is the source of truth for what the judge sees.

See `proposal.md` for motivation.

## Goals / Non-Goals

**Goals:**

- Produce every graded document from real run artifacts, not from invented numbers.
- Make the README the single entry point for a judge.
- Keep competition data and keys out of every document.
- Leave a repeatable checklist for the final submission.

**Non-Goals:**

- Changing the pipeline or the dossier schema.
- Recording the video itself; the script and shot list are the deliverable here.
- A marketing site or a separate documentation generator.
- Publishing the starter collection or a full paper text.

## Decisions

### D1. Documents are generated from artifacts, then edited for prose

The run log, index, dossiers, and debug log are the source for `RUN_DETAILS.md`, `QUALITY_SCORE.md`, and `FAILURE.md`. The author writes the prose, but every number and locator must be traceable to a run artifact. If a number is unavailable, the document says so. This follows the same rule as the dossiers: no invented evidence.

### D2. The failure is chosen for diagnostic value

The best failure is a wrong or overconfident verdict with a clear decision path, not a crash. The report records the claim, the selected evidence, the verdict, the policy/check that should have caught it, the root cause, and the fix or workaround. A linter rejection with `validation.json` is also acceptable if it shows a real model failure. The report uses short quotes and locators only.

### D3. Run details separate measured and estimated values

Per-paper time and cost come from the run log. The collection total is the sum of the paper rows, not a hand-added number. Free-tier and paid-equivalent costs are separate. Hardware and the exact command are included so a judge can reproduce the scale. If a model is unpriced, the value is `unavailable`.

### D4. The quality rubric is scored on paper 01

The seven criteria come from the design. Each is scored 1–5 with a one-sentence justification. The threshold is a 4.0 average. The score file records the run ID, the prompt version, the score, and what changed. At least two prompt iterations are recorded, as the design's definition of done requires.

### D5. The writeup and video script are templates with real links

`WRITEUP.md` follows the competition disclosures: models, versions, providers, time/cost, failure, repo, video, data use, limitations. `VIDEO_SCRIPT.md` is a shot list with a short narration: the problem, one dossier, the quarantine boundary, the linter, and the run details. Placeholder links are marked `TODO` until the video and final commit exist; the checklist catches them.

### D6. The README is reorganized for a judge

The README starts with the pitch and status, then install, the offline mock quickstart, the real-provider path, the output tree, the measured run, environment variables, limitations, and links. It keeps the commands executable from a clean clone. Long design material stays in `docs/design/aivony.md`.

### D7. The checklist is executable where possible

The checklist is a Markdown list plus the existing hygiene script. The hygiene script already checks tracked PDFs, workbooks, `.ai/data/`, and size caps; the checklist adds link resolution, key scanning, the clean-clone command, and the final commit hash. A small `scripts/check_submission.py` may automate the mechanical parts; it must not publish or modify data.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A document drifts from the code. | Generate numbers from the run log; link the exact run and commit. |
| A failure report embeds too much paper text. | Short quotes and locators only; the hygiene check scans for large excerpts. |
| A cost or time number is invented. | Use the run log; mark unavailable. |
| The video link is missing at submission. | Checklist item with a hard fail; the writeup marks placeholders. |
| The checklist itself is stale. | Keep it short and tie it to the hygiene script and the CI commands. |

## Migration Plan

Documentation-only. No code or schema migration. Rollback removes the new docs and restores the README; the repository remains runnable.

## Open Questions

- The video hosting link and the final commit hash are unknown until the end. They are explicit placeholders with a checklist item, not a design ambiguity.
