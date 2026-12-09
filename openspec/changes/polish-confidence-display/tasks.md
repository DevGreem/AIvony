# Tasks

## 1. Presentation helper

- [x] 1.1 Add `src/aivony/render/confidence.py` with `confidence_band` and
  `confidence_label`, mapping `low` to `0–40%`, `medium` to `40–70%`, and
  `high` to `70–100%`.
- [x] 1.2 Export both helpers from `aivony.render` and document in the module
  docstring that the bands are policy rubric ranges, not calibrated
  probabilities.
- [x] 1.3 Pass an unknown level through unchanged instead of raising.

## 2. Markdown dossier

- [x] 2.1 Render the main-claims Confidence column with `confidence_label`.
- [x] 2.2 Render each verdict's **Evidence confidence** line with the label.
- [x] 2.3 Render the recommendation **Confidence** line with the label.

## 3. Run index

- [x] 3.1 Render the recommendation Confidence cell with the label; keep `-`
  when no recommendation exists.
- [x] 3.2 State in the index preamble that the band is a rubric range, not a
  calibrated probability.

## 4. Tests and expected artifacts

- [x] 4.1 Add unit tests for the three bands, the `level (range)` format, the
  unknown passthrough, and the unchanged JSON enum.
- [x] 4.2 Assert the band appears in the rendered dossier and index tests.
- [x] 4.3 Update `examples/expected_out/mini_paper/dossier.md` and
  `examples/expected_out/index.md`; keep
  `examples/expected_out/mini_paper/dossier.json` unchanged.

## 5. Documentation

- [x] 5.1 Add the band note to the README collection-artifacts section.
- [x] 5.2 Record the change in
  `openspec/changes/polish-confidence-display/{proposal,design,tasks}.md` and
  the `dossier-output` delta.

## 6. Verification

- [x] 6.1 `uv run pytest -q` passes.
- [x] 6.2 `uv run ruff check .` and `uv run pyright` pass.
- [x] 6.3 `uv run openspec validate polish-confidence-display --strict` and
  `uv run openspec validate --all --strict` pass.
- [x] 6.4 A mock review publishes the committed `dossier.json` and
  `dossier.md`; only confidence labels and index wording change in Markdown.
