# Spec Delta

## ADDED Requirements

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
