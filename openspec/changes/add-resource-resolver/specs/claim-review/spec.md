# Spec Delta

## ADDED Requirements

### Requirement: The review request may include a resource catalog

When resolution is enabled, the review request SHALL include the structured resource catalog for in-scope cited resources, in addition to the visible spans and bounded data previews. When resolution is disabled, the request MUST NOT include a catalog and `independent_data` MUST be unavailable. The catalog MUST be delimited as data and MUST NOT include a resource body unless a bounded slice is requested.

#### Scenario: Catalog included

- **WHEN** the resolver is on and an in-scope dataset card exists
- **THEN** the review request contains the card and the claim may cite it

#### Scenario: Catalog omitted

- **WHEN** the resolver is off
- **THEN** the request contains no catalog and the claim cannot use `independent_data`

#### Scenario: Controlled resource

- **WHEN** a card records `access_controlled`
- **THEN** the request contains the access status and no content
