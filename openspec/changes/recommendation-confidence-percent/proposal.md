# Proposal

## Why

The dossier and the run index show the recommendation confidence as a policy rubric
band, for example `medium (40–70%)`. The band is a predefined range, so a reader cannot
see the number the reviewer actually assigned, and the level looks like a bucket rather
than a measurement. The competition asks for a recommendation "with a confidence level";
the useful presentation is the reviewer's exact percentage with the derived level next
to it, for example `55% (medium)`. The percentage is the reviewer's confidence score, not
a calibrated probability, and the rendered index and the README say so.

The per-claim evidence confidence is a different thing. It is the evidence-strength
audit derived from the cited tier (`paper_table` → `medium`, `author_data` → `high`). It
is enforced by the linter, scored by the quality rubric, and it is the backbone of the
documented failure. It must not become a free model percentage, and it does not belong
in the reader-facing dossier either: the matrix, the tier, and the basis already carry
the evidence argument per claim.

## What Changes

- Add `confidence_percent` (integer 0–100) to `Recommendation`. The reviewer returns the
  percentage; the dossier keeps it and derives `confidence` from it: `low` 0–39,
  `medium` 40–69, `high` 70–100.
- The reviewer response uses a new `ReviewRecommendation` with
  `confidence_percent` instead of a level. The level is never chosen by the model.
- Render the recommendation in `dossier.md` and `index.md` as
  `<percent>% (<level>)`, for example `55% (medium)`. A legacy record without a
  percentage falls back to the level alone.
- Stop rendering per-claim evidence confidence in `dossier.md`: remove the
  `Confidence` column from the main-claims table and the `**Evidence confidence:**`
  line from the evidence check. Keep `evidence_confidence` and its rationale in
  `dossier.json`; keep the tier-mapping linter rule unchanged.
- Remove the recommendation-confidence rubric from the linter. The recommendation
  *decision* stays deterministic and enforced; the percentage is the reviewer's, and
  the linter only checks range, derived-level consistency, and a non-empty rationale.
- Preserve and cap the percentage when a policy pass changes the recommendation:
  synthesis, data/code checks, and the too-long path clamp it to the maximum of the
  implied level and record the clamp in metadata. The omitted-recommendation fallback
  uses a documented band midpoint and keeps the `policy_fallback` marker.
- A per-claim confidence-only synthesis change no longer recomputes the recommendation
  or regenerates the summary. This fixes the confidence-only case of
  `docs/KNOWN_BUGS.md` Bug 1 and keeps the reviewer's percentage intact.
- Bump `POLICY_VERSION`, `PROMPT_VERSION`, and the dossier `SCHEMA_VERSION` to `2`.
  No SQLite migration: recommendations are stored only in `dossier.json`.
- Update the committed examples, tests, README, quality rubric, failure report, writeup,
  video script, design document, and the OpenSpec specs.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `claim-review`: the reviewer returns a recommendation confidence percentage; the
  level is derived by the policy, not chosen by the model.
- `review-policy`: the two confidence scales are redefined; the per-claim tier mapping
  stays, the recommendation percentage replaces the ordered recommendation rubric.
- `policy-synthesis`: a confidence-only change no longer recalculates the recommendation
  or the summary; a value change preserves and caps the reviewer percentage.
- `dossier-output`: the recommendation renders as percentage plus derived level; the
  per-claim confidence is not rendered but remains in the canonical JSON; the linter
  enforces percentage, level consistency, and rationale instead of the recommendation
  rubric.

## Impact

- `src/aivony/policy.py`: percentage bands, `confidence_level`,
  `confidence_percent_cap`, `capped_recommendation_confidence`, fallback percentages,
  `POLICY_VERSION`.
- `src/aivony/types/claims.py`: `Recommendation.confidence_percent`;
  `src/aivony/types/dossier.py`: `SCHEMA_VERSION`.
- `src/aivony/review/schema.py`: `ReviewRecommendation`; `ReviewResponse.recommendation`.
- `src/aivony/review/prompt.py`: percentage instruction, `PROMPT_VERSION`.
- `src/aivony/review/reviewer.py`: mapping, fallback, and weak-contradiction cap.
- `src/aivony/review/synthesize.py`: confidence-only changes, recommendation cap,
  metadata, summary trigger.
- `src/aivony/inspect/apply.py`: recommendation cap after checks.
- `src/aivony/review/too_long.py`: percentage cap.
- `src/aivony/validate/rules.py`: recommendation percentage rules; unchanged per-claim
  tier rule; too-long cap.
- `src/aivony/render/confidence.py`, `markdown.py`, `index.py`, `__init__.py`:
  `confidence_display`, no per-claim confidence in Markdown, new index cell.
- `src/aivony/service/review_service.py`: index entry carries the percentage.
- `schemas/dossier.schema.json`, `examples/expected_out/**`.
- Tests and fixtures, including `tests/fixtures/mock_responses.json` and
  `tests/test_end_to_end.py`.
- `README.md`, `docs/QUALITY_RUBRIC.md`, `docs/FAILURE.md`, `docs/WRITEUP.md`,
  `docs/VIDEO_SCRIPT.md`, `docs/design/aivony.md`, `docs/KNOWN_BUGS.md`.
- No change to `src/aivony/ui/**` (it renders the published Markdown/JSON), the CLI
  flags, the SQLite schema, the evidence matrix, or the recommendation decision.

## Sequencing

- Supersedes the archived `polish-confidence-display` change. Its band
  requirement is now part of the main `dossier-output` spec; this change removes
  it with a REMOVED delta and adds the exact recommendation percentage
  requirement. No archive order remains.
- Depends on the wave-2 integration branch already merged into `features`.
- Blocks: none. The implementation can land independently of the UI changes.
