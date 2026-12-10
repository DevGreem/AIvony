# vision-transcription Specification

## Purpose
Transcribes a needed figure region with a vision model when the user enables it, and records the result as corroborating `transcription` evidence with an image hash and a locator, never as proof on its own.

## Requirements

### Requirement: Vision is an explicit per-run toggle

Vision SHALL be disabled by default. `aivony review` MUST accept `--vision` and `--no-vision`; the effective choice MUST be recorded in the run manifest and the dossier metadata. When vision is off, no image may be sent to a provider and a figure-body claim MUST be `Cannot be assessed` with `vision_disabled`.

#### Scenario: Default run

- **WHEN** the user runs `review` without a vision flag
- **THEN** no image is sent and figure-body claims record `vision_disabled`

#### Scenario: Explicit vision

- **WHEN** the user passes `--vision`
- **THEN** the manifest records the toggle and the vision stage may run

#### Scenario: Explicit refusal

- **WHEN** the user passes `--no-vision`
- **THEN** the run records the refusal and no image is sent

### Requirement: Only requested regions are rendered

The system SHALL render only the figure regions named by `VisionNeed`, at a bounded DPI, and MUST record the file, page, bounding box, image hash, and model version. It MUST NOT send a whole paper page or any quarantined region. The stage SHALL make at most three vision calls per paper.

#### Scenario: One requested figure

- **WHEN** the review returns one `VisionNeed`
- **THEN** exactly that region is rendered and sent

#### Scenario: Cap reached

- **WHEN** a paper has more than three vision needs
- **THEN** only three are transcribed and the rest are recorded as not run

#### Scenario: Quarantined region

- **WHEN** a vision need points at a quarantined page or file
- **THEN** the request is refused and no image is sent

### Requirement: The vision provider must support images

The vision role's provider MUST declare `supports_vision` when vision is enabled. A provider that lacks support MUST fail at preflight before any image or token is spent.

#### Scenario: Capable provider

- **WHEN** vision is on and the provider declares `supports_vision`
- **THEN** the stage may run

#### Scenario: Incapable provider

- **WHEN** vision is on and the provider lacks `supports_vision`
- **THEN** preflight stops with the role and capability named

### Requirement: A transcription is corroborating evidence

An image transcription SHALL be stored with tier `transcription` and `source_kind=vision_transcription`. It MUST carry the image hash, bbox, and model version. It MAY corroborate a `Verified` verdict but MUST NOT be the sole support for one; a `Verified` whose only evidence is a vision transcription MUST be rejected with `vision_transcription_only`.

#### Scenario: Corroborating transcription

- **WHEN** a vision transcription agrees with a text or data span
- **THEN** the claim may be `Verified` with both references

#### Scenario: Vision-only support

- **WHEN** the only evidence for a `Verified` claim is a vision transcription
- **THEN** the linter rejects the verdict with `vision_transcription_only`

#### Scenario: Vision-off claim

- **WHEN** vision is off and a claim needs the figure body
- **THEN** the claim is `Cannot be assessed` with `vision_disabled`

### Requirement: Vision failures are honest

A failed vision call MUST NOT produce an invented transcription. A claim that depends on it MUST keep `vision_disabled` or record `model_unavailable` as a claim status; it MUST NOT be presented as a scientific conclusion. The failure and the model version MUST be recorded.

#### Scenario: Call fails

- **WHEN** the vision call fails after retries
- **THEN** no transcription span is stored and the claim records the failure

#### Scenario: Malformed response

- **WHEN** the vision response is not a valid transcription
- **THEN** it is rejected and the claim is not upgraded

### Requirement: Dossier images and text are bounded

The dossier SHALL render only a short quote and a human-readable locator for a vision transcription. It MUST NOT embed the image or the full transcription, and MUST NOT exceed the quote cap.

#### Scenario: Rendered transcription

- **WHEN** a vision transcription is cited
- **THEN** the dossier shows a short quote and the page/figure locator

#### Scenario: Image artifact

- **WHEN** the image is stored
- **THEN** it stays under the local run directory and is not published in the dossier
