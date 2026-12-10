# quarantine-controls Specification

## Purpose
Lets a user explicitly release a held page or span after review, records the decision and the new manifest version, re-reviews only the affected paper, and keeps the gateway's quarantine guard armed against any accidental leak.

## Requirements

### Requirement: A held page is released explicitly

The system SHALL provide `aivony release-held --run <id> --held <id>` and `--span <id>`. A release MUST name the held record or span, MUST record the actor and reason when supplied, and MUST NOT release a record that is not held. The command MUST report the paper, the old and new manifest hashes, and the re-review outcome.

#### Scenario: Release a held page

- **WHEN** a user releases held record H1
- **THEN** the page is re-parsed, a new manifest version is created, and the paper is re-reviewed

#### Scenario: Unknown held record

- **WHEN** the ID does not exist in the run
- **THEN** the command exits 2 and changes nothing

#### Scenario: Prohibited label

- **WHEN** the held record is actually a correction, retraction, or commentary
- **THEN** the release is refused and the page stays excluded

### Requirement: Release creates a new immutable manifest version

A release SHALL re-parse the source file and create a new visible-manifest version with its own hash. The previous version MUST remain stored and immutable. The new version MUST contain the released page or span only if the deny-overrides still allow it.

#### Scenario: New version

- **WHEN** a release succeeds
- **THEN** the run stores both manifest hashes and the new one is the active version

#### Scenario: Old version preserved

- **WHEN** the release is audited
- **THEN** the previous manifest and its citations remain reconstructible

#### Scenario: Deny-override wins

- **WHEN** the re-parse finds a prohibited label
- **THEN** no new visible span is added and the release is recorded as refused

### Requirement: Only the affected paper is re-reviewed

A release SHALL invalidate and re-review only the paper that owns the held record. Other published dossiers MUST NOT be re-spent or republished. The re-review MUST publish a new dossier pair atomically and record the prior dossier hash.

#### Scenario: One paper affected

- **WHEN** a held page belongs to paper 03
- **THEN** only paper 03 is re-reviewed and the other dossiers are unchanged

#### Scenario: Atomic replacement

- **WHEN** the re-review publishes
- **THEN** the new dossier replaces the old one only after validation passes

#### Scenario: Failed re-review

- **WHEN** the re-review fails
- **THEN** the old dossier remains and the release event records the failure

### Requirement: The release audit is append-only

The system SHALL record an append-only event with the run, paper, held ID, actor/reason, old and new manifest hashes, the decision, and the timestamp. It MUST NOT store the released body text in the event or the quarantine record.

#### Scenario: Audit event

- **WHEN** a release is recorded
- **THEN** the event contains the hashes and decision but not the page body

#### Scenario: No mutation

- **WHEN** an event is written
- **THEN** no earlier event or manifest version is modified

#### Scenario: Refused release

- **WHEN** a release is refused
- **THEN** the refusal is recorded with the reason and no manifest changes

### Requirement: The gateway quarantine guard is armed

The pipeline SHALL register the quarantine hashes and redacted texts for the run, and the gateway SHALL refuse a request that contains a registered quarantine body before any network call. The guard MUST NOT log or persist the body. A request that passes the guard MUST contain only visible spans.

#### Scenario: Guard rejects a body

- **WHEN** a request contains a unique string from a quarantined body
- **THEN** the gateway refuses it before the provider call

#### Scenario: Guard passes visible text

- **WHEN** a request contains only visible spans
- **THEN** the guard allows it

#### Scenario: Guard does not log

- **WHEN** the guard refuses a request
- **THEN** the failure record contains a hash or a generic reason, not the body

### Requirement: Release failures are explicit and safe

A release SHALL fail without partial mutation when the run is missing, the held record is unknown, the source cannot be re-parsed, or the new manifest fails validation. The command MUST leave the active manifest and dossier unchanged and MUST report the problem, cause, and fix.

#### Scenario: Source missing

- **WHEN** the source file is no longer readable
- **THEN** the release fails and the active manifest is unchanged

#### Scenario: Manifest validation fails

- **WHEN** the new manifest does not validate
- **THEN** the release fails and the old dossier remains

#### Scenario: Concurrency

- **WHEN** another writer holds the run lock
- **THEN** the release waits or exits with a clear error
