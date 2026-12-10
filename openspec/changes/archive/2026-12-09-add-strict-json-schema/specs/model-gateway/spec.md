# Spec Delta

## ADDED Requirements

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
