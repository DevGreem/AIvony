# Tasks

## 1. Toggle and capability

- [ ] 1.1 Add `--vision`/`--no-vision`, the manifest toggle, and the CLI text/JSON output; verify default off, explicit on, and explicit off.
- [ ] 1.2 Add the `vision` role resolution and `supports_vision` preflight check; verify a capable and an incapable provider.

## 2. Rendering

- [ ] 2.1 Implement `parse/images.py` with a figure-region render, bbox, image hash, run-local path, and bounded DPI; verify a figure, a missing region, and a page that is not fully rendered.
- [ ] 2.2 Add the image artifact layout and cleanup behavior; verify images are under the run directory and never in the dossier.

## 3. Vision stage

- [ ] 3.1 Implement `inspect/vision.py` with `VisionNeed` consumption, deduplication, and the three-call cap; verify the cap and a quarantined need.
- [ ] 3.2 Add the vision request/response schema with a bounded transcription and model version; verify a valid response and a malformed one.
- [ ] 3.3 Store the `image_transcription` span with tier `transcription`, source kind, hash, bbox, and model version; verify span round-trip and locator resolution.

## 4. Verdicts and output

- [ ] 4.1 Attach a successful transcription as evidence while preserving `vision_transcription_only`; verify a corroborated claim, a vision-only rejection, and a conflict with stronger evidence.
- [ ] 4.2 Preserve `vision_disabled` when the toggle is off and record failures without inventing a transcription; verify both branches.
- [ ] 4.3 Render a short quote and human-readable locator in the dossier; verify no image bytes or full transcription are published.
- [ ] 4.4 Verify the run log attributes image tokens to the vision role and records the model version.

## 5. Documentation and tests

- [ ] 5.1 Update `README.md` and `config.example.toml` with the toggle, capability, cost, and privacy note; verify the documented commands.
- [ ] 5.2 Add offline fixtures for a fake vision response and an image render; verify the end-to-end test passes without network access.
- [ ] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-vision-transcription --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `vision-transcription`, `model-gateway`, `cli`, and `document-parsing` main specs.
