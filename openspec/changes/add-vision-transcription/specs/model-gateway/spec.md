# Spec Delta

## ADDED Requirements

### Requirement: Vision requests carry image provenance

A vision request SHALL include the rendered image, its hash, the figure locator, and the model version in the response record. The gateway MUST reject a vision request when the role's provider does not declare `supports_vision`, and MUST NOT log or persist the image outside the local run directory.

#### Scenario: Vision request succeeds

- **WHEN** a vision call returns a transcription
- **THEN** the response records the image hash, locator, and provider-returned model version

#### Scenario: Provider lacks vision

- **WHEN** a vision role resolves to a provider without `supports_vision`
- **THEN** the call is refused before any image is sent

#### Scenario: Image logging

- **WHEN** a vision call is recorded
- **THEN** only the hash and locator appear in the call record, not the image bytes
