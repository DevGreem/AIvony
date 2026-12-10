# Tasks

## 1. Toggle and capability

- [x] 1.1 Add `--vision`/`--no-vision`, the manifest toggle, and the CLI text/JSON output; verify default off, explicit on, and explicit off. Evidence: `cli/main.py` flags and `_run_payload`; `service/review_service.py` manifest `vision_enabled`; `tests/test_vision.py::test_cli_reports_the_vision_toggle` and `::test_service_vision_off_sends_no_image`.
- [x] 1.2 Add the `vision` role resolution and `supports_vision` preflight check; verify a capable and an incapable provider. Evidence: `service/preflight.py` `vision_available`; `review_service._preflight_vision`; `tests/test_vision.py::test_preflight_refuses_a_provider_without_supports_vision` and `::test_gateway_rejects_an_image_without_supports_vision`.

## 2. Rendering

- [x] 2.1 Implement `parse/images.py` with a figure-region render, bbox, image hash, run-local path, and bounded DPI; verify a figure, a missing region, and a page that is not fully rendered. Evidence: `parse/images.py`; `tests/test_vision.py::test_render_figure_region_is_local_and_has_provenance`, `::test_render_missing_page_returns_a_reason`, `::test_render_rejects_a_page_sized_bbox`.
- [x] 2.2 Add the image artifact layout and cleanup behavior; verify images are under the run directory and never in the dossier. Evidence: renderer writes `<run-dir>/artifacts/<paper_id>/`; `tests/test_vision.py::test_service_transcribes_figure_and_attributes_image_tokens` asserts the PNG is under the run directory and that no base64 reaches `dossier.json`; orphan artifacts stay local for audit.

## 3. Vision stage

- [x] 3.1 Implement `inspect/vision.py` with `VisionNeed` consumption, deduplication, and the three-call cap; verify the cap and a quarantined need. Evidence: `transcribe_vision_needs`; `tests/test_vision.py::test_vision_cap_and_deduplication`, `::test_quarantined_need_is_refused_before_render`.
- [x] 3.2 Add the vision request/response schema with a bounded transcription and model version; verify a valid response and a malformed one. Evidence: `VisionTranscriptionPayload`, `build_vision_request`; `tests/test_vision.py::test_malformed_vision_response_stores_no_span` and the two gateway tests.
- [x] 3.3 Store the `image_transcription` span with tier `transcription`, source kind, hash, bbox, and model version; verify span round-trip and locator resolution. Evidence: `Span` fields + `Span.to_locator()`; `tests/test_vision.py::test_image_transcription_span_round_trips_through_the_store`.

## 4. Verdicts and output

- [x] 4.1 Attach a successful transcription as evidence while preserving `vision_transcription_only`; verify a corroborated claim, a vision-only rejection, and a conflict with stronger evidence. Evidence: `reviewer.apply_vision_transcriptions`; `tests/test_vision.py::test_corroborated_claim_is_upgraded_and_lints_clean`, `::test_vision_only_support_stays_unassessable`, `::test_linter_rejects_vision_only_verified`, `::test_transcription_disagreement_keeps_stronger_evidence_and_records_a_gap`.
- [x] 4.2 Preserve `vision_disabled` when the toggle is off and record failures without inventing a transcription; verify both branches. Evidence: `_apply_vision` / `downgrade_vision_claims`; `tests/test_vision.py::test_vision_off_keeps_the_disabled_downgrade`, `::test_service_vision_failure_keeps_claims_honest`.
- [x] 4.3 Render a short quote and human-readable locator in the dossier; verify no image bytes or full transcription are published. Evidence: bounded `EvidenceRef.text` in `apply_vision_transcriptions`; existing 25-word Markdown quote cap and `locator_human` image-transcription label; `::test_service_transcribes_figure_and_attributes_image_tokens`.
- [x] 4.4 Verify the run log attributes image tokens to the vision role and records the model version. Evidence: gateway copies `usage.image_tokens` into `LLMCall`; run-log role/tokens projection is unchanged; `::test_service_transcribes_figure_and_attributes_image_tokens` asserts the vision call carries 257 image tokens and the span carries the model version.

## 5. Documentation and tests

- [x] 5.1 Update `README.md` and `config.example.toml` with the toggle, capability, cost, and privacy note; verify the documented commands. Evidence: `README.md` “Vision (opt-in)”, `config.example.toml` commented `[roles.vision]`; verified `review --mock --vision` exits 0 with the recorded fallback.
- [x] 5.2 Add offline fixtures for a fake vision response and an image render; verify the end-to-end test passes without network access. Evidence: `tests/test_vision.py` (25 tests) plus the vision-enabled reviewer recording in `tests/fixtures/mock_responses.json`; no network transport is used.
- [x] 5.3 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-vision-transcription --strict`; verify all pass. Evidence: `786 passed, 15 skipped`; ruff and pyright clean; OpenSpec change valid.

## Workflow follow-up

- Archive the change and sync the `vision-transcription`, `model-gateway`, `cli`, and `document-parsing` main specs.
