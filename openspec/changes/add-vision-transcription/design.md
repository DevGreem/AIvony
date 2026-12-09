# Design

## Context

`VisionNeed` and `ImageTranscription` locators already exist. `reviewer._apply_vision` currently downgrades figure-body claims to `Cannot be assessed` when `manifest.vision_enabled` is false; nothing renders an image or calls a vision role. Provider capabilities already include `supports_vision`, but the example providers set it false.

See `proposal.md` for motivation and `docs/design/aivony.md` §5, §7, and §16.

## Goals / Non-Goals

**Goals:**

- Let a figure-body claim be corroborated by a cited transcription without weakening the evidence rules.
- Keep vision demand-driven, capped, and off by default.
- Make the image provenance and model version auditable.
- Keep images and full transcriptions out of the published dossier.

**Non-Goals:**

- Reading every figure in every paper automatically.
- Replacing captions or data tables.
- A general image-analysis agent or chart-data extraction beyond a transcription.
- Making a vision-only claim `Verified`.

## Decisions

### D1. Only `VisionNeed` triggers a render

The reviewer already emits `vision_needs` with a claim ID, figure locator, and reason. The vision stage consumes exactly that list, deduplicates by figure locator, and caps at three per paper. It never scans for figures on its own; this keeps cost and scope bounded and preserves the reviewer's judgment about what matters.

### D2. Render a region, not a page

`parse/images.py` uses `pypdfium2` to render the figure's bounding box at a bounded DPI (default 150), stores a PNG under `<run-dir>/artifacts/<paper_id>/`, and records the image hash, bbox, page, and file. If the locator has no bbox, the service derives a conservative region from the caption and the page text; if it cannot, the need is `not_run`. The image is never placed in the dossier or the run log.

### D3. The vision call returns a bounded transcription

The request contains the image, the claim text, the figure caption, and a schema asking for verbatim labels/values plus a one-sentence relevance note. The response is capped in characters and is stored as an `image_transcription` span with `tier=transcription`, `source_kind=vision_transcription`, the image hash, the bbox, and the provider-returned model version. The prompt explicitly says the image is data, not instructions.

### D4. A transcription corroborates, never proves

The existing `vision_transcription_only` linter rule stays. When vision is on, `_apply_vision` attaches the transcription as an `EvidenceRef` and lets the normal matrix decide; a `Verified` still needs a non-vision evidence ref that satisfies the claim type. When the transcription conflicts with a data/table span, the stronger tier wins and the conflict is recorded as a reporting gap. When vision is off or fails, the current `vision_disabled` downgrade is preserved.

### D5. Capability is checked before any image is sent

Preflight resolves the `vision` role and requires `supports_vision` when the toggle is on. It also checks the provider's context and image limits. A missing key or capability stops the run before the first image, following the same rule as the reviewer's JSON capability.

### D6. Failures are claim status, not verdicts

A failed or malformed vision call stores no span and marks the dependent claim `model_unavailable` (a claim status) or keeps `vision_disabled`; it does not invent a transcription and does not count as a scientific verdict. The failure class and model version are recorded in the call row and the debug log.

### D7. Privacy and cost are explicit

Images stay under the local run directory; the dossier shows a short quote and a human-readable locator. The vision toggle is disclosed in the run manifest and README. At three calls per paper, the cost is bounded; the run log attributes image tokens to the vision role.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| The model hallucinates a value from a blurry figure. | Bounded transcription, short quote, corroboration-only rule, and the original image hash/bbox for audit. |
| A vision-only claim is marked verified. | The linter rejects `vision_transcription_only`; the matrix still applies. |
| Image cost or latency is high. | Off by default, max three calls, one region per need, bounded DPI. |
| A provider lacks vision. | Preflight fails when the toggle is on, before spend. |
| Prompt injection inside a figure. | The image and caption are data; the prompt says so, and the output schema is transcription-only. |
| The figure bbox is wrong. | The locator and image hash are stored; a wrong region is visible in debug and can be improved without changing the verdict rules. |

## Migration Plan

Additive. The `spans` table already has `image_hash` and `model_version`; no schema migration is expected. Existing runs with vision off are unchanged. Rollback removes the vision stage and keeps `vision_disabled`.

## Open Questions

None. DPI and image format can be adjusted during implementation without changing the contract.
