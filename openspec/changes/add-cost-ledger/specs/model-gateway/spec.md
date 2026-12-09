# Spec Delta

## ADDED Requirements

### Requirement: Every attempt carries a free and paid cost

Every normalized provider attempt SHALL carry `cost_free_usd` and `cost_paid_usd` computed from the versioned price table. When no price entry exists the attempt MUST mark cost unavailable, and the call record MUST NOT present a zero as a measured cost. The gateway MUST NOT add the two values into one field.

#### Scenario: Priced attempt

- **WHEN** a request completes for a model with a price entry
- **THEN** the call record contains separate free-tier and paid-equivalent costs

#### Scenario: Unpriced attempt

- **WHEN** a request completes for a model with no price entry
- **THEN** the call record marks cost unavailable and the run continues

#### Scenario: Failed attempt

- **WHEN** a provider attempt fails after usage was returned
- **THEN** the record contains the usage and the cost supported by that usage, or marks it unavailable
