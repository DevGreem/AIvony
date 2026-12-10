# Design

## Context

`Confidence` is a `StrEnum` with `low`, `medium`, and `high`. The policy uses
the levels as an ordered rubric: per-claim evidence confidence is mapped from
the cited evidence tier, and recommendation confidence is the lowest matching
level after verdicts and parse quality. The linter enforces both mappings and
the JSON schema stores the enum strings.

The Markdown dossier and `index.md` are views over the canonical record. The
browser and desktop UI render those Markdown artifacts, so a change in the
renderer reaches the UI without touching `src/aivony/ui/**`.

## Goals / Non-Goals

**Goals:**

- Show every rendered confidence as a level plus its rubric band, for example
  `medium (40–70%)`.
- Use one helper and one dash convention across the dossier and the index.
- Make the rubric nature explicit so a reader does not mistake the band for a
  calibrated probability.
- Keep the stored and serialized confidence unchanged.

**Non-Goals:**

- Changing the policy mappings, thresholds, the schema, or validation.
- Adding a numeric confidence field to `dossier.json` or a CLI flag.
- Changing the UI code or the dossier/settings sections that another change
  owns.
- Re-rendering old artifacts; the new label applies to newly published runs.

## Decisions

### D1. Bands live in one presentation helper

`src/aivony/render/confidence.py` owns the mapping:

- `low` → `0–40%`
- `medium` → `40–70%`
- `high` → `70–100%`

`confidence_band` returns the range (or `None` for an unknown level) and
`confidence_label` formats `level (range)`. The dossier and the index import
the same helper, so the three bands and the en-dash cannot drift between
renderers.

### D2. The level stays visible

The label keeps the discrete level as the first token. This preserves the
policy vocabulary a reviewer already knows and makes the percentage a
qualifier, not a replacement. The dossier main-claims table, the evidence
confidence lines, the recommendation, and the index Confidence cell all use
the same format.

### D3. JSON is not a rendering target

`dossier_dict` and `dossier_json` serialize the record unchanged, so
`dossier.json` keeps `"confidence": "medium"`. The percentage is a Markdown and
UI view. This keeps the schema, the linter, the store, and every consumer that
compares enums stable.

### D4. Unknown values pass through

`confidence_label` returns an unknown string unchanged instead of raising. A
renderer must not crash on a record that validation has not seen yet; the same
principle already applies to placeholder expansion and free-value escaping.

### D5. The note is stated once per artifact

`index.md` gains one sentence in its preamble explaining the band is a rubric
range, not a calibrated probability. The README collection-artifacts section
carries the same note. The dossier adds no extra paragraph: the label itself
and the README/OpenSpec documentation are enough, which keeps the committed
dossier readable.

## Risks / Trade-offs

- A reader may still read `70–100%` as a probability. The label keeps the
  level first and both the index preamble and the README state that the range
  is the rubric band; the OpenSpec requirement makes that wording mandatory.
- An external consumer that diffs `dossier.md` sees a changed string. The
  expected artifacts and the end-to-end test are updated in the same change;
  the JSON contract is untouched.
- Adding the preamble sentence changes `index.md` for every run, including a
  single-paper run. That is intended: the explanation belongs where the column
  appears.

## Migration

No data migration. Newly rendered Markdown uses the band; existing published
Markdown keeps its old text until it is rendered again. `dossier.json` and the
schema remain at version 1.
