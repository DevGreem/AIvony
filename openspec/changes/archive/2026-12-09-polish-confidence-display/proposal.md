# Proposal

## Why

The dossier and the run index show confidence as a bare `low`, `medium`, or
`high`. The policy defines those levels as bands over a 0–100% rubric, but a
reader cannot see the width of the band or compare a `medium` result with a
`high` one without reading the policy. The UI inherits the same bare labels
because it renders the published Markdown.

The change is presentational only. The dossier schema, the policy matrix, and
the linter keep operating on the discrete levels.

## What Changes

- Add `confidence_band` and `confidence_label` presentation helpers that map
  `low`/`medium`/`high` to `0–40%`, `40–70%`, and `70–100%` and format a label
  such as `medium (40–70%)`.
- Apply the label to the Markdown dossier: the per-claim confidence column,
  every verdict's **Evidence confidence** line, and the recommendation
  confidence.
- Apply the label to the `index.md` Confidence column for the recommendation.
- State in the rendered index and in the README that the percentage is the
  policy rubric band, not a calibrated probability.
- Keep `dossier.json` unchanged: `low`, `medium`, and `high` remain the stored
  and serialized values, and the schema does not change.
- Update the committed expected Markdown, the render tests, and the end-to-end
  expectations. The expected JSON stays byte-identical.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `dossier-output`: adds a presentation requirement that rendered confidence
  carries the percentage band of the policy rubric while the canonical JSON
  keeps the enum.

## Impact

- `src/aivony/render/confidence.py` (new helper), `src/aivony/render/index.py`,
  `src/aivony/render/markdown.py`, and the `aivony.render` exports.
- `examples/expected_out/mini_paper/dossier.md` and
  `examples/expected_out/index.md`.
- `tests/test_render.py`, `tests/test_end_to_end.py`.
- `README.md` (collection-artifacts note).
- No change to the schema, the policy, the linter, the store, the CLI flags,
  the UI code, or `dossier.json`.

## Sequencing

- Depends on the wave-2 integration branch that already owns the Markdown and
  index renderers.
- Blocks: none.
