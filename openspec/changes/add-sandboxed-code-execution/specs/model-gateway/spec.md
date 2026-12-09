# Spec Delta

## ADDED Requirements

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
