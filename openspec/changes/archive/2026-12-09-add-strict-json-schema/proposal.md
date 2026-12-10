# Proposal

## Why

The reviewer, extractor, and classifier already receive a large JSON schema in their prompt and the gateway asks for JSON object mode (`response_format={"type": "json_object"}`). That is weaker than the strict structured output some providers support (for example OpenAI-compatible `json_schema` with `strict: true`): the model can return a syntactically valid JSON object that does not match the schema, and the pipeline only finds out after the call.

Passing the actual schema to providers that support it reduces invalid responses without changing the fallback for providers that do not.

## What Changes

- Add a provider capability `supports_json_schema` (default `false`) distinct from `supports_json` (JSON object mode). A provider opts in only when its endpoint really accepts `response_format={"type": "json_schema", "json_schema": {"name": ..., "schema": ..., "strict": true}}`.
- When a request carries a `response_schema` and the resolved provider supports it, the gateway sends the strict schema form. Otherwise it keeps the current `json_object` form and the schema remains in the prompt.
- On a provider rejection that clearly indicates an unsupported response format/schema (for example HTTP 400), retry **once** with `json_object`, record the fallback and the failure class, and continue. Do not silently downgrade without an event.
- Add a preflight/`doctor` capability check for roles that are configured with `supports_json_schema`; `supports_json` remains required for any structured role.
- Keep the existing Pydantic decode/validation as the final gate in all cases.
- Document the flag and the fallback in `config.example.toml` and `README.md`.
- Add contract tests with a local OpenAI-compatible stub that capture the request body: strict when supported, `json_object` when not, and fallback on a simulated 400.

## Capabilities

### New Capabilities

- `structured-output`: the provider capability, the strict `json_schema` request, the fallback policy, and the validation contract.

### Modified Capabilities

- `model-gateway`: a structured request uses strict `json_schema` when the provider supports it, and otherwise uses `json_object` with the prompt schema.
- `cli`: `doctor` reports whether structured output is strict or JSON-object only for each required role.

## Impact

- `src/aivony/types/run.py` (`ProviderConfig.supports_json_schema`).
- `src/aivony/llm/gateway.py` (request construction and one-shot fallback), `src/aivony/llm/providers.py` (capability validation).
- `src/aivony/service/preflight.py` (`doctor`/preflight capability message).
- `config.example.toml`, `README.md`, `tests/` (contract stub), `CREDITS.md` if a provider note is added.
- No change to the dossier schema, policy matrix, or exit-code contract.
- Priority: P1; it reduces malformed-response failures but does not block the core run. It should land after the wave-1 integration because it touches `service/preflight.py`.

## Sequencing

- Priority: P1; quality/reliability improvement.
- Depends on: the wave-1 integration for `service/preflight.py`; no functional dependency on the UI, multi-PDF, or cost changes.
- Blocks: none. It can be applied as a small follow-up after the first wave is approved.
