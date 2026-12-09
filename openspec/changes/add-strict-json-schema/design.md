# Design

## Context

`LLMRequest.response_schema` already carries the Pydantic-generated schema and the prompt embeds it. `OpenAICompatibleClient._create_completion` sends `ResponseFormatJSONObject(type="json_object")` whenever a schema is present. `ProviderConfig.supports_json` only gates JSON object mode; `validate_capabilities` checks it but knows nothing about strict schemas. The response is decoded and validated against Pydantic after the call.

See `proposal.md` for motivation and the OpenAI-compatible structured-output contract.

## Goals / Non-Goals

**Goals:**

- Use the provider's strict schema mode when it is explicitly enabled.
- Keep the current JSON-object path for every other provider and configuration.
- Fall back once on a clear unsupported-format rejection.
- Keep Pydantic validation as the final gate.
- Keep the committed mock responses valid in the default mode.

**Non-Goals:**

- Rewriting the generated schemas to fit a provider's subset.
- Probing strict support with a paid call in `doctor`.
- Per-role schema overrides.
- Streaming or partial JSON repair.
- Changing the review prompt or the dossier schema.

## Decisions

### D1. A separate capability flag with a safe default

`ProviderConfig` gains `supports_json_schema: bool = False`. `supports_json` remains required for any structured role. This is deliberately opt-in: many OpenAI-compatible endpoints accept `json_object` but reject `json_schema`, and a wrong default would break existing configurations and tests.

Alternative considered: infer strict support from the base URL or model name. Rejected because routers and proxies vary, and an inference error would fail a real run.

### D2. The strict payload is the generated schema, unmodified

When a request has a schema and the provider is strict-capable, the gateway sends:

```json
{
  "response_format": {
    "type": "json_schema",
    "json_schema": {
      "name": "aivony_review_response",
      "schema": "<the exact request.response_schema>",
      "strict": true
    }
  }
}
```

The name is stable per artifact (for example `aivony_review_response`, `aivony_claim_extraction`). The schema object is the same one used for the prompt hash and the Pydantic decode; it is not trimmed or merged. If a provider rejects unsupported keywords, the fallback handles it; silently rewriting the schema would make the prompt and the response format disagree.

### D3. Fallback is narrow and one-shot

The gateway retries in `json_object` mode only when the provider's error clearly refers to the response format/schema (message or code contains `response_format`, `json_schema`, `structured output`, or `schema` together with `unsupported`, `invalid`, or `not supported`). An unrelated 400 (bad model, bad content, context length) is not a format rejection and must fail normally. There is at most one fallback attempt per request; the call record and debug log mark the fallback and the failure class.

This avoids masking a real prompt or credential error as a "schema problem".

### D4. The prompt hash includes the mode only when strict

The existing mock responses are keyed by prompt hash. In the default `json_object` mode, the hash payload stays exactly as today so the committed fixtures keep working. When strict mode is enabled, the hash includes the effective mode (`json_schema`) so a strict response cannot collide with an older JSON-object recording. This is a deliberate compatibility choice: changing the strict path does not invalidate the default fixtures, and a strict run is visibly a different request.

### D5. Capability validation and `doctor`

`validate_capabilities` keeps failing when `supports_json` is false. It adds an informational detail when strict support is absent: the role will use JSON-object mode. `doctor` reports the mode per required role; it does not make a paid strict probe. A provider that claims strict support but rejects it is discovered at runtime and the fallback is recorded; the operator can then turn the flag off.

### D6. Pydantic remains the final gate

Strict mode is a request-side improvement, not a replacement for validation. `_decode`/the Pydantic model still validates every response. A strict response with a missing field fails exactly like a JSON-object mismatch, with the existing invalid-response error and call record.

### D7. Tests use a local stub

The contract tests run against a local OpenAI-compatible stub or an `httpx.MockTransport` that captures the request body. They assert:

- strict payload when `supports_json_schema = true`;
- `json_object` and no `json_schema` when false;
- one fallback on a simulated unsupported-format 400;
- no fallback on an unrelated 400;
- the fallback is recorded and no key/prompt is logged;
- Pydantic validation still rejects an invalid response in both modes.

## Risks / Trade-offs

| Risk | Mitigation |
| --- | --- |
| A provider advertises strict support but rejects the generated schema. | One-shot fallback, recorded; operator disables the flag. |
| The generated schema uses a keyword the provider's strict mode does not support. | Do not rewrite it; fall back and report the provider. |
| A fallback masks a real request error. | Narrow detection; unrelated 400s fail normally. |
| Strict mode changes the prompt hash and invalidates mock responses. | Include the mode only when strict; default hashes stay stable. |
| Strict mode increases request size. | Schema is already in the prompt; the provider handles its own limits; fallback on rejection. |
| Provider differences make a single name/schema shape fail. | Stable artifact names and a per-provider flag; no global assumption. |

## Migration Plan

Additive. Existing configurations default to `supports_json_schema = false`, so behavior is unchanged. Enable it per provider after a manual check. Rollback removes the flag and the strict branch; the JSON-object path and prompts are unchanged.

## Open Questions

None. The exact error strings for fallback detection can be extended as providers are tested; that does not change the contract.
