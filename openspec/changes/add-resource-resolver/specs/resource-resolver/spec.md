# Spec Delta

## Purpose

Fetches public datasets, code, or records that a visible paper explicitly cites, turns them into a reviewable catalog, and allows the `independent_data` evidence tier only when the fetched resource is genuine, accessible, and locatable.

## ADDED Requirements

### Requirement: Resolution is opt-in and limited to visible identifiers

The resolver SHALL be disabled by default and enabled with `--resolve`. It MUST extract identifiers only from visible paper text and the classifier's in-scope resource list. It MUST NOT search the web, follow citations recursively, or use any paper metadata outside the visible manifest. With resolution off, no network request may be made.

#### Scenario: Resolution off

- **WHEN** the user runs without `--resolve`
- **THEN** no fetch is attempted and `independent_data` is unavailable

#### Scenario: Visible DOI

- **WHEN** the visible text names a DOI and the resolver is on
- **THEN** the DOI is eligible for metadata resolution

#### Scenario: Hidden identifier

- **WHEN** an identifier appears only in a quarantined or README span
- **THEN** it is not used

### Requirement: The allowlist and deny-overrides are closed

The resolver SHALL accept only allowlisted hosts and resource types: dataset, code, and record. Journal articles, commentaries, peer reviews, corrections, retractions, replication studies, and published re-analyses MUST be refused even if a host is allowlisted. The resolver MUST NOT authenticate, submit credentials, or write to the source.

#### Scenario: Forbidden resource type

- **WHEN** a DOI resolves to a journal article or a correction
- **THEN** the resource is excluded with `forbidden_type` and cannot be evidence

#### Scenario: Unknown host

- **WHEN** a URL points to a host outside the allowlist
- **THEN** the fetch is refused with `host_not_allowed`

#### Scenario: No authentication

- **WHEN** a resource requires a login or a key
- **THEN** it is recorded as `access_controlled` and not fetched

### Requirement: Fetches are bounded, cached, and non-recursive

A fetch SHALL have a timeout, a size cap, a content-type check, and a depth of one. It MUST cache the result under the data root and record the URL, type, license, size, access status, hash, and failure class. It MUST NOT follow a link found inside a fetched resource or fetch a second resource from the same paper without an explicit in-scope identifier.

#### Scenario: Size cap

- **WHEN** a resource exceeds the size cap
- **THEN** the fetch stops with `size_cap` and no partial content is used as evidence

#### Scenario: Cached resource

- **WHEN** the same resource is requested twice
- **THEN** the second request uses the cache and does not re-download

#### Scenario: Nested citation

- **WHEN** a fetched dataset cites another paper
- **THEN** the resolver does not follow it

### Requirement: The reviewer sees a catalog, not raw content

The resolver SHALL build a card per resource with its accessions, table names, column headers, sample sizes, license, access status, and a deterministic short description. The reviewer request MUST contain the catalog and MUST NOT contain the full resource content unless a bounded slice is cited. A card MUST NOT invent a column or a sample size.

#### Scenario: Dataset card

- **WHEN** a public dataset is accessible
- **THEN** the card lists its name, accessions, tables, headers, and sample size from the resource

#### Scenario: Controlled resource

- **WHEN** a resource is access-controlled
- **THEN** the card records `access_controlled` and no content is shown

#### Scenario: No raw dump

- **WHEN** the review request is assembled
- **THEN** it contains the catalog and bounded slices, not the whole resource

### Requirement: Independent data is a real evidence tier

A fetched resource MAY support a claim at the `independent_data` tier only when it is publicly accessible, genuinely independent of the paper's authors, in scope for the claim, and cited with a resolvable locator. A resource that is controlled, missing, forbidden, or unrelated MUST NOT be used as evidence. The resolver MUST NOT fabricate a value or a locator.

#### Scenario: Public dataset supports a prevalence claim

- **WHEN** a public cohort provides the denominator and sampling frame
- **THEN** the claim may be `Verified` at `independent_data` with the dataset locator

#### Scenario: Controlled dataset

- **WHEN** the cited dataset is access-controlled
- **THEN** the claim is `Cannot be assessed` with `evidence_access_controlled`

#### Scenario: Unrelated resource

- **WHEN** a fetched resource does not contain the claimed measure
- **THEN** it is not used and the claim is not upgraded

### Requirement: Fetches and resources are auditable

The system SHALL store one `fetches` record per attempt and one `resources` record per catalog card. The records MUST include the failure class, HTTP status when present, hash, and timestamps, and MUST NOT include API keys or full paper text. The run log and debug log SHALL name the resolver toggle and every failure class.

#### Scenario: Fetch failure

- **WHEN** a fetch fails
- **THEN** the fetch record names the failure class and the run continues

#### Scenario: Audit

- **WHEN** a resource is used as evidence
- **THEN** its URL, hash, access status, and catalog card are retrievable from the run store

#### Scenario: No secret

- **WHEN** the fetch records are inspected
- **THEN** they contain no key or credential
