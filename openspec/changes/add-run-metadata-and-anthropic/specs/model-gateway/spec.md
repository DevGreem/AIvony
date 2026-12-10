# Spec Delta

## MODIFIED Requirements

### Requirement: There is one completion path

All model calls SHALL pass through one completion path. A provider SHALL declare
its wire format: an OpenAI-compatible `POST /chat/completions` endpoint
(`api_format = "openai"`, the default) or an Anthropic-compatible
`POST /messages` endpoint (`api_format = "anthropic"`). Both formats MUST
normalize text or structured output, token usage, finish reason,
provider-returned model version, and latency into the same call record, with the
same cache, limiter, cost, retry cap, and one record per attempt.

#### Scenario: Text completion

- **WHEN** a role requests text
- **THEN** the caller receives the text, usage, finish reason, and model version

#### Scenario: Structured completion

- **WHEN** a role requests JSON output
- **THEN** the response is parsed and validated before the caller sees it

#### Scenario: Anthropic text completion

- **WHEN** a role requests text from an `anthropic` provider
- **THEN** the Messages API response is normalized into the same fields

#### Scenario: Anthropic structured completion

- **WHEN** a role requests JSON output from an `anthropic` provider
- **THEN** the concatenated text content is parsed as a JSON object

## ADDED Requirements

### Requirement: Anthropic-compatible providers use the Messages API

A provider with `api_format = "anthropic"` SHALL call
`POST {base_url}/messages`, where `base_url` includes the version segment, with
the `x-api-key` and `anthropic-version: 2023-06-01` headers.

#### Scenario: Official endpoint

- **WHEN** `base_url` is `https://api.anthropic.com/v1`
- **THEN** the client posts to `https://api.anthropic.com/v1/messages`

#### Scenario: Authentication failure

- **WHEN** the endpoint returns 401
- **THEN** the attempt is recorded with the authentication failure class and no
  response body is copied into the error

#### Scenario: Rate limit

- **WHEN** the endpoint returns 429 with `Retry-After`
- **THEN** the gateway applies the same retry cap as the OpenAI path and records
  each attempt

### Requirement: Anthropic requests map system, text, and image content

The request SHALL send the model, a required `max_tokens`, the temperature, all
system messages joined into the top-level `system` field, and only
user/assistant messages. An image MUST be sent as a base64 content block
followed by the text block.

#### Scenario: Vision request

- **WHEN** the vision role uses an Anthropic provider with `supports_vision=true`
- **THEN** the image is sent as a base64 block and the normalized response is
  returned without recording the image bytes

#### Scenario: System prompt

- **WHEN** the request has one or more system messages
- **THEN** they are joined into `system` and removed from `messages`

#### Scenario: Token cap

- **WHEN** the request sets an output cap
- **THEN** `max_tokens` uses it, otherwise the provider cap, otherwise 4096

### Requirement: Anthropic responses normalize into the call record

The Anthropic response SHALL concatenate its `text` content blocks and map
`input_tokens`, `output_tokens`, and `cache_read_input_tokens` to the normalized
usage. Prompt tokens MUST include `input_tokens` plus the cache-read and
cache-creation counts, and cached tokens MUST be the cache-read count, so
`cached_tokens` never exceeds `prompt_tokens`. It MUST use the response `model`
as the provider version and `stop_reason` as the finish reason. A `tool_use`
block MUST fail as unsupported tools.

#### Scenario: Usage mapping

- **WHEN** the response reports input, output, and cache-read tokens
- **THEN** the call record carries them in the prompt, output, and cached fields

#### Scenario: Tool block

- **WHEN** the model returns a `tool_use` block
- **THEN** the call fails as unsupported tools without a partial response

### Requirement: Unsupported Anthropic capabilities fail at preflight

Capability validation SHALL reject an `anthropic` provider that declares
`supports_json = false`, `supports_json_schema = true`, or
`supports_tools = true`. A tool request that reaches the transport MUST fail
before the network call and MUST record the attempt as unsupported tools.

#### Scenario: Tools declared

- **WHEN** an `anthropic` provider sets `supports_tools = true`
- **THEN** `doctor` and `review` stop with an actionable message naming the
  provider and the unsupported capability

#### Scenario: Strict schema declared

- **WHEN** an `anthropic` provider sets `supports_json_schema = true`
- **THEN** preflight reports that the Messages API has no strict response format
