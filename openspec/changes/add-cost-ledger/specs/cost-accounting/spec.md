# Spec Delta

## Purpose

Turns model usage into an auditable free-tier and paid-equivalent cost per attempt, per paper, and per run, using a committed price table instead of hardcoded numbers.

## ADDED Requirements

### Requirement: Prices come from a versioned table

The system SHALL read prices from a committed `pricing.json` keyed by provider, model, tier, and effective date. Each entry MUST declare input, cached, output, reasoning, and image prices per million tokens, a source URL, and a retrieval date. Code MUST NOT contain a fallback price constant for a provider model.

#### Scenario: A configured model has a price

- **WHEN** a call uses a provider and model with a matching entry
- **THEN** the cost is computed from that entry

#### Scenario: The table is stale

- **WHEN** the effective date is older than the configured freshness window
- **THEN** the system reports the entry as stale and does not silently use it as current

#### Scenario: No price exists

- **WHEN** no entry matches the provider, model, tier, and date
- **THEN** the cost is marked unavailable and no zero is recorded as a measured cost

### Requirement: Every attempt is priced separately

The gateway SHALL compute a free-tier cost and a paid-equivalent cost for every successful attempt and fill `cost_free_usd` and `cost_paid_usd`. A cached response MUST cost zero for the provider call it replaces, while a failed attempt MUST record only the cost supported by returned usage. The two values MUST be reported separately and MUST NOT be added into one ambiguous number.

#### Scenario: Free-tier call

- **WHEN** a provider is configured with tier `free`
- **THEN** the call records a zero free cost and a positive paid-equivalent cost when a paid price exists

#### Scenario: Paid call

- **WHEN** a provider is configured with tier `paid`
- **THEN** the call records both values from the paid entry

#### Scenario: Cache hit

- **WHEN** a request is served from the local response cache
- **THEN** the corresponding attempt records zero provider cost and the cache hit is visible in the call record

#### Scenario: Unknown model

- **WHEN** the provider returns a model version with no price entry
- **THEN** the attempt marks cost unavailable and the run continues

### Requirement: Plan estimates cost before spend

`aivony plan` SHALL use the same price table to estimate input, cached, output, reasoning, and image cost per paper and for the collection. It MUST name every configured role or model that cannot be priced and MUST mark the estimate unavailable rather than reporting a misleading zero.

#### Scenario: All roles priced

- **WHEN** every configured role resolves to a priced model
- **THEN** the plan reports a per-paper and collection estimate with its assumptions

#### Scenario: One role unpriced

- **WHEN** one configured role has no price entry
- **THEN** the plan names the role and marks the affected estimate unavailable

#### Scenario: No model call

- **WHEN** `plan` runs
- **THEN** pricing is read locally and no model call is made

### Requirement: Cost is aggregated per paper and per run

The system SHALL aggregate call costs into one cost per paper and into run totals. The aggregation MUST count each call once, MUST keep free and paid values separate, and MUST be available to the index and run-log artifacts.

#### Scenario: Two papers

- **WHEN** two papers finish with several calls each
- **THEN** each paper record has its own totals and the run has the sum of both

#### Scenario: Failed paper

- **WHEN** a paper fails after some calls
- **THEN** the cost of those calls is retained in the paper and run totals

#### Scenario: Unknown cost in a paper

- **WHEN** one call in a paper is unpriced
- **THEN** the paper total is marked partial rather than presented as complete

### Requirement: Cost reporting never leaks secrets

The pricing table and every cost artifact MUST contain no API key, prompt text, or paper body. They MAY contain provider IDs, model IDs, token counts, and prices.

#### Scenario: Inspect the pricing file

- **WHEN** `pricing.json` is read
- **THEN** it contains prices and source metadata only

#### Scenario: Inspect the run log

- **WHEN** the run log is read
- **THEN** it contains no key and no full prompt
