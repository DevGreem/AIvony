# Tasks

## 1. Configuration and capability

- [x] 1.1 Add `ProviderConfig.supports_json_schema: bool = False` and document it in `config.example.toml`; verify an old config parses unchanged and defaults to JSON-object mode.
- [x] 1.2 Extend `validate_capabilities` and `doctor` with the strict/JSON-object mode detail; verify `supports_json = false` still fails and missing strict support does not.

## 2. Gateway request construction

- [x] 2.1 Build the strict `json_schema` response format from `request.response_schema` with a stable artifact name and `strict=true`; verify the captured request body against the schema.
- [x] 2.2 Keep `json_object` when the provider lacks strict support or the request has no schema; verify no `json_schema` field leaks.
- [x] 2.3 Include the mode in the prompt hash only when strict; verify the default JSON-object hashes and committed mock responses still match.

## 3. Fallback and audit

- [x] 3.1 Implement the narrow unsupported-format detection and exactly one `json_object` retry; verify a format 400 falls back and an unrelated 400 does not.
- [x] 3.2 Record the fallback, provider, role, failure class, and HTTP status in the call record and debug log without a key or full prompt; verify the fields.
- [x] 3.3 Verify a strict response with a missing field still fails through the existing Pydantic/invalid-response path.

## 4. Contract tests

- [x] 4.1 Add a local OpenAI-compatible stub that captures the request body; verify strict, JSON-object, no-schema, and fallback cases.
- [x] 4.2 Add a test that the strict schema object is the same one used for the prompt hash and decode; verify no mutation.
- [x] 4.3 Add a test that `doctor` reports strict and JSON-object modes per role.

## 5. Documentation and verification

- [x] 5.1 Document the flag, the fallback, and the provider caveat in `README.md`; verify the example command.
- [x] 5.2 Run `uv run pytest -q`, `uv run ruff check .`, `uv run pyright`, and `uv run openspec validate add-strict-json-schema --strict`; verify all pass.

## Workflow follow-up

- Archive the change and sync the `structured-output`, `model-gateway`, and `cli` main specs.
