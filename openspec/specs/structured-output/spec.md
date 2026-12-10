# structured-output Specification

## Purpose
Lets a structured model call carry the actual JSON Schema to providers that support strict structured output, while keeping a deterministic JSON-object fallback for providers that do not.

## Requirements

### Requirement: Strict schema support is an explicit provider capability

The configuration SHALL expose a `supports_json_schema` flag independent of `supports_json`. It MUST default to false, and a provider MUST be treated as strict-capable only when the operator sets it true after confirming the endpoint accepts the strict `json_schema` response format.

#### Scenario: Provider opts in

- **WHEN** a provider is configured with `supports_json_schema = true`
- **THEN** structured requests to that provider use the strict schema form

#### Scenario: Provider does not opt in

- **WHEN** a provider has `supports_json_schema = false` or omits it
- **THEN** structured requests keep the `json_object` form and the schema stays in the prompt

#### Scenario: Legacy configuration

- **WHEN** an existing configuration has only `supports_json`
- **THEN** it continues to work in JSON-object mode without sending an unsupported field

### Requirement: The strict request carries the generated schema

When a request has a `response_schema` and the resolved provider is strict-capable, the gateway SHALL send `response_format` with `type = "json_schema"`, a stable schema name, the exact generated schema, and `strict = true`. It MUST NOT silently drop required keywords, merge schemas, or replace the schema with a hand-written subset.

#### Scenario: Review request

- **WHEN** the reviewer role uses a strict-capable provider
- **THEN** the request body contains the generated `ReviewResponse` schema with `strict=true`

#### Scenario: No schema

- **WHEN** a request has no `response_schema`
- **THEN** no response-format field is sent

#### Scenario: Schema is not mutated

- **WHEN** the strict request is assembled
- **THEN** the schema sent is the same object used for prompt hashing and decoding

### Requirement: Unsupported strict schemas fall back once

If the provider rejects the strict response format or schema (for example HTTP 400 with an unsupported-format error), the gateway SHALL retry the same request once in `json_object` mode, record the fallback and the failure class, and continue. It MUST NOT silently downgrade before the provider answers, and it MUST NOT retry more than once for the same request.

#### Scenario: Provider rejects the strict format

- **WHEN** a strict request returns an unsupported response-format error
- **THEN** one `json_object` retry is made and the fallback is visible in the call record

#### Scenario: Retry also fails

- **WHEN** the fallback request also fails
- **THEN** the normal failure path is used and no third attempt is made

#### Scenario: Misconfiguration

- **WHEN** a provider claims strict support but rejects every strict request
- **THEN** the run records the fallback and the `doctor` output names the provider/role so the operator can disable the flag

### Requirement: Validation remains the final gate

Every structured response SHALL still be decoded and validated against the Pydantic model, regardless of strict or JSON-object mode. A strict response that does not match the model MUST fail exactly like a JSON-object mismatch; strict mode MUST NOT bypass the existing error handling.

#### Scenario: Strict response missing a field

- **WHEN** the provider returns JSON that violates the schema
- **THEN** the existing invalid-response failure is raised

#### Scenario: Valid strict response

- **WHEN** the provider returns a schema-valid response
- **THEN** the caller receives the decoded model

### Requirement: The mode is visible before spend

`doctor` and preflight SHALL report, for each required role, whether structured output is strict or JSON-object only. A role whose provider lacks `supports_json` MUST still fail preflight; a role whose provider lacks strict support MUST be reported as JSON-object mode, not as a failure.

#### Scenario: Strict role

- **WHEN** doctor checks a role with strict support
- **THEN** the detail says the mode is strict

#### Scenario: JSON-object role

- **WHEN** doctor checks a role without strict support
- **THEN** the detail says JSON-object mode and the run is still allowed

#### Scenario: No JSON support at all

- **WHEN** a required role's provider has `supports_json = false`
- **THEN** preflight fails as before

### Requirement: The fallback is auditable

The call record and debug log SHALL record that a strict request fell back, the provider and role, the failure class, and the HTTP status when present. They MUST NOT record the full prompt or a key.

#### Scenario: Fallback record

- **WHEN** a strict request falls back
- **THEN** the call record marks the fallback and its reason

#### Scenario: No secret

- **WHEN** the fallback is recorded
- **THEN** no key or full prompt is present
