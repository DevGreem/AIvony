# Spec Delta

## ADDED Requirements

### Requirement: The normalized response carries optional reasoning

The gateway SHALL copy the provider's reasoning text from the completion message
into the normalized response when the provider returns it. It MUST read
`reasoning_content` first and `reasoning` second, MUST accept a string or a list
of strings or text parts, MUST ignore unknown shapes, MUST return an empty
string when the provider returns none, and MUST NOT fail a call because
reasoning is absent.

#### Scenario: reasoning_content is present

- **WHEN** a provider returns a completion message with `reasoning_content`
- **THEN** `LLMResponse.reasoning` contains that text

#### Scenario: reasoning is present

- **WHEN** a provider returns a completion message with only `reasoning`
- **THEN** `LLMResponse.reasoning` contains that text

#### Scenario: No reasoning

- **WHEN** a provider returns neither field
- **THEN** the call succeeds with an empty reasoning value

### Requirement: Reasoning is bounded and never logged

The gateway SHALL cap the captured reasoning at 64,000 characters per call and
append a truncation marker when it truncates. It MUST NOT write reasoning to the
`LLMCall` record, the prompt hash, the debug log, an error message, or the run
log. No other file written by the gateway may receive it; the response cache MAY
store the bounded reasoning as part of the cached response, and the service may
publish it under the run's `.reasoning/` artifacts.

#### Scenario: Truncation

- **WHEN** a provider returns more than 64,000 characters of reasoning
- **THEN** the response carries the first 64,000 characters plus a truncation
  marker, and the truncation is visible to the caller

#### Scenario: Call record

- **WHEN** a call with reasoning is recorded
- **THEN** the `LLMCall` row contains no reasoning text and the prompt hash is
  unchanged by the reasoning

#### Scenario: Cache file

- **WHEN** a response with reasoning is cached
- **THEN** the cache entry contains the bounded reasoning and no prompt text

### Requirement: The response cache round-trips reasoning

The response cache SHALL store the bounded reasoning text with the cached
response and MUST restore it on a cache hit, so a replayed call shows the same
reasoning. An old cache entry without reasoning MUST be read with an empty
value, not discarded as corrupt.

#### Scenario: Cache hit

- **WHEN** a cached response with reasoning is replayed
- **THEN** the normalized response carries the cached reasoning

#### Scenario: Old entry

- **WHEN** a cache entry predates the reasoning field
- **THEN** it is read with an empty reasoning value and stays usable
