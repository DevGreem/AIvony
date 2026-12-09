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
