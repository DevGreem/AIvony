# Design

## Context

`Confidence` is a `StrEnum` with `low`, `medium`, and `high`. Two different things use
it today:

- `VerdictRecord.evidence_confidence` is the per-claim evidence strength. The review
  model proposes a level, synthesis recomputes it from the cited evidence tiers
  (`independent_data`/`author_data` → `high`, `processed_data`/`paper_table` → `medium`,
  `transcription`/`none` → `low`), and the linter rejects a mismatch. It is an audit
  signal, not a calibrated probability.
- `Recommendation.confidence` is the dossier-level confidence. The model proposes a
  level, the deterministic recommendation rubric can override it, and the linter rejects
  a level that does not match the rubric.

`polish-confidence-display` added a presentation layer that renders both as
`level (band)`, for example `medium (40–70%)`. The bands are the policy rubric ranges,
not measurements. The reader sees a predefined interval instead of the number the model
assigned.

The competition asks for a recommendation "with a confidence level". The readable
artifact should show the reviewer's exact percentage and the level derived from it. The
per-claim value is not required by the competition; it is an internal evidence audit and
should not be presented as a claim-level confidence.

## Goals / Non-Goals

**Goals:**

- Show the recommendation confidence as `<percent>% (<level>)`, for example
  `55% (medium)`, in `dossier.md` and `index.md`.
- Let the reviewer choose the recommendation percentage (integer 0–100); derive the
  level in code; never let the model choose an inconsistent level.
- Keep the recommendation decision deterministic and enforced.
- Remove per-claim confidence from the rendered dossier while keeping the tier-derived
  level in `dossier.json`, the linter, the store, and the documented failure.
- Preserve the reviewer percentage through policy passes unless a policy pass changes
  the recommendation; then cap it and record the cap.
- Fix the confidence-only summary replacement (KNOWN_BUGS Bug 1) because a per-claim
  confidence normalization must not disturb the recommendation percentage or the
  summary.

**Non-Goals:**

- Adding a percentage to `evidence_confidence`.
- Changing the evidence matrix, tiers, basis codes, or `recommendation_for`.
- Changing the UI code, CLI flags, or the SQLite schema.
- Re-rendering old dossiers.
- Archiving `polish-confidence-display` or this change.

## Decisions

### D1. The recommendation percentage is the reviewer's; the level is derived

The reviewer returns `confidence_percent` as an integer 0–100. The policy derives
`confidence`:

- `low`: 0–39
- `medium`: 40–69
- `high`: 70–100

The integer ranges are disjoint. They replace the overlapping band labels
`0–40`/`40–70`/`70–100` from the previous presentation change. The model never returns a
level for the recommendation; `ReviewRecommendation` has no `confidence` field.

The percentage is the reviewer's confidence **score** on the versioned rubric, not a
calibrated probability. The index preamble and the README must say so. The level stays
next to the number so a reader can compare recommendations without treating the
percentage as a probability.

### D2. The recommendation decision stays deterministic

Only the confidence changes hands. `policy.recommendation_for` and
`validate.check_recommendation` keep enforcing Reject / Major revision / Minor revision /
Accept from the claims, verdicts, checks, and gaps. A high percentage does not rescue a
wrong decision, and a low percentage does not change it.

### D3. Per-claim evidence confidence stays tier-derived and internal

`VerdictRecord.evidence_confidence` and `evidence_confidence_rationale` stay. Synthesis
keeps recomputing the level from the cited tiers and the linter keeps rejecting a
mismatch. The Markdown dossier stops rendering the value: no `Confidence` column in the
main-claims table and no `**Evidence confidence:**` line in the evidence check. The
canonical JSON keeps it.

Reasons:

- The competition only asks for confidence on the recommendation.
- The tier mapping is an evidence-quality audit; a free percentage would make the
  linter unable to reject an overclaim.
- `docs/FAILURE.md` (the competition's documented failure) and criterion 3 of
  `docs/QUALITY_RUBRIC.md` depend on the tier mapping.
- The evidence tier and basis are already visible per claim in the dossier; a
  confidence level does not add actionable information for the reader.

### D4. Policy passes cap, never replace, the reviewer percentage

When synthesis, the data/code checks, or the too-long path change the recommendation
decision, the old level was recomputed from scratch. With a model percentage, the system
keeps the reviewer's number and clamps it to the maximum of the level implied by the new
record:

- `low` → at most 39
- `medium` → at most 69
- `high` → at most 100

If the reviewer's percentage is already below the cap it is unchanged. The cap is
recorded in metadata:

- `metadata.synthesis.recommendation_confidence =
  {"prior_percent", "new_percent", "cap"}`
- `metadata.checks.recommendation_confidence` in the inspector path.

The clamp is a policy correction of a review that violated the matrix, not a silent
rewrite of every percentage.

### D5. The omitted-recommendation fallback uses a documented midpoint

When the model omits the recommendation, the policy derives the decision and level as it
does today. The percentage uses a fixed midpoint per level: `low` 20, `medium` 55,
`high` 85. It is recorded as `recommendation_source = "policy_fallback"` and must not be
confused with a model number.

### D6. A confidence-only change is not a verdict change

Synthesis still normalizes per-claim confidence, and that normalization is recorded in
`metadata.synthesis.changed_claims` with `reason = "confidence_recomputed"`. It MUST NOT:

- recompute the recommendation decision or its percentage;
- regenerate the summary;
- set `summary_regenerated`.

The triggers become the main claim's verdict **value** change and a new missing
information gap. This keeps the reviewer percentage intact and fixes the confidence-only
case of `docs/KNOWN_BUGS.md` Bug 1. The `_CONFIDENCE_SUMMARY` template is removed; a main
value change uses `_SYNTHESIS_SUMMARY`.

### D7. Versions

- `POLICY_VERSION` → `"2"` (confidence semantics changed).
- `PROMPT_VERSION` → `"2"` (the prompt asks for a percentage).
- Dossier `SCHEMA_VERSION` → `"2"` (`Recommendation` gained a field).
- SQLite schema stays `6`: recommendations are not stored in tables; the dossier JSON is
  canonical. No migration.

### D8. Render format and legacy records

`confidence_display(percent, level)` returns:

- `-` when the level is missing;
- the level alone when the percentage is missing (a v1 dossier);
- `<percent>% (<level>)` otherwise.

`Recommendation.confidence_percent` is optional in the model so a v1 dossier can still
be read. A v2 dossier without a percentage is a linter finding.

### D9. Supersede the archived band presentation change

`polish-confidence-display` is now archived; its band requirement is part of the main
`dossier-output` spec. This change removes that requirement with a REMOVED delta and adds
the exact recommendation percentage requirement. The per-claim band disappears from the
rendered output; the JSON keeps the per-claim level as the tier-mapped audit value. There
is no archive-order dependency left.

## Risks / Trade-offs

- **Overconfidence.** A free percentage can be high when the evidence is weak. The
  decision is still deterministic; the rationale is mandatory; the per-claim tier audit
  still flags an overclaimed level. If a policy pass changes the decision, the percentage
  is capped. The linter does not reject a high percentage by itself, by design.
- **Public JSON change.** `dossier.json` gains `confidence_percent`. Consumers that diff
  the JSON byte for byte see it; the schema is regenerated and the version bumped.
- **Two changes touching confidence.** The band change is still open. The proposal and
  the archive order above prevent a requirement collision.
- **Documentation drift.** `docs/FAILURE.md` describes an old run with nine confidence
  findings (eight per-claim plus the recommendation rubric). The historical section stays
  accurate for that run; the "current tree" section and the README/quality rubric must
  describe the new behavior.
- **Old dossiers.** They keep `confidence` and no `confidence_percent`; the renderer
  falls back to the level. The linter rejects a v1 `schema_version` as it does today, so
  a v1 dossier is not revalidated under v2.

## Migration

No data migration. New runs write `confidence_percent`; old runs keep their published
artifacts. The SQLite `verdicts` table is unchanged. The dossier schema and policy
versions are bumped.

## Open Questions

None. The per-claim decision (no percentage, not rendered, kept in JSON) is recorded in
D3 and is the answer to the scope question raised before the proposal.
