# Proposal

## Why

Figure-body claims are currently `Cannot be assessed` with `vision_disabled`: the system cites a caption but cannot read the figure itself. For papers whose main result is a plot, that is a real evidence gap. Vision can transcribe the needed figure region and produce a citable span.

The design treats vision as a per-run toggle and a cut-first feature. This proposal keeps it optional and demand-driven so a run without vision stays exactly as it is today.

## What Changes

- Add `--vision` / `--no-vision`; vision is **off by default** and the choice is recorded in the run manifest and dossier metadata.
- Render only the figure regions named by the reviewer's `VisionNeed` list, at a bounded DPI, with an image hash and bounding box.
- Call the `vision` role at most three times per paper; store an `image_transcription` span with the transcription, image hash, bbox, and model version.
- Record the span as tier `transcription` with `source_kind=vision_transcription`; it can corroborate but cannot be the sole support for `Verified`.
- Check `supports_vision` at preflight; a provider without it stops before spend when vision is on.
- When vision is off or a call fails, keep the current `vision_disabled` or claim-status behavior and never invent a transcription.
- Render only short quotes and locators; images and full transcriptions stay in the run store, not in the dossier.

## Capabilities

### New Capabilities

- `vision-transcription`: the vision toggle, figure rendering, transcription spans, capability checks, caps, and the corroboration-only rule.

### Modified Capabilities

- `model-gateway`: the vision role requires `supports_vision` and returns an image transcription with provenance.
- `cli`: `review` accepts `--vision`/`--no-vision` and reports the toggle.
- `document-parsing`: figure regions can be rendered with an image hash and bbox.

## Impact

- `src/aivony/parse/images.py`, `src/aivony/inspect/vision.py`, `src/aivony/inspect/__init__.py`.
- `src/aivony/review/reviewer.py`, `src/aivony/service/review_service.py`, `src/aivony/service/preflight.py`, `src/aivony/cli/main.py`.
- `src/aivony/types/locators.py` (existing `ImageTranscription`), `src/aivony/store/migrations.py`, `src/aivony/render/markdown.py`, `src/aivony/validate/rules.py`, `tests/`, `README.md`.
- Optional runtime dependency: image rendering already has `pypdfium2`; no new required package is expected.

## Sequencing

- Priority: P1; quality improvement, cut-first per the design.
- Depends on: none. `add-cost-ledger` reports image-token cost.
- Blocks: none.
