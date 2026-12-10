# model-gateway Specification

## Purpose
Provides one auditable path from pipeline roles to external language models, with environment-based keys, normalized responses, and a deterministic offline double.

## Requirements

### Requirement: Providers and roles resolve by a fixed precedence

The system SHALL configure named providers and named roles, each role mapping to a provider and an optional model override. A role's effective provider MUST resolve from an explicit override, then the role, then the default provider, then the environment.

#### Scenario: Role override wins

- **WHEN** the reviewer role names provider B and the default provider is A
- **THEN** reviewer calls use provider B

#### Scenario: Missing provider for a required role

- **WHEN** a role needed by the run has no provider
- **THEN** preflight stops with the role name and exit code 2

### Requirement: Keys come from the environment only

Provider keys SHALL be read from environment variables named by configuration. Keys MUST NOT be written to config files, the repository, logs, call records, or dossiers. A missing key for a required role MUST stop the run before any model call.

#### Scenario: Missing key

- **WHEN** the environment variable for a required provider is absent
- **THEN** preflight fails with an actionable message and no model call is made

#### Scenario: Key redaction

- **WHEN** a call fails and its record is written
- **THEN** the record contains no key material

### Requirement: There is one completion path

All model calls SHALL pass through one completion path using an OpenAI-compatible endpoint. A response MUST normalize the text or structured output, token usage, finish reason, provider-returned model version, and latency.

#### Scenario: Text completion

- **WHEN** a role requests text
- **THEN** the caller receives the text, usage, finish reason, and model version

#### Scenario: Structured completion

- **WHEN** a role requests JSON output
- **THEN** the response is parsed and validated before the caller sees it

### Requirement: Capabilities are checked before spend

Each provider SHALL declare whether it supports JSON output and its maximum context. A role that needs a capability the provider lacks MUST fail at preflight, not mid-run.

#### Scenario: Provider lacks JSON support

- **WHEN** the reviewer role requires JSON output and its provider does not support it
- **THEN** preflight fails with an actionable message before any tokens are spent

#### Scenario: Context limit is exceeded

- **WHEN** the assembled request exceeds the provider's maximum context
- **THEN** the run reports a too-long condition before spending on that paper

### Requirement: Every attempt produces a call record

The gateway SHALL record one row per attempt with the role, provider, configured model, provider-returned version, prompt hash, token categories, finish reason, failure class when applicable, latency, and retry count. It MUST NOT record the full prompt or key.

#### Scenario: Successful call

- **WHEN** a model call succeeds
- **THEN** a call record contains the role, provider, model, token counts, and latency

#### Scenario: Failed call

- **WHEN** a model call fails
- **THEN** a call record contains the failure class, HTTP status when present, and retry count

### Requirement: The mock is deterministic and offline

The test double SHALL return recorded responses keyed by prompt hash, MUST make no network request, and MUST support a strict mode that fails on an unrecorded prompt.

#### Scenario: Recorded prompt in strict mode

- **WHEN** the mock receives a prompt with a recorded response
- **THEN** it returns that response without network access

#### Scenario: Unrecorded prompt in strict mode

- **WHEN** the mock receives a prompt with no recorded response in strict mode
- **THEN** the test fails with the prompt hash

### Requirement: Quarantined text never reaches the gateway

The gateway SHALL reject a request that contains text from a quarantined span and MUST NOT log prompt content. Only the prompt hash SHALL be retained.

#### Scenario: A request carries quarantined text

- **WHEN** a caller submits a prompt containing a quarantined span
- **THEN** the gateway refuses the request before any network call

#### Scenario: Prompt logging

- **WHEN** a request is recorded or logged
- **THEN** only the prompt hash appears, not the prompt text

### Requirement: Structured requests use strict schema when available

When a request carries a `response_schema` and the resolved provider declares `supports_json_schema`, the gateway SHALL send the strict `json_schema` response format with the generated schema, a stable name, and `strict = true`. Otherwise it SHALL keep the existing `json_object` format. A provider rejection of the strict format SHALL trigger exactly one `json_object` retry and a recorded fallback.

#### Scenario: Strict-capable provider

- **WHEN** a structured request resolves to a provider with `supports_json_schema = true`
- **THEN** the request body contains the strict schema form

#### Scenario: JSON-object provider

- **WHEN** a structured request resolves to a provider without strict support
- **THEN** the request body contains `json_object` and no `json_schema` field

#### Scenario: Rejected strict format

- **WHEN** the provider rejects the strict format
- **THEN** exactly one fallback request is made and the call record marks it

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

### Requirement: Cache hits are recorded without a provider request

A cache hit SHALL return the recorded normalized response and SHALL be recorded in the call record with zero provider cost, a hit flag, and the original model version. The gateway MUST NOT send a request for a hit. A cache miss SHALL write the response atomically after success.

#### Scenario: Hit

- **WHEN** a prompt hash is already cached
- **THEN** the response is returned and the call record marks a hit

#### Scenario: Miss

- **WHEN** a prompt hash is new
- **THEN** the provider is called and the response is cached

#### Scenario: Corrupt cache entry

- **WHEN** a cache entry cannot be decoded
- **THEN** it is treated as a miss and the bad entry is replaced

### Requirement: Tool capability is checked before an agentic call

A role that needs tool calling SHALL require `supports_tools` on its provider. The check MUST happen at preflight, before the first inspector call. A provider without tool support MUST either use the deterministic fallback or stop with an actionable message.

#### Scenario: Tool-capable provider

- **WHEN** the inspector role resolves to a provider with `supports_tools = true`
- **THEN** the inspector loop is allowed

#### Scenario: Tool-incapable provider

- **WHEN** the inspector role resolves to a provider without tool support
- **THEN** preflight reports the limitation and no inspector token is spent

#### Scenario: Deterministic fallback

- **WHEN** the provider lacks tool support but a deterministic check applies
- **THEN** the deterministic check runs and the dossier does not claim an agentic check

### Requirement: The quarantine guard is armed with run hashes

The gateway SHALL accept a set of quarantine hashes and redacted texts for the active run. It MUST reject a request that contains a registered quarantine body before any network call, and MUST record only a hash or generic reason for the refusal. When no set is registered, the guard MUST fail closed for any request that carries an explicit quarantine marker.

#### Scenario: Registered body

- **WHEN** the pipeline registers a quarantined body and a request contains it
- **THEN** the gateway refuses the request and makes no network call

#### Scenario: Visible text only

- **WHEN** a request contains no registered body
- **THEN** the gateway allows it

#### Scenario: No body in the record

- **WHEN** the refusal is recorded
- **THEN** the record contains no quarantine body text
