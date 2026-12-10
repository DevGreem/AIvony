# Spec Delta

## ADDED Requirements

### Requirement: The quarantine guard is armed with run hashes

The gateway SHALL accept a set of quarantine hashes and redacted texts for the active run. It MUST reject a request that contains a registered quarantine body before any network call, and MUST record only a hash or generic reason for the refusal. When no set is registered, the guard MUST fail closed for any request that carries an explicit quarantine marker.

#### Scenario: Registered body

- **WHEN** the pipeline registers a quarantined body and a request contains it
- **THEN** the gateway refuses the request and makes no network call

#### Scenario: Visible text only

- **WHEN** a request contains no registered body
- **THEN** the gateway allows it

#### Scenario: No body in the record

- **WHEN** the refusal is recorded
- **THEN** the record contains no quarantine body text
